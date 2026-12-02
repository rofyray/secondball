"""Local development, final evaluation, and report regeneration."""
import csv
from dataclasses import asdict
from importlib.metadata import version
from math import isfinite
from pathlib import Path
import platform
import shutil
from tempfile import TemporaryDirectory

from .contracts import ARMS, CSV_FIELDS, SCHEMA_VERSION
from .episodes import samples
from .evaluation import annotate, group, summarize
from .model import compare, fit, matrices, predict
from .storage import (Replays, copy_file, digest, lock, output_folder, read, read_compressed,
                      save, signature, verify_files, write_compressed)


def runtime():
    code = Path(__file__).parent
    return {"python": platform.python_version(), "platform": platform.platform(),
            "packages": {k: version(k) for k in ("secondball","numpy","scipy","scikit-learn","shapely")},
            "science_code": {name: digest(code / name) for name in
                             ("contracts.py","episodes.py","native.py","native_audit.py","model.py","evaluation.py","workflow.py")
                             if (code / name).exists()}}


def validate_config(config):
    if config.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("Check schema_version in the configuration. Expected version 1.")
    hold = config.get("holdout")
    if not isinstance(hold, list) or len(hold) != 2 or len(set(hold)) != 2 or not all(isinstance(i,str) for i in hold):
        raise ValueError("Check holdout in the configuration. Supply two distinct reserved match IDs as strings.")
    for key in ("seed","min_bin"):
        if type(config.get(key)) is not int or config[key] < (1 if key=="min_bin" else 0):
            raise ValueError(f"Check {key} in the configuration.")
    for key in ("radius_m","family_margin","finding_margin"):
        v = config.get(key)
        if type(v) not in (float,int) or not isfinite(v) or v < 0 or key=="radius_m" and v == 0:
            raise ValueError(f"Check {key} in the configuration.")
    return config


class NativeSource:
    def __init__(self, root, audit_file=None):
        from . import native
        self.paths = native.discover(Path(root))
        if not self.paths:
            raise ValueError(f"No match exports found in {root}. Select a folder with match metadata, tracking, phases and events.")
        if audit_file:
            records = read(Path(audit_file))["matches"]
        else:
            records = [native.audit(path, detail=False) for path in self.paths.values()]
        if len(records) != len(self.paths) or {r["match_id"] for r in records} != set(self.paths):
            raise ValueError("The match audit does not cover this input folder. Run the match audit again.")
        self.audit = {r["match_id"]:r for r in records}
        self.check()
        self.matches = {mid:native.load_match(path) for mid,path in self.paths.items() if self.audit[mid]["eligible"]}

    def check(self):
        for mid, record in self.audit.items():
            verify_files(self.paths[mid], record["hashes"])

    def frames(self, mid):
        from .native import frames
        return frames(self.paths[mid], invalid_camera_periods=self.audit[mid].get("invalid_camera_periods",()))


class SyntheticSource:
    def __init__(self):
        from .synthetic import dataset
        self.data = dataset()
        self.matches = {k:v[0] for k,v in self.data.items()}
        code_hash = digest(Path(__file__).with_name("synthetic.py"))
        self.audit = {mid: {"match_id":mid,"eligible":True,"hashes":{"generator":code_hash}} for mid in self.data}

    def check(self):
        pass

    def frames(self, mid):
        return iter(self.data[mid][1])


def split(source, config):
    held = config["holdout"]
    development = sorted(set(source.matches) - set(held))
    if not set(held) <= source.matches.keys() or len(development) < 2:
        raise ValueError("Too few eligible matches for this split. Review the match exclusions in the audit.")
    return development


def split_summary(source, development, holdout):
    dev_clubs = {team for mid in development for team in (source.matches[mid].home,source.matches[mid].away)}
    final_clubs = {team for mid in holdout for team in (source.matches[mid].home,source.matches[mid].away)}
    dates = {i:record.get("date_time") for i,record in source.audit.items()}
    note = f"The reserved fixtures share {len(dev_clubs & final_clubs)} clubs with development."
    reverse = [i for i in development if any((source.matches[i].away,source.matches[i].home) ==
        (source.matches[j].home,source.matches[j].away) for j in holdout)]
    if reverse:
        names = [f"{source.matches[i].names[source.matches[i].home]} vs {source.matches[i].names[source.matches[i].away]}" for i in reverse]
        note += " Development includes the reverse fixture " + ", ".join(names) + "."
    if all(dates.get(i) for i in development + holdout):
        earliest = min(dates[i] for i in holdout)
        count = sum(dates[i] > earliest for i in development)
        note += f" {count} development matches were played after the earlier reserved fixture."
    return {"development":development,"holdout":holdout,"n_eligible":len(source.matches),"note":note}


def collect(source, mid, config, directory):
    items, windows = [], {}
    for sample in samples(source.matches[mid], source.frames(mid), config["radius_m"]):
        windows[sample.row["turnover_id"]] = sample.replay
        sample.replay = []
        items.append(sample)
    write_compressed(directory / Replays.filename(mid), windows)
    return items


def sensitivity(source, items, config):
    hold = config.get("sensitivity_match")
    excluded = set(config.get("sensitivity_exclude", [])) | {hold} | set(config["holdout"])
    if hold not in source.matches or hold in config["holdout"]:
        return {"status":"unavailable","reason":"validation fixture unavailable"}
    match = source.matches[hold]
    clubs = {match.home,match.away}
    ids = [mid for mid,m in source.matches.items() if mid not in excluded and not clubs & {m.home,m.away}]
    training = [s for s in items if s.row["match_id"] in ids and s.row["outcome"] is not None and not s.row["forecast_reason"]]
    testing = [s for s in items if s.row["match_id"] == hold]
    meta = {"validation_match":hold,"fit_matches":sorted({s.row["match_id"] for s in training}), "family":"logistic"}
    if len({s.row["outcome"] for s in training}) < 2 or not testing:
        return {**meta,"status":"unavailable","reason":"insufficient isolated fit or validation rows"}
    # Prespecified logistic family and fixed hyperparameters; no primary data-driven selection enters this check.
    import numpy as np
    tx, vx = matrices(training), matrices(testing)
    pred = {arm:predict(fit(tx[arm], np.array([s.row["outcome"] for s in training]), "logistic", config["seed"]), vx[arm])
            for arm in ARMS}
    rows = [s.row.copy() for s in testing]
    annotate(rows,pred,"sensitivity","sensitivity")
    return {**meta,"status":"available","summary":group(hold,[r for r in rows if r["paired_score_eligible"]])}


def write_outputs(out, manifest, rows, results):
    from .report import render
    with (out/"turnovers.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    save(out/"rows.json", rows)
    save(out/"results.json", results)
    save(out/"audit.json", {"schema_version":1,"matches":list(manifest["audit"].values())})
    render(out, manifest, rows, Replays(out/"windows", rows), results)
    # Rendering may create a local chunk directory. Verify all public and scientific outputs on reuse.
    manifest["outputs"] = {p.relative_to(out).as_posix():digest(p) for p in sorted(out.rglob("*"))
                           if p.is_file() and p.name != "run.json"}
    save(out/"run.json", manifest)


def develop(source, config, out, synthetic=False):
    validate_config(config)
    ids = split(source, config)
    env = runtime()
    audit = source.audit
    hashes = {mid:r["hashes"] for mid,r in audit.items()}
    run_id = signature([config, hashes, env])[:24]
    with output_folder(out) as stage:
        windows = stage/"windows"
        windows.mkdir()
        items = []
        for mid in ids:
            items.extend(collect(source,mid,config,windows))
        models, predictions, selection = compare(items,config)
        chosen = selection["selected"]
        rows = [s.row for s in items]
        sens = sensitivity(source,items,config)
        annotate(rows,predictions[chosen],"development_oof",run_id)
        configurations = []
        for i, row in enumerate(rows):
            record = {"turnover_id":row["turnover_id"], "match_id":row["match_id"], "outcome":row["outcome"],
                      "eligible":row["paired_score_eligible"]}
            for family,arms in predictions.items():
                for arm,probs in arms.items():
                    record[f"{family}_{arm}"] = None if row["forecast_reason"] else float(probs[i])
            configurations.append(record)
        save(stage/"development-predictions.json", configurations)
        saved = {"schema_version":1,"run_id":run_id,"models":models,"config":config,"inputs":hashes,"runtime":env,
                 "development":ids,"holdout":config["holdout"],"selection":selection,"sensitivity":sens,
                 "eligible":sorted(source.matches),"inventory":audit}
        save(stage/"freeze.json",saved)
        mid = "1886347"
        qualifying = next((r for r in rows if r["match_id"]==mid and r["outcome"]==1 and r["n_estimated"]
                           and r["local_coverage_fraction"] is not None and not r["forecast_reason"]), None)
        manifest = {"schema_version":1,"kind":"synthetic" if synthetic else "development","run_id":run_id,
                    "family":chosen,"config":config,"runtime":env,"matches":{i:asdict(source.matches[i]) for i in ids},
                    "audit":audit,"development":ids,"holdout":config["holdout"],"inputs":hashes,
                    "example_turnover_id":qualifying["turnover_id"] if qualifying else None,
                    "selection":selection,"sensitivity":sens,"freeze_sha256":digest(stage/"freeze.json"),
                    "split":split_summary(source,ids,config["holdout"]),
                    "excluded_matches":{i:r["reasons"] for i,r in audit.items() if not r["eligible"]}}
        results = summarize(rows,config,ids)
        results["sensitivity"]=sens
        source.check()
        write_outputs(stage,manifest,rows,results)
    return manifest


def rebuild(run, out):
    run, out = Path(run), Path(out)
    manifest = read(run/"run.json")
    hashes = manifest.pop("outputs")
    verify_files(run, hashes)
    rows, results = read(run/"rows.json"), read(run/"results.json")
    with output_folder(out) as stage:
        for name in hashes:
            if name.startswith("windows/") or name in ("freeze.json","development-predictions.json"):
                copy_file(run/name,stage/name)
        manifest["rendered_from"]=manifest["run_id"]
        write_outputs(stage,manifest,rows,results)


def final(source, run, out, synthetic=False):
    run, out = Path(run), Path(out)
    if not (run/"freeze.json").is_file():
        raise ValueError(f"No frozen development run found in {run}. Run secondball develop before scoring the reserved matches.")
    original = read(run/"run.json")
    frozen = read(run/"freeze.json")
    current_hash = digest(run/"freeze.json")
    if (original.get("rendered_from") or current_hash != original["freeze_sha256"] or
        frozen["inputs"] != {mid:r["hashes"] for mid,r in source.audit.items()} or
        frozen["eligible"] != sorted(source.matches) or frozen["runtime"] != runtime()):
        raise ValueError(f"The saved evaluation uses different files or settings. Check the hashes in {run/'run.json'}.")
    final_id = signature([current_hash, "final"])[:24]
    journal = run/".final"/final_id
    journal.mkdir(parents=True,exist_ok=True)
    with lock(journal/"evaluation.lock"):
        source.check()
        bundle = journal/"complete"
        if not bundle.exists():
            config = frozen["config"]
            # Reject an occupied user destination before consuming any final outcomes.
            if out.exists() and (not out.is_dir() or any(out.iterdir())):
                raise ValueError(f"{out} already contains another run. Choose an empty output folder.")
            groups = []
            for mid in config["holdout"]:
                entry = journal/Replays.filename(mid).split(".")[0]
                if not entry.exists():
                    with output_folder(entry) as checkpoint:
                        items = collect(source,mid,config,checkpoint)
                        rows = [s.row for s in items]
                        if rows:
                            x = matrices(items)
                            pred = {a:predict(frozen["models"][a],x[a]) for a in ARMS}
                            annotate(rows,pred,"final_holdout",final_id)
                        verify = {p.name:digest(p) for p in checkpoint.iterdir()}
                        save(checkpoint/"rows.json",rows)
                        verify["rows.json"]=digest(checkpoint/"rows.json")
                        save(checkpoint/"receipt.json",{"freeze":current_hash,"hashes":verify})
                receipt = read(entry/"receipt.json")
                if receipt["freeze"] != current_hash:
                    raise ValueError("The final checkpoint refers to a different frozen model.")
                verify_files(entry,receipt["hashes"])
                groups.append((mid,entry))
            with output_folder(bundle) as stage:
                rows=[]
                for mid,entry in groups:
                    name = Replays.filename(mid)
                    copy_file(entry/name,stage/"windows"/name)
                    rows.extend(read(entry/"rows.json"))
                results = summarize(rows,config,config["holdout"])
                results["sensitivity"]=frozen["sensitivity"]
                manifest = {**original,"kind":"synthetic" if synthetic else "final","run_id":final_id,
                            "parent_run":frozen["run_id"],"matches":{i:asdict(source.matches[i]) for i,_ in groups},
                            "example_turnover_id":None,"freeze_sha256":current_hash}
                manifest.pop("outputs",None)
                source.check()
                write_outputs(stage,manifest,rows,results)
        manifest = read(bundle/"run.json")
        verify_files(bundle,manifest["outputs"])
        if out.exists() and (out/"run.json").is_file() and digest(out/"run.json")==digest(bundle/"run.json"):
            verify_files(out,manifest["outputs"])
            return manifest
        with output_folder(out) as stage:
            shutil.copytree(bundle,stage,dirs_exist_ok=True)
        return manifest


def demo(out):
    from .synthetic import config
    source = SyntheticSource()
    with TemporaryDirectory(prefix="secondball-demo-") as tmp:
        dev = Path(tmp)/"development"
        develop(source, config(), dev, synthetic=True)
        return final(source, dev, out, synthetic=True)
