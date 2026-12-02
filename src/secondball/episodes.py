"""Five-second labels, cutoff-only features and pitch-space replay slices."""
from collections import deque
from collections.abc import Iterable, Iterator
from math import dist, isfinite
from statistics import fmean

from shapely.geometry import Point, Polygon, box

from .contracts import CSV_FIELDS, Frame, Match, Player, Sample, XY


SHAPE_FIELDS = (
    "nearest_losing_player_to_carrier_m",
    "losing_players_near_ball",
    "gaining_players_near_ball",
    "losing_mean_centroid_distance_m",
    "gaining_mean_centroid_distance_m",
)


def valid_xy(xy: XY | None) -> bool:
    return xy is not None and len(xy) == 2 and all(isfinite(n) for n in xy)


def _interruption(frame: Frame, match: Match) -> str | None:
    if frame.live is False:
        return "dead_ball"
    if not valid_xy(frame.ball) and not any(valid_xy(p.xy) for p in frame.players):
        return "gap"
    if frame.live is not True or frame.team not in (match.home, match.away):
        return "unknown_possession"
    return None


def _outcome(match: Match, cutoff: Frame, losing: str, subsequent: Iterable[Frame]):
    """Frame IDs measure elapsed time. A resolved label survives later interruptions."""
    expected = cutoff.number + 1
    endpoint = cutoff.number + 5 * match.hz
    for frame in subsequent:
        if frame.period != cutoff.period:
            return None, None, "period_end"
        if frame.number != expected:
            return None, None, "gap"
        reason = _interruption(frame, match)
        if reason:
            return None, None, reason
        if frame.team == losing:
            return 1, frame.number, None
        if frame.number == endpoint:
            return 0, None, None
        expected += 1
    return None, None, "gap"


def _compactness(points: list[XY]) -> float | None:
    """A spatial spread requires at least two positioned players."""
    if len(points) < 2:
        return None
    centre = fmean(x for x, _ in points), fmean(y for _, y in points)
    return fmean(dist(p, centre) for p in points)


def _shape(frame: Frame, players: list[Player], losing: str, radius: float) -> list:
    defenders = [p.xy for p in players if p.team == losing]
    attackers = [p.xy for p in players if p.team == frame.team]
    carrier = next((p.xy for p in players if p.id == frame.carrier and p.team == frame.team), None)
    nearest = min((dist(carrier, p) for p in defenders), default=None) if carrier else None
    # A zero is a count of included players; a missing ball makes that count undefined.
    near = [
        sum(dist(p, frame.ball) <= radius for p in points) if valid_xy(frame.ball) else None
        for points in (defenders, attackers)
    ]
    return [nearest, *near, _compactness(defenders), _compactness(attackers)]


def _camera(frame: Frame, pitch) -> Polygon | None:
    corners = frame.polygon
    if not corners or len(corners) < 3 or not all(valid_xy(p) for p in corners):
        return None
    footprint = Polygon(corners)
    if not footprint.is_valid or footprint.area <= 0 or footprint.intersection(pitch).area <= 0:
        return None
    return footprint


def _local_coverage(frame: Frame, radius: float, pitch):
    if not valid_xy(frame.ball):
        return None, "missing_ball"
    camera = _camera(frame, pitch)
    if camera is None:
        return None, "missing_camera" if frame.polygon is None else "invalid_camera"
    disk = Point(frame.ball).buffer(radius, quad_segs=64).intersection(pitch)
    if disk.area <= 0:
        return None, "disk_outside_pitch"
    return min(1.0, camera.intersection(disk).area / disk.area), None


def _cutoff(match: Match, frame: Frame, losing: str, radius: float, pitch):
    """This function's only tracking input is the loss frame."""
    positioned = [p for p in frame.players if valid_xy(p.xy)]
    detected = [p for p in positioned if p.detected is True]
    estimated = [p for p in positioned if p.detected is False]
    sign = match.home_sign.get(frame.period)
    forecast_reason = None
    if not valid_xy(frame.ball):
        forecast_reason = "missing_ball"
    elif sign not in (-1, 1):
        forecast_reason = "unverified_orientation"
    if forecast_reason:
        location = [None, None]
    else:
        attack_sign = sign if losing == match.home else -sign
        location = [attack_sign * value for value in frame.ball]
    features = {
        "location": location,
        "detected": location + _shape(frame, detected, losing, radius),
        "augmented": location + _shape(frame, detected + estimated, losing, radius),
    }
    local_coverage, reason = _local_coverage(frame, radius, pitch)
    denominator = frame.n_on_pitch
    visibility_reason = None
    if denominator is None:
        visibility_reason = "unknown_roster"
    elif denominator <= 0 or denominator < len(detected):
        visibility_reason = "inconsistent_roster"
        denominator = None
    row = dict.fromkeys(CSV_FIELDS)
    row.update(
        turnover_id=f"{match.id}:{frame.period}:{frame.number}",
        match_id=match.id, period=frame.period, t0_frame=frame.number, t0_seconds=frame.seconds,
        loss_team_id=losing, gain_team_id=frame.team, endpoint_frame=frame.number + 5 * match.hz,
        n_detected=len(detected), n_estimated=len(estimated),
        n_unknown_xy_source=len(positioned) - len(detected) - len(estimated),
        n_missing_xy=len(frame.players) - len(positioned), n_on_pitch=denominator,
        visibility_fraction=len(detected) / denominator if denominator else None,
        visibility_reason=visibility_reason,
        local_coverage_fraction=local_coverage, coverage_reason=reason,
        max_feature_frame=frame.number, forecast_reason=forecast_reason,
        paired_score_eligible=False, score_exclusion="forecast_pending",
    )
    return row, features


def _replay_frame(frame: Frame, pitch) -> dict:
    players = [[p.id, p.team, *p.xy, p.detected] for p in frame.players
               if valid_xy(p.xy) and p.detected in (True, False)]
    return {
        "frame": frame.number, "seconds": frame.seconds,
        "ball": list(frame.ball) if valid_xy(frame.ball) else None, "players": players,
        "polygon": [list(p) for p in frame.polygon] if _camera(frame, pitch) is not None else None,
        "n_missing_xy": sum(not valid_xy(p.xy) for p in frame.players),
        "n_unknown_xy_source": sum(valid_xy(p.xy) and p.detected is None for p in frame.players),
    }


def _ordered(frames: Iterable[Frame]) -> Iterator[Frame]:
    previous = None
    for frame in frames:
        key = frame.period, frame.number
        if previous is not None and key <= (previous.period, previous.number):
            if frame == previous:
                continue
            raise ValueError(f"Conflicting or unordered tracking frame {key}")
        yield frame
        previous = frame


def samples(match: Match, frames: Iterable[Frame], radius_m: float) -> Iterator[Sample]:
    """Detect verified adjacent live losses and stream only their five-second windows."""
    if not isinstance(match.hz, int) or match.hz <= 0:
        raise ValueError("A positive integral frame rate is required.")
    if not isfinite(radius_m) or radius_m <= 0:
        raise ValueError("The ball coverage radius must be finite and positive.")
    if not all(isfinite(x) and x > 0 for x in (match.length, match.width)):
        raise ValueError("The pitch dimensions must be finite and positive.")
    pitch = box(-match.length / 2, -match.width / 2, match.length / 2, match.width / 2)
    stream = iter(_ordered(frames))
    future = deque()
    prev = next(stream, None)
    while prev is not None:
        cutoff = future.popleft() if future else next(stream, None)
        if cutoff is None:
            break
        if (cutoff.period == prev.period and cutoff.number == prev.number + 1
                and cutoff.team != prev.team and _interruption(prev, match) is None
                and _interruption(cutoff, match) is None):
            row, features = _cutoff(match, cutoff, prev.team, radius_m, pitch)
            endpoint = row["endpoint_frame"]
            while not future or (future[-1].period == cutoff.period and future[-1].number < endpoint):
                frame = next(stream, None)
                if frame is None:
                    break
                future.append(frame)
            label, regain, reason = _outcome(match, cutoff, prev.team, future)
            row.update(outcome=label, regain_frame=regain, outcome_reason=reason)
            row["score_exclusion"] = reason or row["forecast_reason"] or "forecast_pending"
            replay = [_replay_frame(cutoff, pitch)]
            replay.extend(_replay_frame(f, pitch) for f in future
                          if f.period == cutoff.period and f.number <= endpoint)
            yield Sample(row, features, replay)
        prev = cutoff
