"""Independently reconcile a saved SecondBall result to its turnover CSV."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import mean


def reconcile(run):
    manifest = json.loads((run / "run.json").read_text())
    results = json.loads((run / "results.json").read_text())
    with (run / "turnovers.csv").open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len({r["turnover_id"] for r in rows}) == len(rows)
    eligible = []
    for r in rows:
        paired = bool(r["outcome"] and all(r["p_" + arm] for arm in ("location","detected","augmented")))
        assert paired == (r["paired_score_eligible"] == "True")
        assert int(r["max_feature_frame"]) <= int(r["t0_frame"])
        if paired:
            assert math.isclose(float(r["delta_pp"]),100*(float(r["p_augmented"])-float(r["p_detected"])),abs_tol=1e-12)
            eligible.append(r)
    def check(value, actual):
        assert value is actual if value is None or actual is None else math.isclose(value,actual,abs_tol=1e-12)
    def check_group(group, members):
        assert len(members)==group["n"]
        assert sum(int(r["outcome"]) for r in members)==group["regains"]
        scores={}
        for arm in ("location","detected","augmented"):
            pairs=[(float(r["p_"+arm]),int(r["outcome"])) for r in members]
            scores[arm]=[
                mean(-math.log(max(1e-15,p if y else 1-p)) for p,y in pairs) if pairs else None,
                mean((p-y)**2 for p,y in pairs) if pairs else None,
            ]
        for index,key in enumerate(("log_loss","brier")):
            for arm in scores:
                check(scores[arm][index],group[key][arm])
            check(scores["augmented"][index]-scores["detected"][index] if members else None,group[key]["delta"])
    check_group(results["groups"]["overall"][0],eligible)
    for g in results["groups"]["match"]:
        check_group(g,[r for r in eligible if r["match_id"]==g["label"]])
    for name,field in (("visibility","visibility_fraction"),("coverage","local_coverage_fraction")):
        for i,g in enumerate(results["groups"][name]):
            members = [r for r in eligible if (min(int(4*float(r[field])),3) if r[field] else 4)==i]
            check_group(g,members)
    for arm in ("location","detected","augmented"):
        cells=[b for b in results["calibration"] if b["arm"]==arm]
        assert len(cells)==5
        for i,b in enumerate(cells):
            members=[r for r in eligible if min(4,int(5*float(r["p_"+arm])))==i]
            assert b["n"]==len(members)
            check(mean(float(r["p_"+arm]) for r in members) if members else None,b["mean"])
            check(mean(int(r["outcome"]) for r in members) if members else None,b["actual"])
    assert sum(results["exclusions"].values())==len(rows)-len(eligible)
    with (run/"turnovers.csv").open("rb") as f:
        sha=hashlib.file_digest(f,"sha256").hexdigest()
    assert sha == manifest["outputs"]["turnovers.csv"]
    return {"run_id":manifest["run_id"],"csv_sha256":sha,"rows":len(rows),"paired":len(eligible),
            "match_groups":len(results["groups"]["match"]),"calibration_cells":len(results["calibration"]),
            "visibility_groups":len(results["groups"]["visibility"]),"coverage_groups":len(results["groups"]["coverage"])}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run",type=Path)
    print(json.dumps(reconcile(parser.parse_args().run),indent=2))
