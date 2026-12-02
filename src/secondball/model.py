"""Fixed hyperparameters, leave-one-match-out development and portable JSON models."""
from statistics import mean
import numpy as np
from scipy.special import expit
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.linear_model import LogisticRegression

from .contracts import ARMS
from .evaluation import band, losses

FAMILIES = ("logistic", "boosted")


def transform(x, medians):
    missing = ~np.isfinite(x)
    return np.column_stack((np.where(missing, medians, x), missing.astype(float)))


def fit(x, y, family, seed):
    if len(np.unique(y)) != 2:
        raise ValueError("Training requires verified regains and verified five-second non-regains in each fit.")
    medians = [float(np.median(col[np.isfinite(col)])) if np.any(np.isfinite(col)) else 0. for col in x.T]
    design = transform(x, medians)
    center, scale = design.mean(axis=0), design.std(axis=0)
    scale[scale < 1e-12] = 1
    standardized = (design - center) / scale
    record = {"family": family, "medians": medians, "center": center.tolist(), "scale": scale.tolist()}
    if family == "logistic":
        model = LogisticRegression(C=1., max_iter=1000, random_state=seed).fit(standardized, y)
        record.update(coef=model.coef_[0].tolist(), intercept=float(model.intercept_[0]))
    else:
        model = GradientBoostingClassifier(n_estimators=40, learning_rate=0.05, max_depth=2,
                                           min_samples_leaf=5, random_state=seed).fit(standardized, y)
        prior = y.mean()
        trees = []
        for estimator in model.estimators_[:, 0]:
            tree = estimator.tree_
            trees.append({"left": tree.children_left.tolist(), "right": tree.children_right.tolist(),
                          "feature": tree.feature.tolist(), "threshold": tree.threshold.tolist(),
                          "value": tree.value[:, 0, 0].tolist()})
        record.update(intercept=float(np.log(prior / (1 - prior))), rate=0.05, trees=trees)
    if not np.allclose(predict(record, x), model.predict_proba(standardized)[:, 1], atol=1e-12, rtol=0):
        raise RuntimeError("Frozen model failed its probability round-trip.")
    return record


def predict(model, x):
    design = (transform(x, model["medians"]) - model["center"]) / model["scale"]
    if model["family"] == "logistic":
        return expit(design @ model["coef"] + model["intercept"])
    design = design.astype(np.float32)
    scores = np.full(len(x), model["intercept"])
    for tree in model["trees"]:
        nodes = np.zeros(len(x), dtype=int)
        for depth in range(2):
            active = np.asarray(tree["left"])[nodes] >= 0
            ids = nodes[active]
            features = np.asarray(tree["feature"])[ids]
            left = design[active, features].astype(float) <= np.asarray(tree["threshold"])[ids]
            nodes[active] = np.where(left, np.asarray(tree["left"])[ids], np.asarray(tree["right"])[ids])
        scores += model["rate"] * np.asarray(tree["value"])[nodes]
    return expit(scores)


def matrices(samples):
    return {arm: np.asarray([s.features[arm] for s in samples], dtype=float).reshape(len(samples), 2 if arm=="location" else 7)
            for arm in ARMS}


def compare(samples, config):
    x = matrices(samples)
    y = np.array([s.row["outcome"] for s in samples], dtype=float)
    ids = np.array([s.row["match_id"] for s in samples])
    valid = np.isfinite(y) & np.array([not s.row["forecast_reason"] for s in samples], dtype=bool)
    matches = sorted(set(ids))
    if len(matches) < 2:
        raise ValueError("Too few eligible matches for development folds.")
    stats, oof, folds = {}, {}, {}
    for family in FAMILIES:
        forecast = {arm: np.empty(len(samples)) for arm in ARMS}
        stats[family] = {}
        for mid in matches:
            train = (ids != mid) & valid
            test = ids == mid
            folds[mid] = sorted(set(ids[train]))
            for arm in ARMS:
                try:
                    model = fit(x[arm][train], y[train], family, config["seed"])
                except ValueError as error:
                    raise ValueError(f"A model could not be fitted in development fold {mid}. {error}") from error
                forecast[arm][test] = predict(model, x[arm][test])
        for arm in ARMS:
            scored = np.array([losses(p, outcome) for p, outcome in zip(forecast[arm][valid], y[valid])])
            stats[family][arm] = {"log_loss": float(scored[:, 0].mean()), "brier": float(scored[:, 1].mean()),
                "n": int(valid.sum()), "by_match": {m: float(scored[ids[valid] == m, 0].mean())
                    for m in matches if np.any(valid & (ids == m))}}
            p = forecast[arm][valid]
            y_valid = y[valid]
            bins = np.array([band(value,5) for value in p])
            stats[family][arm]["calibration"] = [
                {"bin":i, "n":int(sum(bins==i)), "mean":float(p[bins==i].mean()) if any(bins==i) else None,
                 "actual":float(y_valid[bins==i].mean()) if any(bins==i) else None} for i in range(5)]
            stats[family][arm]["brier_by_match"] = {m:float(scored[ids[valid] == m,1].mean())
                                                    for m in matches if any(valid & (ids == m))}
        oof[family] = forecast
    # Average improvements across the two shape arms; require a majority of matches.
    arms = ("detected", "augmented")
    gain = mean(stats["logistic"][arm]["log_loss"] - stats["boosted"][arm]["log_loss"] for arm in arms)
    supported = list(stats["logistic"]["detected"]["by_match"])
    gains = {m:mean(stats["logistic"][arm]["by_match"][m] - stats["boosted"][arm]["by_match"][m]
                    for arm in arms) for m in supported}
    wins = sum(value > 0 for value in gains.values())
    weights = {m:int(np.sum(valid & (ids == m))) for m in supported}
    leave_one_out = {m:sum(weights[k] * gains[k] for k in supported if k != m) /
                     sum(weights[k] for k in supported if k != m) for m in supported if len(supported)>1}
    robust = bool(leave_one_out) and min(leave_one_out.values()) >= config["family_margin"]
    family = "boosted" if gain >= config["family_margin"] and wins > len(supported)/2 and robust else "logistic"
    frozen = {arm: fit(x[arm][valid], y[valid], family, config["seed"]) for arm in ARMS}
    selection = {"scores": stats, "fold_training_matches": folds, "selected": family,
                 "boosted_log_loss_gain": gain, "boosted_winning_matches": wins,
                 "gain_excluding_each_match":leave_one_out,
                 "rule": "Shape-arm gain reaches the margin, still reaches it after dropping any single match, and wins a strict majority."}
    return frozen, oof, selection
