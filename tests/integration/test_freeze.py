from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pytest
from secondball import workflow
from secondball.storage import digest, read, save
from secondball.synthetic import config


@pytest.fixture(scope="module")
def development(tmp_path_factory):
    root = tmp_path_factory.mktemp("secondball")
    source = workflow.SyntheticSource()
    path = root/"development"
    workflow.develop(source,config(),path,synthetic=True)
    return source,path


def test_isolation_and_incomplete_retry(development, tmp_path, monkeypatch):
    # Use a private copy of the freeze so its first final evaluation is isolated.
    import shutil
    source,original = development
    dev = tmp_path/"development"
    dev.mkdir()
    for filename in ("run.json","freeze.json"):
        shutil.copyfile(original/filename,dev/filename)
    frozen=read(dev/"freeze.json")
    reserved=frozen["holdout"]
    assert set(frozen["development"]).isdisjoint(reserved)
    assert all(key not in training and not set(reserved).intersection(training)
               for key,training in frozen["selection"]["fold_training_matches"].items())
    assert frozen["sensitivity"]["fit_matches"]==["demo-01","demo-02","demo-03","demo-04"]
    seen=[]
    original_collect=workflow.collect
    def interrupt(src,mid,cfg,directory):
        seen.append(mid)
        if seen==reserved:
            raise OSError("simulated interruption")
        return original_collect(src,mid,cfg,directory)
    monkeypatch.setattr(workflow,"collect",interrupt)
    destination=tmp_path/"first"
    with pytest.raises(OSError,match="simulated"):
        workflow.final(source,dev,destination,True)
    assert not destination.exists()
    with ThreadPoolExecutor(2) as executor:
        futures=[executor.submit(workflow.final,source,dev,out,True)
                 for out in (destination,tmp_path/"second")]
        for task in futures:
            assert task.result()["kind"]=="synthetic"
    assert seen==[reserved[0],reserved[1],reserved[1]]
    assert digest(destination/"turnovers.csv")==digest(tmp_path/"second"/"turnovers.csv")
    assert workflow.final(source,dev,destination,True)["parent_run"]==frozen["run_id"]
    workflow.rebuild(destination,tmp_path/"rebuilt")
    assert digest(destination/"turnovers.csv")==digest(tmp_path/"rebuilt"/"turnovers.csv")
    frozen["config"]["seed"]+=1
    save(dev/"freeze.json",frozen)
    with pytest.raises(ValueError,match="different"):
        workflow.final(source,dev,destination,True)


def test_no_overwrite_and_verify_sources(development,tmp_path):
    import copy
    source,dev=development
    out=tmp_path/"occupied"
    out.mkdir()
    (out/"keep").write_text("preserve me")
    with pytest.raises(ValueError,match="another run"):
        workflow.rebuild(dev,out)
    assert (out/"keep").read_text()=="preserve me"
    changed=copy.copy(source)
    changed.audit=copy.deepcopy(source.audit)
    changed.audit["demo-01"]["hashes"]["generator"]="different"
    with pytest.raises(ValueError,match="different"):
        workflow.final(changed,dev,out,True)
