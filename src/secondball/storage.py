"""Atomic local run bundles, hash checks and bounded replay access."""
from collections.abc import Mapping
from contextlib import contextmanager
import fcntl
import gzip
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory


def digest(path):
    h = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def signature(value):
    return sha256(encode(value)).hexdigest()


def save(path, value):
    path.write_bytes(encode(value))


def read(path):
    return json.loads(path.read_bytes())


def write_compressed(path, value):
    with path.open("wb") as stream, gzip.GzipFile(fileobj=stream, mode="wb", mtime=0, filename="", compresslevel=2) as gz:
        gz.write(encode(value))


def read_compressed(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        return json.load(file)


@contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


@contextmanager
def output_folder(target):
    target = Path(target).absolute()
    with lock(target.parent / f".{target.name}.lock"):
        if target.is_symlink() or target.exists() and (not target.is_dir() or any(target.iterdir())):
            raise ValueError(f"{target} already contains another run. Choose an empty output folder.")
        with TemporaryDirectory(dir=target.parent, prefix=".secondball-") as temp:
            stage = Path(temp) / "bundle"
            stage.mkdir()
            yield stage
            if target.exists():
                target.rmdir()
            stage.rename(target)


class Replays(Mapping):
    """Each file holds the episode windows of a single match."""

    def __init__(self, root, rows):
        self.root = root
        self.index = {r["turnover_id"]: r["match_id"] for r in rows}
        self.cached_match = None
        self.cache = {}

    @staticmethod
    def filename(mid):
        return signature(mid)[:24] + ".json.gz"

    def __getitem__(self, key):
        mid = self.index[key]
        if self.cached_match != mid:
            self.cache = read_compressed(self.root / self.filename(mid))
            self.cached_match = mid
        return self.cache[key]

    def __iter__(self):
        return iter(self.index)

    def __len__(self):
        return len(self.index)


def verify_files(root, hashes):
    for name, expected in hashes.items():
        path = (root / name).resolve()
        if not path.is_relative_to(root.resolve()) or not path.is_file() or digest(path) != expected:
            raise ValueError(f"The saved evaluation uses different files or settings. Check {name} in {root}.")


def copy_file(source, dest):
    dest.parent.mkdir(exist_ok=True, parents=True)
    shutil.copyfile(source, dest)
