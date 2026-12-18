"""I2 connects genuine frame extraction, frozen models, exclusions and scoring."""
from dataclasses import replace
from math import log
import numpy as np
import pytest

from secondball.contracts import ARMS
from secondball.episodes import samples
from secondball.evaluation import annotate, summarize
from secondball.model import compare, matrices, predict
from secondball.synthetic import config, dataset


@pytest.fixture(scope="module")
def experiment():
    settings = config()
    matches = dataset()
    train = []
    for mid, (match, frames) in matches.items():
        if mid not in settings["holdout"]:
            train.extend(samples(match, frames, settings["radius_m"]))
    fitted, _, selection = compare(train, settings)
    return settings, fitted, matches, selection


def score(fitted, episodes):
    data = matrices(episodes)
    predictions = {arm: predict(fitted[arm], data[arm]) for arm in ARMS}
    rows = [s.row.copy() for s in episodes]
    annotate(rows, predictions, "synthetic", "i2")
    return rows


def test_unresolved_outcome_has_fixed_forecast_and_no_score(experiment):
    settings, fitted, matches, _ = experiment
    match, frames = matches["demo-07"]
    episodes = list(samples(match, frames, settings["radius_m"]))
    rows = score(fitted, episodes)
    scored = [r for r in rows if r["paired_score_eligible"]]
    for sample, row in zip(episodes, rows):
        assert sample.row["turnover_id"] == row["turnover_id"]
        start = sample.replay[0]
        assert row["t0_frame"] == start["frame"] == row["max_feature_frame"]
        assert row["n_detected"] == sum(p[-1] for p in start["players"])
        assert row["n_estimated"] == sum(not p[-1] for p in start["players"])
        if row["outcome_reason"]:
            assert row["outcome"] is None and row not in scored
            assert all(np.isfinite(row["p_" + arm]) for arm in ARMS)
    summary = summarize(rows, settings)
    group = summary["groups"]["overall"][0]
    assert group["n"] == len(scored)
    for arm in ARMS:
        assert group["log_loss"][arm] == pytest.approx(
            sum(-log(r["p_" + arm] if r["outcome"] else 1 - r["p_" + arm]) for r in scored) / len(scored))
        assert group["brier"][arm] == pytest.approx(
            sum((r["p_" + arm] - r["outcome"]) ** 2 for r in scored) / len(scored))
        assert sum(b["n"] for b in summary["calibration"] if b["arm"] == arm) == len(scored)
    assert sum(summary["exclusions"].values()) == len(rows) - len(scored)
    assert all(sum(g["n"] for g in groups) == len(scored) for groups in summary["groups"].values())


def test_real_model_predictions_do_not_use_future_frames_or_camera_footprint(experiment):
    settings, fitted, matches, _ = experiment
    match, frames = matches["demo-07"]
    base = list(samples(match, frames, settings["radius_m"]))
    first_loss = base[0].row
    future_edit = [
        replace(f, ball=(36, -20), players=(), carrier=None, team=first_loss["gain_team_id"])
        if (f.period, f.number) > (first_loss["period"], first_loss["t0_frame"]) else f
        for f in frames
    ]
    edited = list(samples(match, future_edit, settings["radius_m"]))
    assert base[0].row["outcome"] == 1 and edited[0].row["outcome"] == 0
    assert base[0].features == edited[0].features
    rows = score(fitted, [base[0], edited[0]])
    assert all(rows[0]["p_" + arm] == rows[1]["p_" + arm] for arm in ARMS)

    no_camera = list(samples(match, [replace(f, polygon=None) for f in frames], settings["radius_m"]))
    assert [s.features for s in no_camera] == [s.features for s in base]
    assert all(f["polygon"] is None for s in no_camera for f in s.replay)
    report = summarize(score(fitted, no_camera), settings)
    assert report["groups"]["overall"] == summarize(score(fitted, base), settings)["groups"]["overall"]
    assert report["groups"]["coverage"][-1]["n"] == report["groups"]["overall"][0]["n"]


def test_no_estimates_prevents_a_claim_even_with_different_fits(experiment):
    settings, fitted, matches, _ = experiment
    match, frames = matches["demo-08"]
    no_estimates = [replace(f, players=tuple(p for p in f.players if p.detected is not False))
                    for f in frames]
    episodes = list(samples(match, no_estimates, settings["radius_m"]))
    for ep in episodes:
        assert ep.features["detected"] == ep.features["augmented"]
    summary = summarize(score(fitted, episodes), settings)
    assert summary["finding"].startswith("No scored turnover has a usable estimated position")
