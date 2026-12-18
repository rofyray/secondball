import os
import subprocess
import sys
from pathlib import Path
import pytest


def cli(*args):
    return subprocess.run([sys.executable,"-m","secondball.cli",*map(str,args)],capture_output=True,text=True)


@pytest.fixture(scope="module")
def example(tmp_path_factory):
    out = tmp_path_factory.mktemp("walkthrough") / "example"
    done = cli("demo", "--out", out)
    assert done.returncode == 0, done.stderr
    assert "synthetic" in done.stdout
    return out


def test_missing_input_then_demo_and_reopen(tmp_path, example):
    out=tmp_path/"out"
    fail=cli("audit","--matches",tmp_path/"absent","--out",out)
    assert fail.returncode and "Cannot read" in fail.stderr
    assert not out.exists()
    out = example
    for name in ("report.html","turnovers.csv","run.json","audit.json"):
        assert (out/name).is_file()
    collide=cli("demo","--out",out)
    assert collide.returncode and "already contains another run" in collide.stderr
    rebuilt=tmp_path/"again"
    assert cli("report","--run",out,"--out",rebuilt).returncode==0
    assert (out/"turnovers.csv").read_bytes()==(rebuilt/"turnovers.csv").read_bytes()


@pytest.mark.skipif(os.geteuid()==0,reason="filesystem permissions cannot be exercised as root")
def test_destination_without_write_permission(tmp_path, example):
    folder=tmp_path/"private"
    folder.mkdir()
    folder.chmod(0o500)
    try:
        result=cli("report","--run",example,"--out",folder/"blocked")
        assert result.returncode and "Could not save blocked" in result.stderr
        assert not (folder/"blocked").exists()
    finally:
        folder.chmod(0o700)

    assert cli("report","--run",example,"--out",folder/"blocked").returncode==0


def test_lfs_pointer_returns_specific_recovery(tmp_path):
    parent=tmp_path/"matches"
    match=parent/"123"
    match.mkdir(parents=True)
    for suffix in ("match.json","phases_of_play.csv","dynamic_events.csv"):
        (match/f"123_{suffix}").touch()
    (match/"123_tracking_extrapolated.jsonl").write_text("version https://git-lfs.github.com/spec/v1\n")
    result=cli("audit","--matches",parent,"--out",tmp_path/"audit")
    assert result.returncode and "Git LFS pointer" in result.stdout and "Download the tracking payload" in result.stdout


@pytest.mark.parametrize("manifest", [None, "{}", "{"])
def test_unreadable_saved_run_names_the_recovery(tmp_path, manifest):
    run = tmp_path / "run"
    if manifest is not None:
        run.mkdir()
        (run / "run.json").write_text(manifest, encoding="utf-8")
    result = cli("report", "--run", run, "--out", tmp_path / "out")
    assert result.returncode and "Could not read the saved run" in result.stderr
    assert not (tmp_path / "out").exists()


def test_demo_names_the_report_once(example):
    assert cli("demo", "--out", example.parent / "again").stdout.count("report.html") == 1
