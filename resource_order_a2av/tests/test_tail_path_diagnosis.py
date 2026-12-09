import pytest
from revision_20261124.diagnose_tail_path import injection_summary,overlap


def test_service_is_clipped_to_target_lifetime():
    assert overlap(0,10,5,8)==3
    assert overlap(0,4,5,8)==0


def test_injection_gap_is_not_final_delivery_wait():
    result=injection_summary([(10,50),(100,100)],0,120,100)
    assert result['max_progress_gap_ns']==90
    assert result['after_injection_ns']==20


def test_incomplete_or_nonmonotone_progress_rejected():
    with pytest.raises(ValueError):injection_summary([(10,50)],0,120,100)
    with pytest.raises(ValueError):injection_summary([(10,50),(9,100)],0,120,100)
