import pytest
from revision_20261124.summarize_recovery_score import compare


def row(method,predicted,actual,status='success'):
    return dict(method=method,predicted_ns=predicted,actual_ns=actual,recovery_us=900.,status=status)


def test_ties_are_not_counted_as_successful_rankings():
    out=compare([row('a',100,100),row('b',100,120),row('c',90,130)])
    assert [r['result'] for r in out['comparisons']]==['prediction-tie','wrong','wrong']


def test_failures_are_separate_not_zero_completion():
    failed=dict(status='failed',method='c',recovery_us=900)
    out=compare([row('a',100,100),row('b',110,120),failed])
    assert len(out['comparisons'])==1 and out['comparisons'][0]['result']=='correct'
    assert out['failed']==[failed]


def test_duplicate_cell_rejected():
    with pytest.raises(ValueError,match='duplicate'):compare([row('a',1,1),row('a',2,2)])
