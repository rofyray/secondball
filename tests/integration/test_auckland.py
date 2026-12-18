import os
from pathlib import Path

import pytest

from secondball.native import AUCKLAND_SHA, audit


def test_actual_auckland():
    path=Path(os.environ.get("SECONDBALL_MATCHES",".local/matches"))/"1886347"
    if not path.exists():
        pytest.skip("Set SECONDBALL_MATCHES to run the required real-data acceptance check.")
    result=audit(path,detail=True)
    assert result["eligible"],result["reasons"]
    assert result["hashes"]["1886347_tracking_extrapolated.jsonl"]==AUCKLAND_SHA
    assert result["replay_example"]["turnover_id"]=="1886347:1:286"
    assert result["replay_example"]["regain_frame"]==326
    assert len(result["candidates"])==5 and not any(c["exact_cutoff_verified"] for c in result["candidates"])
    for p in ("1","2"):
        assert result["residuals"][p+"/possession_player/signed"]["median_m"]<1
        assert result["periods"][p]["inside_native"]>result["periods"][p]["inside_rotated"]
