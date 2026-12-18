from dataclasses import replace
import math

import pytest

from secondball.contracts import CSV_FIELDS, Frame, Match, Player
from secondball.episodes import samples
from secondball.synthetic import config, dataset


MATCH = Match("audit", "a", "b", {"a": "A", "b": "B"}, 100, 60, 10, {1: -1, 2: 1})
PLAYERS = (
    Player("a1", "a", (3, 4), True), Player("a2", "a", (0, 10), False),
    Player("b1", "b", (0, 0), False), Player("b2", "b", (6, 8), True),
    Player("b3", "b", (40, 20), None), Player("a3", "a", None, False),
    Player("b4", "b", (float("nan"), 0), True),
)
HALF_CAMERA = ((0, -30), (50, -30), (50, 30), (0, 30))


def frame(number, team="b", period=1, **changes):
    default = Frame(period, number, number / 10, True, team, f"{team}1", (0, 0),
                    PLAYERS, HALF_CAMERA, 7)
    return replace(default, **changes)


def run(frames, match=MATCH, radius=10):
    return list(samples(match, frames, radius))


def sequence(regain=None, length=53):
    return [frame(n, "a" if n == 0 or (regain is not None and n >= 1 + regain) else "b")
            for n in range(length)]


@pytest.mark.parametrize("offset,label,regain", [
    (1, 1, 2), (49, 1, 50), (50, 1, 51), (51, 0, None), (None, 0, None),
])
def test_inclusive_window(offset, label, regain):
    first = run(sequence(offset))[0]
    assert first.row["turnover_id"] == "audit:1:1"
    assert first.row["endpoint_frame"] == 51
    assert first.row["outcome"] == label
    assert first.row["regain_frame"] == regain
    assert first.replay[0]["frame"] == 1 and first.replay[-1]["frame"] == 51


@pytest.mark.parametrize("offset", (2, 51))
@pytest.mark.parametrize("kind,expected", [
    ("removed", "gap"), ("blank", "gap"), ("stoppage", "dead_ball"),
    ("unknown", "unknown_possession"), ("unknown_live", "unknown_possession"),
    ("period", "period_end"),
])
def test_interruption_before_or_on_endpoint(offset, kind, expected):
    frames = sequence()
    if kind == "removed":
        del frames[offset]
    elif kind == "blank":
        frames[offset] = replace(frames[offset], ball=None, players=())
    elif kind == "stoppage":
        frames[offset] = replace(frames[offset], live=False)
    elif kind == "unknown":
        frames[offset] = replace(frames[offset], team=None)
    elif kind == "unknown_live":
        frames[offset] = replace(frames[offset], live=None)
    elif kind == "period":
        frames = frames[:offset] + [frame(0, period=2)]
    first = run(frames)[0]
    assert first.row["outcome"] is None and first.row["outcome_reason"] == expected
    assert all(f["frame"] <= 51 for f in first.replay)


def test_t0_and_truncated_window():
    first = run([frame(0, "a"), frame(1, "b")])[0]
    assert first.row["outcome"] is None
    assert first.row["outcome_reason"] == "gap"


def test_regain_survives_later_gap():
    frames = sequence(3)
    del frames[15]
    first = run(frames)[0]
    assert (first.row["outcome"], first.row["regain_frame"]) == (1, 4)
    assert 15 not in [f["frame"] for f in first.replay]


def test_gaps_restarts_ambiguous_team_and_same_team_changes_are_not_losses():
    frames = [frame(0, "a"), frame(2), frame(3, team=None), frame(4, "a"),
              frame(5, "a", carrier="a2"), frame(6, "a", live=False), frame(7),
              frame(0, "a", period=2)]
    assert run(frames) == []


def test_duplicate_frame_and_early_or_conflicting_end():
    frames = sequence()
    assert len(run(frames[:2] + [frames[1]] + frames[2:])) == 1
    with pytest.raises(ValueError, match="Conflicting"):
        run([frame(0, "a"), frame(1), frame(1, "a")])


def test_verified_team_not_player_control_determines_label():
    frames = [replace(f, carrier=None) for f in sequence(3)]
    first = run(frames)[0]
    assert first.row["outcome"] == 1
    assert first.features["augmented"][2] is None


def test_geometry_features_and_masks():
    first = run(sequence())[0]
    row = first.row
    assert set(row) == set(CSV_FIELDS)
    assert [row[k] for k in ("n_detected", "n_estimated", "n_unknown_xy_source", "n_missing_xy")] == [2, 2, 1, 2]
    assert row["visibility_fraction"] == pytest.approx(2 / 7)
    assert row["local_coverage_fraction"] == pytest.approx(0.5)
    assert row["max_feature_frame"] == row["t0_frame"]
    assert first.features["location"] == [0, 0]
    assert first.features["detected"][2:] == [None, 1, 1, None, None]
    assert first.features["augmented"][2:] == pytest.approx([5, 2, 2, math.sqrt(45)/2, 5])
    assert {p[0] for p in first.replay[0]["players"]} == {"a1", "a2", "b1", "b2"}
    assert len(first.replay[0]["players"]) == 4


def test_all_detected_feature_vectors_are_identical():
    players = tuple(replace(p, detected=True) for p in PLAYERS)
    first = run([replace(f, players=players) for f in sequence()])[0]
    assert first.features["augmented"] == first.features["detected"]
    assert first.row["n_estimated"] == 0


def test_mask_perturbation_preserves_eligibility_label_and_axis():
    frames = sequence(49)
    base = run(frames)[0]
    frames[1] = replace(frames[1], players=tuple(
        replace(p, detected=True) if p.id == "b1" else p for p in PLAYERS))
    edited = run(frames)[0]
    for field in ("turnover_id", "t0_frame", "t0_seconds", "outcome", "regain_frame", "local_coverage_fraction"):
        assert base.row[field] == edited.row[field]
    assert base.features["location"] == edited.features["location"]
    assert base.features["augmented"] == edited.features["augmented"]
    assert base.features["detected"] != edited.features["detected"]
    assert [f["ball"] for f in base.replay] == [f["ball"] for f in edited.replay]


def test_mutating_future_changes_only_the_label_and_replay():
    frames = sequence(50)
    base = run(frames)[0]
    edited = run(frames[:2] + [replace(f, ball=(40, -10), players=(), team="b") for f in frames[2:]])[0]
    assert base.features == edited.features
    assert (base.row["outcome"], edited.row["outcome"]) == (1, 0)
    # Fixed, nonconstant forecast uses all available inputs.
    def forecast(sample):
        return {k: 1 / (1 + math.exp(-sum(x or 0 for x in vector) / 100))
                for k, vector in sample.features.items()}
    assert forecast(base) == forecast(edited)


def test_edge_clipped_disk_and_coverage_failures():
    def cutoff(**changes):
        return run([frame(0, "a"), frame(1, **changes)])[0]
    assert cutoff(ball=(50,0)).row["local_coverage_fraction"] == pytest.approx(1.0)
    assert cutoff(ball=(0,30)).row["local_coverage_fraction"] == pytest.approx(0.5)
    for polygon, reason in [
        (None, "missing_camera"), (((0,0),(0,0),(0,0)), "invalid_camera"),
        (((0,0),(1,1),(1,0),(0,1)), "invalid_camera"),
    ]:
        first = cutoff(polygon=polygon)
        assert first.row["local_coverage_fraction"] is None
        assert first.row["coverage_reason"] == reason
        assert first.replay[0]["polygon"] is None
    assert cutoff(ball=(80,0)).row["coverage_reason"] == "disk_outside_pitch"
    assert cutoff(ball=None).row["forecast_reason"] == "missing_ball"
    assert cutoff(n_on_pitch=None).row["visibility_fraction"] is None


def test_losing_direction_model_and_frame_rate():
    frames = [frame(0, "a"), frame(1, ball=(20, 10))]
    first = run(frames)[0]
    assert first.features["location"] == [-20,-10]
    unknown = run(frames, replace(MATCH, home_sign={}))[0]
    assert unknown.row["forecast_reason"] == "unverified_orientation"
    first = run(sequence(regain=5), replace(MATCH, hz=1))[0]
    assert first.row["endpoint_frame"] == 6 and first.row["outcome"] == 1
    with pytest.raises(ValueError, match="frame rate"):
        run(frames, replace(MATCH, hz=0))
    with pytest.raises(ValueError, match="radius"):
        run(frames, radius=float("nan"))


def test_synthetic_match_protocol_and_examples():
    data = dataset()
    settings = config()
    assert list(data)[-2:] == settings["holdout"]
    for match, frames in data.values():
        observations = run(frames, match)
        assert len({s.row["turnover_id"] for s in observations}) == len(observations)
        assert {s.row["outcome"] for s in observations} == {1, 0, None}
        assert any(s.row["n_estimated"] and s.row["n_detected"] and
                   s.row["n_missing_xy"] and s.row["n_unknown_xy_source"] for s in observations)
        assert any(s.row["coverage_reason"] == "missing_camera" for s in observations)
        assert any(s.row["outcome_reason"] == "gap" for s in observations)
    val = data[settings["sensitivity_match"]][0]
    omitted = {val.id, *settings["holdout"], *settings["sensitivity_exclude"]}
    for match, _ in data.values():
        if match.id not in omitted:
            assert {match.home, match.away}.isdisjoint({val.home, val.away})
