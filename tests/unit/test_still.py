import importlib.util
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from secondball.native import AUCKLAND_SHA
from secondball.storage import Replays, digest, save, write_compressed


spec = importlib.util.spec_from_file_location("replay_still", Path(__file__).resolve().parents[2] / "scripts/replay_still.py")
still = importlib.util.module_from_spec(spec)
spec.loader.exec_module(still)
NS = {"s": "http://www.w3.org/2000/svg"}


def synthetic_saved_run(tmp_path):
    """Minimally populated, test-only metadata exercises the audited selection guard."""
    run = tmp_path / "run"
    (run / "windows").mkdir(parents=True)
    mid, key = "1886347", "1886347:1:119"
    row = {
        "match_id": mid, "turnover_id": key, "prediction_set": "development_oof",
        "period": 1, "t0_seconds": 11.9, "t0_frame": 119, "regain_frame": 139,
        "outcome": 1, "loss_team_id": "home", "n_detected": 1, "n_estimated": 1,
        "local_coverage_fraction": .4, "p_detected": .35, "p_augmented": .42,
    }
    frame = {"frame": 119, "seconds": 11.9, "ball": [15, 0],
             "polygon": [[-35, -30], [0, -30], [0, 30], [-35, 30]],
             "players": [["abc", "home", -3, 8, True], ["xyz", "away", 9, 14, False]]}
    save(run / "rows.json", [row])
    name = "windows/" + Replays.filename(mid)
    write_compressed(run / name, {key: [frame]})
    manifest = {"kind": "development", "inputs": {mid: {f"{mid}_tracking_extrapolated.jsonl": AUCKLAND_SHA}},
                "matches": {mid: {"home": "home", "away": "away", "names": {"home":"A & C", "away":"B"},
                                  "length": 105, "width": 68, "hz": 10}},
                "audit": {mid: {"eligible": True}}, "example_turnover_id": key,
                "outputs": {p: digest(run / p) for p in ("rows.json", name)}}
    save(run / "run.json", manifest)
    return run, manifest, row


def test_audited_export_keeps_the_cutoff_and_two_masks(tmp_path):
    run, _, _ = synthetic_saved_run(tmp_path)
    out = tmp_path / "artifact.svg"
    still.export(run, out)
    svg = ET.parse(out).getroot()
    assert svg.attrib["aria-labelledby"] == "title description"
    assert svg.find("s:title", NS).text.startswith("A & C vs B")
    assert "from 35.0% to 42.0%" in svg.find("s:desc", NS).text
    assert any("2.0 seconds" in t.text for t in svg.findall("s:text", NS))
    first, second = svg.findall("s:svg", NS)
    for field in (first, second):
        assert field.attrib["viewBox"] == "-52.5 -34.0 105 68"
        assert field.attrib["preserveAspectRatio"] == "xMidYMid meet"
        assert field.find('.//s:circle[@fill="white"]', NS).get("cx") == "15"
    first_players = first.findall("s:g/s:g[@transform]", NS)
    second_players = second.findall("s:g/s:g[@transform]", NS)
    assert len(first_players) == 1 and len(second_players) == 2
    assert second_players[0].attrib == first_players[0].attrib
    assert second_players[1].find("s:circle", NS).attrib["fill"] == still.PITCH


@pytest.mark.parametrize("cause", ["no_example", "holdout", "checksum", "in_sample", "unscored", "changed_rows"])
def test_unverified_or_unavailable_example_leaves_no_figure(tmp_path, cause):
    run, manifest, row = synthetic_saved_run(tmp_path)
    if cause == "no_example":
        manifest["example_turnover_id"] = None
    if cause == "holdout":
        manifest["kind"] = "final"
    if cause == "checksum":
        manifest["inputs"]["1886347"]["1886347_tracking_extrapolated.jsonl"] = "wrong"
    if cause == "in_sample":
        row["prediction_set"] = "in_sample"
    if cause == "unscored":
        row["outcome"] = None
    if cause == "changed_rows":
        row["p_augmented"] = 0.01
    save(run / "rows.json", [row])
    if cause != "changed_rows":
        manifest["outputs"]["rows.json"] = digest(run / "rows.json")
    save(run / "run.json", manifest)
    out = tmp_path / "artifact.svg"
    with pytest.raises(ValueError):
        still.export(run, out)
    assert not out.exists()


def test_example_cannot_be_selected_by_probability_change(tmp_path):
    run, manifest, row = synthetic_saved_run(tmp_path)
    previous = dict(row, turnover_id="1886347:1:50", t0_frame=50, regain_frame=60,
                    p_detected=.4, p_augmented=.4)
    save(run / "rows.json", [row, previous])
    manifest["outputs"]["rows.json"] = digest(run / "rows.json")
    save(run / "run.json", manifest)
    with pytest.raises(ValueError, match="first qualifying"):
        still.export(run, tmp_path / "example.svg")
