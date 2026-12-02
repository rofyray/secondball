"""Fetch pinned Cup exports to a private local directory. Validate LFS payloads."""
import argparse
import concurrent.futures
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

REVISION = "4340d274572876239c154c90bc507a9b3250a656"
RAW = f"https://raw.githubusercontent.com/SkillCorner/opendata/{REVISION}/data"
MEDIA = f"https://media.githubusercontent.com/media/SkillCorner/opendata/{REVISION}/data"


def fetch(url, path, size=None, digest=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
    try:
        subprocess.run(["curl", "-LfSs", "--retry", "3", "--connect-timeout", "15",
                        "-o", str(tmp), url], check=True)
        if size is not None and tmp.stat().st_size != size:
            raise ValueError(f"Unexpected payload size for {path.name}: {tmp.stat().st_size}")
        if digest is not None:
            with tmp.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                    raise ValueError(f"Checksum failed for {path.name}")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def download(root, match):
    if not str(match).isdigit():
        raise ValueError("A match ID must be numeric.")
    folder = root / str(match)
    for suffix in ("match.json", "phases_of_play.csv", "dynamic_events.csv", "tracking_extrapolated.jsonl"):
        name = f"{match}_{suffix}"
        url = f"{RAW}/matches/{match}/{name}"
        path = folder / name
        if suffix.endswith("jsonl"):
            pointer = folder / (name + ".lfs")
            fetch(url, pointer)
            lines = pointer.read_text()
            digest = re.search(r"^oid sha256:([0-9a-f]{64})$", lines, re.M).group(1)
            size = int(re.search(r"^size (\d+)$", lines, re.M).group(1))
            if path.is_file() and path.stat().st_size == size:
                with path.open("rb") as source:
                    if hashlib.file_digest(source, "sha256").hexdigest() == digest:
                        continue
            fetch(f"{MEDIA}/matches/{match}/{name}", path, size, digest)
        else:
            fetch(url, path)
    print(f"Verified pinned files for {match}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--match")
    group.add_argument("--remaining", action="store_true", help="Use after completing the Auckland audit.")
    args = parser.parse_args()
    if args.match:
        download(args.out, args.match)
    else:
        index = args.out / "matches.json"
        fetch(f"{RAW}/matches.json", index)
        ids = [m["id"] for m in json.loads(index.read_text()) if str(m["id"]) != "1886347"]
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda m: download(args.out, m), ids))
