import csv
import json
from pathlib import Path

import pytest
from secondball.native import audit, discover, filepath, frames, load_match


def write_csv(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def export(tmp_path):
    p = tmp_path / "17"
    p.mkdir()
    meta = {"id":17,"home_team":{"id": 1,"name":"North"},"away_team":{"id":2,"name":"South"},
            "match_periods":[{"period":i,"start_frame":10,"end_frame":12} for i in (1,2)],
            "home_team_side":["left_to_right","right_to_left"],"pitch_length":100,"pitch_width":60,
            "players":[{"id":i,"team_id":1 if i%2 else 2,
                        "playing_time":{"total":{"start_frame":10,"end_frame":12}}} for i in range(1,5)]}
    filepath(p,"match.json").write_text(json.dumps(meta))
    phases, events, track = [], [], []
    for period in (1,2):
        sign = 1 if period == 1 else -1
        key = {"match_id":17,"period":period,"frame_start":10,"time_start":"00:00" if period == 1 else "45:00",
               "x_start":sign*9,"y_start":sign*3}
        phases.append(dict(key,frame_end=12,team_in_possession_id=1))
        events.append(dict(key,event_id=str(period),event_type="player_possession",player_id="1",team_id="1"))
        for n in (10,11,12):
            row = {"frame":n,"period":period,"timestamp":f"00:{'00' if period == 1 else '45'}:00.{n-10}",
                   "possession":{"group":"home team","player_id":1},"ball_data":{"x":9,"y":3},
                   "player_data":[{"player_id":1,"x":9,"y":3,"is_detected":True},
                                  {"player_id":2,"x":0,"y":0,"is_detected":False},
                                  {"player_id":3,"x":1,"y":1},
                                  {"player_id":4,"x":float("nan"),"y":4,"is_detected":True}]}
            track.append(row)
    write_csv(filepath(p,"phases_of_play.csv"),phases)
    write_csv(filepath(p,"dynamic_events.csv"),events)
    filepath(p,"tracking_extrapolated.jsonl").write_text("".join(json.dumps(r)+"\n" for r in track))
    return p


def test_identity_nullable_and_period_keys(export):
    assert discover(export.parent) == {"17":export}
    assert load_match(export).home_sign == {1:1,2:-1}
    rows = list(frames(export))
    assert len(rows)==6 and rows[0].number==rows[3].number
    assert rows[0].n_on_pitch==4
    assert [(p.id,p.xy,p.detected) for p in rows[0].players] == [
        ("1",(9,3),True),("2",(0,0),False),("3",(1,1),None),("4",None,True)]
    result=audit(export)
    assert result["eligible"] and not result.get("candidates")
    assert result["periods"]["1"]["missing_xy"]==3
    assert result["residuals"]["2/phase_ball/signed"]["median_m"]==0


def test_unmatched_join_and_clock(export):
    fn=filepath(export,"dynamic_events.csv")
    with fn.open() as f:
        rows=list(csv.DictReader(f))
    rows[0]["time_start"]="05:22"
    rows.append(dict(rows[0],frame_start="15"))
    write_csv(fn,rows)
    result=audit(export)
    assert result["diagnostic_counts"]["no_exact_frame"]==1
    assert result["diagnostic_counts"]["event_clock_differs"]==1
    assert result["matched"]["event"]==2


def test_duplicate_player_rejected(export):
    fn=filepath(export,"tracking_extrapolated.jsonl")
    row=json.loads(fn.read_text().splitlines()[0])
    row["player_data"].append(row["player_data"][0])
    fn.write_text(json.dumps(row))
    with pytest.raises(ValueError, match="Duplicate player ID 17/1/10/1"):
        list(frames(export))


def test_pointer_and_altered_payload(export):
    fn=filepath(export,"tracking_extrapolated.jsonl")
    fn.with_suffix(".jsonl.lfs").write_text("oid sha256:"+"a"*64)
    assert "differs" in audit(export)["reasons"][0]
    fn.write_text("version https://git-lfs.github.com/spec/v1\n")
    assert "Git LFS pointer" in audit(export)["reasons"][0]
    with pytest.raises(ValueError, match="Git LFS pointer"):
        list(frames(export))


def test_unverified_rotation_blocks_replay(export):
    fn=filepath(export,"match.json")
    meta=json.loads(fn.read_text())
    meta["home_team_side"]=["right_to_left","left_to_right"]
    fn.write_text(json.dumps(meta))
    result=audit(export)
    assert not result["eligible"] and any("orientation" in r for r in result["reasons"])


def test_unsupported_camera_still_allows_a_match(export):
    result = audit(export)
    assert result["eligible"]
    assert result["invalid_camera_periods"] == [1, 2]

    file = filepath(export, "tracking_extrapolated.jsonl")
    rows = [json.loads(line) for line in file.read_text().splitlines()]
    for row in rows:
        row["image_corners_projection"] = {
            "x_top_left": 0, "y_top_left": 10, "x_bottom_left": 0, "y_bottom_left": -10,
            "x_bottom_right": 20, "y_bottom_right": -10, "x_top_right": 20, "y_top_right": 10,
        }
    file.write_text("".join(json.dumps(row) + "\n" for row in rows))
    rows = list(frames(export, invalid_camera_periods=(1,)))
    assert all(frame.polygon is None for frame in rows if frame.period == 1)
    assert all(frame.polygon is not None for frame in rows if frame.period == 2)


def test_duplicate_frame_rejected_with_native_key(export):
    file = filepath(export, "tracking_extrapolated.jsonl")
    rows = file.read_text().splitlines()
    file.write_text("\n".join([rows[0], *rows]))
    with pytest.raises(ValueError, match="Ambiguous or unordered tracking key 17/1/10"):
        list(frames(export))


def test_inventory_retains_indexed_missing_export(export):
    (export.parent / "matches.json").write_text('[{"id":17},{"id":18}]')
    paths = discover(export.parent)
    assert set(paths) == {"17", "18"}
    record = audit(paths["18"])
    assert not record["eligible"]
    assert "missing 18_match.json" in record["reasons"][0]
