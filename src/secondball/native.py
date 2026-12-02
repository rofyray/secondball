"""Local reader for the pinned SkillCorner 10 Hz export."""
from __future__ import annotations

import csv
import json
import math
from bisect import bisect_right
from collections import Counter
from dataclasses import replace
from pathlib import Path

from .contracts import Frame, Match, Player

PIN = "4340d274572876239c154c90bc507a9b3250a656"
AUCKLAND_SHA = "3577e2803da95390f8b2f85d47829eb55fbbfee6211c94adc65db0dc78e46b41"
FILES = ("match.json", "tracking_extrapolated.jsonl", "phases_of_play.csv", "dynamic_events.csv")
DIRECTIONS = {"right_to_left": -1, "left_to_right": 1}
# Membership from the versioned match index, before the ten Cup 2 additions.
# https://github.com/SkillCorner/opendata/blob/741bdb798b0c1835057e3fa77244c1571a00e4aa/data/matches.json
ORIGINAL_MATCHES = frozenset("1886347 1899585 1925299 1953632 1996435 2006229 2011166 2013725 2015213 2017461".split())
ADDED_MATCHES = frozenset("1874553 1927964 1959846 1986691 1996436 2006363 2007448 2007721 2010085 2016236".split())
CORNERS = ("top_left", "bottom_left", "bottom_right", "top_right")


def discover(root):
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"Cannot read {root}. Check the folder path and read permission.")
    found = {}
    # Include directories with incomplete exports, so the inventory can explain their exclusion.
    for folder in [root, *sorted(root.iterdir())]:
        if not folder.is_dir():
            continue
        if any((folder / f"{folder.name}_{suffix}").exists() for suffix in FILES):
            found[folder.name] = folder
    index = root / "matches.json"
    if index.exists():
        for row in json.loads(index.read_text()):
            mid = str(row["id"])
            if not mid.isdecimal():
                raise ValueError("Invalid match ID in the local match index.")
            found.setdefault(mid, root / mid)
    if not found:
        raise ValueError(f"No match exports found in {root}. Select a folder with match metadata, tracking, phases and events.")
    return found


def filepath(path, suffix):
    path = Path(path)
    return path / f"{path.name}_{suffix}"


def load_metadata(path):
    path = Path(path)
    data = json.loads(filepath(path, "match.json").read_text())
    if str(data["id"]) != path.name:
        raise ValueError(f"Match {path.name} has a different ID in its metadata.")
    return data


def match_from(data):
    home, away = data["home_team"], data["away_team"]
    names = {str(team["id"]): team["name"] for team in (home, away)}
    dirs = {i: DIRECTIONS[side] for i, side in enumerate(data["home_team_side"], start=1)}
    length, width = float(data["pitch_length"]), float(data["pitch_width"])
    if len(names) != 2 or not all(math.isfinite(v) and v > 0 for v in (length, width)):
        raise ValueError("Invalid teams or pitch dimensions.")
    return Match(str(data["id"]), str(home["id"]), str(away["id"]), names, length, width, 10, dirs)


def load_match(path):
    return match_from(load_metadata(path))


def clock(text):
    parts = [float(x) for x in str(text).split(":")]
    if len(parts) not in (2, 3) or not all(math.isfinite(x) for x in parts):
        raise ValueError(f"Invalid native clock {text!r}.")
    return sum(v * 60 ** i for i, v in enumerate(reversed(parts)))


def point(data, x="x", y="y"):
    a, b = data.get(x), data.get(y)
    if a is None or b is None:
        return None
    return (a, b) if math.isfinite(a) and math.isfinite(b) else None


def cross(a, b, p):
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


def polygon(data, match):
    """Strict convexity in named native corner order, then pitch intersection by SAT."""
    if not data:
        return None
    corners = tuple(point(data, "x_" + k, "y_" + k) for k in CORNERS)
    if None in corners:
        return None
    edges = tuple(zip(corners, corners[1:] + corners[:1]))
    turns = [cross(a,b,corners[(i+2)%4]) for i,(a,b) in enumerate(edges)]
    if not (min(turns) > 0 or max(turns) < 0):
        return None
    hx, hy = match.length/2, match.width/2
    xs, ys = zip(*corners)
    if min(xs) >= hx or max(xs) <= -hx or min(ys) >= hy or max(ys) <= -hy:
        return None
    # The support of a centred axis-aligned rectangle on each outward normal.
    sign = 1 if turns[0] > 0 else -1
    for a,b in edges:
        if sign * cross(a,b,(0.,0.)) + abs(b[1]-a[1])*hx + abs(b[0]-a[0])*hy <= 0:
            return None
    return corners


class Intervals:
    def __init__(self, by_period):
        self.starts, self.ends = {}, {}
        for period, ranges in by_period.items():
            merged = []
            for start, end in sorted(ranges):
                if end < start:
                    raise ValueError(f"Inverted phase interval {period}/{start}/{end}.")
                if merged and start <= merged[-1][1] + 1:
                    merged[-1][1] = max(end, merged[-1][1])
                else:
                    merged.append([start,end])
            self.starts[period] = [a for a,b in merged]
            self.ends[period] = [b for a,b in merged]

    def contains(self, period, n):
        i = bisect_right(self.starts.get(period, ()), n) - 1
        return i >= 0 and n <= self.ends[period][i]


class Reader:
    def __init__(self, path):
        self.path = Path(path)
        self.metadata = data = load_metadata(path)
        self.match = match_from(data)
        self.lineup = {str(p["id"]): str(p["team_id"]) for p in data["players"]}
        self.periods = {p["period"]: p for p in data["match_periods"]}
        self.roster = {}
        for period, meta in self.periods.items():
            changes = Counter()
            valid = True
            for p in data["players"]:
                timing = p.get("playing_time")
                if not timing:
                    if p.get("start_time") is not None:
                        valid = False
                    continue
                by_period = timing.get("by_period")
                if by_period is None:
                    bounds = timing.get("total") or {}
                else:
                    bounds = next((v for v in by_period if v.get("name") == f"period_{period}"), {})
                if not bounds:
                    continue
                first, last = bounds.get("start_frame"), bounds.get("end_frame")
                if first is None or last is None:
                    valid = False
                    continue
                first, last = max(first,meta["start_frame"]), min(last,meta["end_frame"])
                if first <= last:
                    changes[first] += 1
                    changes[last+1] -= 1
            if valid and changes:
                starts, counts, count = [], [], 0
                for start, delta in sorted(changes.items()):
                    count += delta
                    starts.append(start)
                    counts.append(count)
                self.roster[period] = starts, counts
        by_period = {}
        with filepath(path, "phases_of_play.csv").open(newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                if row["match_id"] != self.match.id:
                    raise ValueError("Phase row belongs to another match.")
                by_period.setdefault(int(row["period"]), []).append((int(row["frame_start"]),int(row["frame_end"])))
        self.phases = Intervals(by_period)

    def records(self):
        path = filepath(self.path, "tracking_extrapolated.jsonl")
        previous = None
        with path.open("rb") as stream:
            for line_number, line in enumerate(stream,1):
                if line.startswith(b"version https://git-lfs.github.com"):
                    raise ValueError(f"Match {self.match.id} contains a Git LFS pointer. Download the tracking payload for the pinned revision, then run the audit again.")
                raw = json.loads(line)
                period, n = raw.get("period"),raw["frame"]
                if period is None:  # Native padding between periods has no match-clock key.
                    continue
                key = (period,n)
                if period not in self.periods or (previous is not None and key <= previous):
                    raise ValueError(f"Ambiguous or unordered tracking key {self.match.id}/{period}/{n} (line {line_number}).")
                previous = key
                yield raw, self.normalize(raw)

    def normalize(self, raw):
        m = self.match
        period, n = raw["period"], raw["frame"]
        players = []
        seen = set()
        for p in raw["player_data"]:
            if p.get("player_id") is None:
                raise ValueError(f"Missing player ID {m.id}/{period}/{n}.")
            pid = str(p["player_id"])
            if pid in seen:
                raise ValueError(f"Duplicate player ID {m.id}/{period}/{n}/{pid}.")
            seen.add(pid)
            flag = p.get("is_detected")
            if flag is not None and type(flag) is not bool:
                raise ValueError(f"Invalid detection flag {m.id}/{period}/{n}/{pid}.")
            players.append(Player(pid, self.lineup.get(pid), point(p), flag))
        ball = point(raw.get("ball_data") or {})
        poss = raw.get("possession") or {}
        team = {"home team": m.home, "away team": m.away}.get(poss.get("group"))
        carrier = str(poss["player_id"]) if poss.get("player_id") is not None else None
        if carrier in self.lineup and team is not None and self.lineup[carrier] != team:
            team, carrier = None, None
        if not self.phases.contains(period,n):
            live = False
        elif not players or ball is None:
            live = None
        else:
            live = True
        active = None
        if period in self.roster:
            starts, counts = self.roster[period]
            i = bisect_right(starts, n) - 1
            if i >= 0 and 0 < counts[i] <= 22:
                active = counts[i]
        cam = polygon(raw.get("image_corners_projection"),m)
        return Frame(period,n,(n-self.periods[period]["start_frame"])/m.hz,live,team,carrier,ball,tuple(players),cam,active)


def frames(path, *, invalid_camera_periods=()):
    invalid = {int(p) for p in invalid_camera_periods}
    for _, frame in Reader(path).records():
        if frame.period in invalid and frame.polygon is not None:
            frame = replace(frame, polygon=None)
        yield frame


def audit(path, *, detail=False):
    from .native_audit import audit_match
    return audit_match(Path(path), detail=detail)
