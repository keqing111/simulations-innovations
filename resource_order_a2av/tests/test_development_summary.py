import pytest
from revision_20261125.summarize_development import same_transport, reduction
from revision_20261124.summarize_fast_comparison import EXECUTOR_FIELDS


def test_comparison_requires_actual_equal_contracts():
    row={k:'fixed' for k in EXECUTOR_FIELDS}
    row['remote_slots']=4
    same_transport(row,dict(row))
    for key in (*EXECUTOR_FIELDS,'remote_slots'):
        different=dict(row);different[key]='other'
        with pytest.raises(ValueError):same_transport(row,different)
        missing=dict(row);del missing[key]
        with pytest.raises(ValueError):same_transport(row,missing)


def test_reduction_sign_and_units():
    assert reduction(100,75)==25
    assert reduction(100,125)==-25
