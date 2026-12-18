import math
import pytest
from secondball.evaluation import losses, summarize
from secondball.workflow import validate_config
from secondball.synthetic import config


def row(mid, p, q, outcome):
    return dict(match_id=mid, outcome=outcome, paired_score_eligible=True, p_location=0.5,
                p_detected=p, p_augmented=q, n_estimated=2, local_coverage_fraction=None, visibility_fraction=1)


def test_score_units_and_pooled_weights():
    assert losses(.8,1) == pytest.approx((-math.log(.8), .04))
    assert losses(.2,0) == pytest.approx((-math.log(.8), .04))
    assert losses(0,1)[0] == pytest.approx(-math.log(1e-15))
    rows = [row("a",.5,.7,1)] * 3 + [row("b",.5,.7,0)]
    result = summarize(rows,config(),["a","b","empty"])
    all_score = result["groups"]["overall"][0]
    assert all_score["log_loss"]["delta"] == pytest.approx((-3*math.log(.7)-math.log(.3))/4 + math.log(.5))
    assert result["groups"]["coverage"][-1]["n"]==4
    assert result["groups"]["match"][-1]["brier"]["delta"] is None
    bins = [r for r in result["calibration"] if r["arm"]=="augmented" and r["n"]]
    assert len(bins)==1 and bins[0]["actual"]==.75 and bins[0]["n"]==4


@pytest.mark.parametrize("p",[-.01,1.1,float("nan"),float("inf")])
def test_bad_probability(p):
    with pytest.raises(ValueError):
        losses(p,1)


@pytest.mark.parametrize("key,value",[("holdout",["a","a"]),("min_bin",-1),("radius_m",0),("seed",True)])
def test_bad_config(key,value):
    with pytest.raises(ValueError):
        validate_config({**config(),key:value})
