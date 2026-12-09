import pytest
from resource_order.model import Link,Message,Network,Plan
from resource_order.concurrent_predict import evaluate as fluid
from revision_20261124.recovery_score import evaluate,RecoveryRates


def test_recovery_does_not_instantly_reuse_freed_capacity():
    policy=RecoveryRates(10)
    assert policy.update(0,{0:50,1:50})[0]=={0:50,1:50}
    rates,wake=policy.update(2,{0:100})
    assert rates=={0:50} and wake==10
    assert policy.update(10,{0:100})[0]=={0:75}
    assert policy.update(20,{0:100})[0]=={0:87.5}


def test_decrease_resets_recovery_and_removed_flows_leave_no_state():
    policy=RecoveryRates(10)
    policy.update(0,{0:100,1:100})
    policy.update(4,{0:25})
    assert policy.update(8,{0:50})==({0:25},14)
    assert set(policy.state)=={0}
    assert policy.update(14,{0:50})[0]=={0:37.5}


def test_long_and_short_on_one_link_have_exact_lagged_completion():
    net=Network(3,[Link(i,3,.008,0) for i in range(3)],1)
    plan=Plan.from_order([Message(0,0,1,100),Message(1,0,2,10)],[0,1])
    immediate=evaluate(plan,net,slots=2,recovery_us=0,keep_events=True)
    lag=evaluate(plan,net,slots=2,recovery_us=100,keep_events=True)
    assert immediate['predicted_ns']==110000
    # Short flow completes at20; long has90 left and stays at0.5 until100.
    # It has50 left then, recovers to0.75, and completes at166 2/3.
    assert lag['events'][1,'data_ready']==20000
    assert lag['predicted_ns']==pytest.approx((100+50/.75)*1000)
    assert lag['predicted_ns']>immediate['predicted_ns']


def test_zero_lag_preserves_old_model_and_no_sharing_has_no_penalty():
    net=Network(3,[Link(i,3,.008,1) for i in range(3)],1)
    plan=Plan.from_order([Message(0,0,1,100),Message(1,0,2,10)],[0,1])
    for slots in (1,2,4):
        old=fluid(plan,net,slots=slots)
        new=evaluate(plan,net,slots=slots,recovery_us=0,keep_events=True)
        assert old['events']==new['events']
    assert evaluate(plan,net,slots=1,recovery_us=100)['predicted_ns']==fluid(plan,net)['predicted_ns']


def test_topology_check_rejects_wrong_capacities(tmp_path):
    from revision_20261124.check_recovery_score import check_topology
    net=Network(2,[Link(0,2,8,1),Link(1,2,8,1)],1)
    path=tmp_path/'topology.txt'
    path.write_text('header\nswitches\n0 2 8Gbps 1us 0\n1 2 8Gbps 1us 0\n')
    check_topology(path,net)
    path.write_text('header\nswitches\n0 2 16Gbps 1us 0\n1 2 8Gbps 1us 0\n')
    with pytest.raises(ValueError,match='parameters'):check_topology(path,net)
