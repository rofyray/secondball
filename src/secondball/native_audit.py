"""Outcome-blind inventory plus a separately requested Auckland boundary audit."""
import csv
import hashlib
import math
import re
import resource
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

from .native import ADDED_MATCHES, AUCKLAND_SHA, FILES, ORIGINAL_MATCHES, Reader, clock, cross, filepath, point

CANDIDATES = [(283, 299), (524, 574), (124, 189), (3804, 3853), (1618, 1668)]


def hash_files(path):
    return {filepath(path,s).name: _digest(filepath(path,s)) for s in FILES}


def _digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def _table(path, suffix, kind, joins):
    populated = Counter()
    total = 0
    fields = ("match_id", "period", "frame_start", "x_start", "y_start", "time_start")
    if kind == "phase":
        fields += ("frame_end", "team_in_possession_id")
    else:
        fields += ("event_id", "event_type", "player_id", "team_id")
    with filepath(path,suffix).open(encoding="utf-8-sig",newline="") as stream:
        rows = csv.DictReader(stream)
        names = rows.fieldnames or []
        missing = set(fields) - set(names)
        if missing:
            raise ValueError(f"Match {path.name} lacks {', '.join(sorted(missing))} in {suffix}.")
        for row in rows:
            total += 1
            populated.update(k for k,v in row.items() if v not in (None, ""))
            if row["match_id"] != path.name:
                raise ValueError(f"Wrong match ID in {suffix}, row {total}.")
            period, n = int(row["period"]), int(row["frame_start"])
            if row["x_start"] and row["y_start"]:
                xy = float(row["x_start"]),float(row["y_start"])
            else:
                xy = None
            # Retain the alignment fields only. Event outcomes have no downstream access.
            joins[period,n].append((kind,row.get("event_id") or row.get("index"),row.get("event_type"),
                                    row.get("player_id"),row.get("team_id") or row.get("team_in_possession_id"),
                                    xy,row["time_start"]))
    return {"rows": total,"columns": names,"populated": dict(populated)}


def _summary(values):
    if not values:
        return {"n": 0, "median_m": None, "p90_m": None}
    values.sort()
    return {"n":len(values),"median_m": round(statistics.median(values),4),
            "p90_m":round(values[min(len(values)-1,int(.9*len(values)))],4)}


def detail_candidates(reader, segments):
    from .episodes import samples
    result = []
    for (start,end), segment in zip(CANDIDATES, segments):
        by_key = {f.number:f for f in segment}
        changes = []
        for f in segment:
            prev = by_key.get(f.number-1)
            if prev is None or (prev.team,prev.live) != (f.team,f.live):
                changes.append({"frame":f.number,"team":f.team,"live":f.live})
        events = [s.row for s in samples(reader.match,segment,10)]
        exact = next((r for r in events if r["t0_frame"] == start),None)
        result.append({"phase_candidate":[start,end], "exact_cutoff_verified":bool(exact),
                       "disposition": "verified_native_loss" if exact else "no_verified_native_loss_at_phase_start",
                       "native_changes_in_context": changes,
                       "native_episodes_in_context":[{k:r[k] for k in ("t0_frame","regain_frame","outcome","outcome_reason")}
                                                      for r in events if r["t0_frame"] <= end],
                       "markers":[{"frame":n, "team":by_key[n].team, "live":by_key[n].live,
                                   "ball_xy":by_key[n].ball,"carrier_id":by_key[n].carrier}
                                  for n in (start,end) if n in by_key]})
    return result


def inventory(reader, result, detail):
    path, m = reader.path,reader.match
    joins = defaultdict(list)
    result["tables"] = {k:_table(path,s,k,joins) for k,s in (("phase",FILES[2]),("event",FILES[3]))}
    diagnostics, examples = Counter(), []
    def issue(reason,period,n,**extra):
        diagnostics[reason] += 1
        if detail or diagnostics[reason] <= 2:
            examples.append({"reason":reason,"period":period,"frame":n,**extra})

    periods, matched = defaultdict(Counter), Counter()
    residuals = defaultdict(list)
    previous = None
    segments = [[] for _ in CANDIDATES]
    candidate_limit = max(b for a,b in CANDIDATES) + 60
    for raw, f in reader.records():
        key = f.period,f.number
        pc = periods[f.period]
        pc["frames"] += 1
        if f.live is True:
            pc["live_frames"] += 1
        if f.team:
            pc["team_possession_available"] += 1
        if f.polygon:
            pc["usable_camera_frames"] += 1
        if f.ball:
            pc["ball_xy_frames"] += 1
        if f.n_on_pitch:
            pc["roster_frames"] += 1
        if not f.players:
            pc["empty_frames"] += 1
        if previous and previous.period == f.period and previous.number+1 != f.number:
            issue("missing_tracking_range",*key,previous_frame=previous.number)
        # Check raw vs normalized on every native player record.
        source_players = raw["player_data"]
        if len(source_players) != len(f.players):
            raise ValueError(f"Player count mismatch {m.id}/{key}.")
        for p,native in zip(f.players,source_players):
            xy = point(native)
            if p.id != str(native["player_id"]) or p.detected is not native.get("is_detected") or p.xy != xy:
                raise ValueError(f"Native player reconciliation failed for {m.id}/{key}/{p.id}.")
            category = "missing_xy" if xy is None else {True:"detected",False:"estimated",None:"unknown"}[p.detected]
            pc[category] += 1
        # Compare camera corners with directly observed player positions on a systematic 1 Hz sample.
        if f.polygon and f.number % 10 == 0:
            for p in f.players:
                if p.detected is True and p.xy is not None:
                    edges = list(zip(f.polygon, f.polygon[1:] + f.polygon[:1]))
                    side = [cross(a,b,p.xy) for a,b in edges]
                    inv = [cross(a,b,(-p.xy[0],-p.xy[1])) for a,b in edges]
                    pc["camera_anchors"] += 1
                    pc["inside_native"] += min(side)>=0 or max(side)<=0
                    pc["inside_rotated"] += min(inv)>=0 or max(inv)<=0
        records = joins.pop(key,[])
        native_clock = clock(raw["timestamp"]) if raw.get("timestamp") else None
        # Period 2 in SkillCorner uses the conventional 45 minute display offset.
        if native_clock is None or abs(native_clock - ((f.period-1)*2700 + f.seconds)) > .11:
            issue("tracking_clock_differs",*key,native=raw.get("timestamp"),period_seconds=f.seconds)
        for kind, marker, event, player, team, xy, textclock in records:
            matched[kind] += 1
            if textclock and native_clock is not None and abs(clock(textclock)-native_clock) > .11:
                issue("event_clock_differs",*key,marker=marker,native=raw["timestamp"],text_clock=textclock)
            if kind == "phase":
                actual, role = f.ball,"phase_ball"
            elif event == "player_possession":
                actual = next((p.xy for p in f.players if p.id==player),None)
                role = "possession_player"
            else:
                continue
            sign = m.home_sign.get(f.period)
            if not sign or team not in (m.home,m.away) or not actual or not xy:
                issue("missing_position_join",*key,marker=marker,player=player,role=role)
                continue
            if team==m.away:
                sign = -sign
            raw_dist = math.dist(actual,xy)
            signed = math.dist(actual,(sign*xy[0],sign*xy[1]))
            residuals[f.period,role,"raw"].append(raw_dist)
            residuals[f.period,role,"signed"].append(signed)
            if signed > 5:
                issue("large_signed_residual",*key,role=role,marker=marker,player=player,
                      residual_m=round(signed,2),ball_xy=f.ball,previous_ball_xy=previous.ball if previous else None,
                      joined_xy=actual,phase_boundary=any(r[0]=="phase" for r in records))
        if detail and f.period == 1 and f.number <= candidate_limit:
            for idx,(start,end) in enumerate(CANDIDATES):
                if start-2 <= f.number <= end+60:
                    segments[idx].append(f)
        previous = f
    for (period,n),records in joins.items():
        for kind,marker,event,player,*_ in records:
            issue("no_exact_frame",period,n,marker=marker,kind=kind,player=player)
    result.update(periods={str(k):dict(v) for k,v in periods.items()},matched=dict(matched),
                  diagnostic_counts=dict(diagnostics),diagnostics=examples,
                  join_policy="Exact match, period and frame; possession-player residual also keyed on player ID.",
                  live_source="Union of native phases of play; missing ball or empty tracking within a phase is unknown.",
                  polygon_axes="Native named corners, convex and intersecting actual metric pitch; observed-player containment sampled at 1 Hz.")
    result["residuals"] = {f"{p}/{r}/{v}":_summary(xs) for (p,r,v),xs in residuals.items()}
    result["invalid_camera_periods"] = []
    for period in reader.periods:
        pc = periods[period]
        for role in ("phase_ball","possession_player"):
            stat = result["residuals"].get(f"{period}/{role}/signed",{})
            if not stat.get("n") or stat["median_m"] > 5:
                result["reasons"].append(f"Unverified {role} orientation in period {period}.")
        for required in ("ball_xy_frames","team_possession_available","detected","live_frames"):
            if not pc[required]:
                result["reasons"].append(f"Missing {required} in period {period}.")
        if (not pc["camera_anchors"] or pc["inside_native"] <= pc["camera_anchors"]*.5
                or pc["inside_native"] <= pc["inside_rotated"]):
            result["invalid_camera_periods"].append(period)
    if detail:
        from .episodes import samples
        result["candidates"] = detail_candidates(reader,segments)
        result["replay_example"] = None
        from .native import frames
        for s in samples(m, frames(path, invalid_camera_periods=result["invalid_camera_periods"]), 10):
            r = s.row
            if r["outcome"]==1 and r["n_estimated"] and r["local_coverage_fraction"] is not None:
                result["replay_example"] = {k:r[k] for k in ("turnover_id","t0_frame","regain_frame","period","t0_seconds","loss_team_id","n_detected","n_estimated")}
                break


def audit_match(path: Path, *, detail=False):
    start = time.monotonic()
    result = {"match_id":path.name,"eligible":False,"hashes":{},"bytes":{},"reasons":[]}
    try:
        for suffix in FILES:
            file = filepath(path,suffix)
            if not file.is_file():
                raise ValueError(f"Match {path.name} is missing {file.name}.")
            result["bytes"][file.name] = file.stat().st_size
            result["hashes"][file.name] = _digest(file)
        track = filepath(path,FILES[1])
        with track.open("rb") as f:
            if f.read(15).startswith(b"version https:"):
                raise ValueError(f"Match {path.name} contains a Git LFS pointer. Download the tracking payload for the pinned revision, then run the audit again.")
        expected = AUCKLAND_SHA if path.name == "1886347" else None
        pointer = track.with_suffix(track.suffix+".lfs")
        if pointer.is_file():
            oid = re.search(r"^oid sha256:([0-9a-f]{64})$",pointer.read_text(),re.M)
            if not oid or (expected and expected != oid[1]):
                raise ValueError(f"Invalid tracking pointer for match {path.name}.")
            expected = oid[1]
        if expected and expected != result["hashes"][track.name]:
            raise ValueError(f"The tracking file for {path.name} differs from the pinned file. Check the revision and download the payload again.")
        reader = Reader(path)
        m = reader.match
        release = "original" if m.id in ORIGINAL_MATCHES else "cup_2_addition" if m.id in ADDED_MATCHES else "other"
        result.update(release=release, home=m.home,away=m.away,team_names=m.names,date_time=reader.metadata.get("date_time"),
                      pitch_metres=[m.length,m.width],home_sign=m.home_sign,tracking_sha_verified=bool(expected))
        inventory(reader,result,detail and m.id=="1886347")
        result["eligible"] = not result["reasons"]
    except (OSError,ValueError,TypeError,KeyError,IndexError,csv.Error) as exc:
        result["reasons"].append(str(exc))
    result["seconds"] = round(time.monotonic()-start,3)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result["process_peak_rss_bytes"] = rss if sys.platform=="darwin" else rss*1024
    return result
