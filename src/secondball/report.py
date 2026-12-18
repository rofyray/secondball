"""A portable report with a small shell and replay frames loaded from local files."""
import json
from collections import defaultdict
from importlib.resources import files
from pathlib import Path
from typing import Mapping


def _json(value):
    """Embed JSON in an HTML or JavaScript script without interpreting input as markup."""
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":")).replace("<", "\\u003c")


def render(out: Path, manifest: dict, rows: list[dict], replays: Mapping, results: dict) -> None:
    """Render saved predictions only. All assets open directly from disk, offline."""
    assets = files("secondball").joinpath("assets")
    out.mkdir(parents=True, exist_ok=True)
    data_dir = out / "replay-data"
    data_dir.mkdir(exist_ok=True)
    matches = defaultdict(list)
    for row in rows:
        matches[str(row["match_id"])].append(row["turnover_id"])
    chunks = {}
    chunk_number = 0
    for turn_ids in matches.values():
        for start in range(0, len(turn_ids), 12):
            ids = turn_ids[start:start + 12]
            filename = f"frames-{chunk_number}.js"
            payload = {turn_id: replays.get(turn_id, []) for turn_id in ids}
            (data_dir / filename).write_text(
                f"SecondBallFrames({chunk_number},{_json(payload)});\n", encoding="utf-8"
            )
            chunks.update((turn_id, chunk_number) for turn_id in ids)
            chunk_number += 1

    # Keep bulky audit tables, input hashes and model fit lineage in run.json.
    keys = ("kind", "family", "run_id", "config", "matches", "example_turnover_id",
            "split", "provider", "excluded_matches")
    meta = {k: manifest[k] for k in keys if k in manifest}
    # The unseen-club check names a development match that the final manifest's matches omit.
    checked = (manifest.get("audit") or {}).get(str((results.get("sensitivity") or {}).get("validation_match")))
    if checked and checked.get("team_names"):
        meta["sensitivity_match"] = {k: checked[k] for k in ("home", "away")} | {"names": checked["team_names"]}
    data = {"meta": meta, "rows": rows, "chunks": chunks, "results": results}
    template = assets.joinpath("report.html").read_text(encoding="utf-8")
    for token, filename in (("/*FONTS*/", "fonts.css"), ("/*STYLE*/", "report.css"), ("/*SCRIPT*/", "report.js")):
        template = template.replace(token, assets.joinpath(filename).read_text(encoding="utf-8"))
    (out / "report.html").write_text(template.replace("/*DATA*/", _json(data)), encoding="utf-8")
