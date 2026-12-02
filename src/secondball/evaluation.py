"""Paired scores use one common cohort. Loss deltas are in score units."""
from collections import Counter
from math import isfinite, log
from statistics import mean

from .contracts import ARMS


def losses(probability, outcome):
    if outcome not in (0, 1) or not isfinite(probability) or not 0 <= probability <= 1:
        raise ValueError("Expected a finite binary forecast and a verified outcome.")
    realized = probability if outcome else 1 - probability
    return -log(max(realized, 1e-15)), (probability - outcome) ** 2


def group(label, rows):
    result = {"label": label, "n": len(rows), "regains": sum(r["outcome"] for r in rows)}
    for index, metric in enumerate(("log_loss", "brier")):
        values = {arm: mean(losses(r["p_" + arm], r["outcome"])[index] for r in rows)
                  if rows else None for arm in ARMS}
        values["delta"] = values["augmented"] - values["detected"] if rows else None
        result[metric] = values
    return result


def annotate(rows, predictions, kind, run_id):
    for index, row in enumerate(rows):
        row.update(prediction_set=kind, run_id=run_id)
        for arm in ARMS:
            row["p_" + arm] = None if row["forecast_reason"] else float(predictions[arm][index])
        paired = row["outcome"] is not None and not row["forecast_reason"]
        row["paired_score_eligible"] = paired
        row["score_exclusion"] = None if paired else row["outcome_reason"] or row["forecast_reason"]
        row["delta_pp"] = None if row["forecast_reason"] else 100 * (row["p_augmented"] - row["p_detected"])


def band(value, bins):
    return min(int(value * bins), bins - 1)


def summarize(rows, config, match_ids=()):
    paired = [row for row in rows if row["paired_score_eligible"]]
    all_matches = list(dict.fromkeys([*match_ids, *(row["match_id"] for row in rows)]))
    groups = {"overall": [group("All scored turnovers", paired)],
              "match": [group(mid, [r for r in paired if r["match_id"] == mid]) for mid in all_matches]}
    labels = ["0 to <25%", "25 to <50%", "50 to <75%", "75 to 100%", "Unavailable"]
    for key, field in (("visibility", "visibility_fraction"), ("coverage", "local_coverage_fraction")):
        buckets = [[] for _ in labels]
        for row in paired:
            value = row[field]
            buckets[4 if value is None else band(value, 4)].append(row)
        groups[key] = [group(label, bucket) for label, bucket in zip(labels, buckets)]
    calibration = []
    for arm in ARMS:
        for i in range(5):
            values = [r for r in paired if band(r["p_" + arm], 5) == i]
            calibration.append({"arm": arm, "bin": f"{20*i} to {'<' if i<4 else ''}{20*(i+1)}%",
                                "n": len(values), "mean": mean(r["p_"+arm] for r in values) if values else None,
                                "actual": mean(r["outcome"] for r in values) if values else None})
    n = len(paired)
    delta = groups["overall"][0]["log_loss"]["delta"]
    if not paired:
        finding = "No turnovers have both forecasts and a verified outcome."
    elif not any(r["n_estimated"] for r in paired):
        finding = "No scored turnover has a usable estimated position at the loss. These matches cannot show what adding estimates changes."
    elif (abs(delta) >= config["finding_margin"] and len(all_matches) >= 2
          and all(g["n"] >= config["min_bin"] and g["log_loss"]["delta"] * delta > 0 for g in groups["match"])):
        verb = "lowered" if delta < 0 else "raised"
        finding = f"Adding estimated positions {verb} pooled log loss by {abs(delta):.4f} across {n} turnovers."
    else:
        finding = f"These matches leave the effect of estimated positions uncertain. The change in pooled log loss was {delta:+.4f} across {n} turnovers."
    return {"groups": groups, "calibration": calibration,
            "exclusions": dict(Counter(r["score_exclusion"] for r in rows if not r["paired_score_eligible"])),
            "finding": finding}
