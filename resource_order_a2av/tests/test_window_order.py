import pytest
from resource_order.model import Link,Message,Network
from revision_20261125.window_order import construct
from revision_20261123.fast_reference.ordering_graph import build
from revision_20261123.fast_reference.dependencies import topological_order


def fabric():
    # Sources0,1 share one uplink; source2 uses the other. All reach receiver3.
    return Network(4,[Link(0,4,80,0),Link(1,4,80,0),Link(4,6,8,0),
                      Link(2,5,80,0),Link(5,6,8,0),Link(6,3,80,0)],1)


def test_resource_interleaving_changes_actual_receive_order():
    fs=[Message(i,i,3,10000) for i in range(3)]
    aware,_=construct(fs,fabric(),remote_slots=2)
    blind,_=construct(fs,fabric(),remote_slots=2,shared=False)
    assert aware.order==(0,2,1) and blind.order==(0,1,2)
    assert aware.receive_after[1]==2 and blind.receive_after[1]==0
    assert aware.dependency_key()!=blind.dependency_key()


def test_multislot_window_is_not_a_perfect_matching_or_runtime_barrier():
    fs=[Message(i,i,3,10000) for i in range(3)]
    plan,info=construct(fs,fabric(),remote_slots=2)
    assert info['windows'][0]['peak_receive']==2
    assert info['windows'][0]['messages']==[0,2]
    graph=build(plan,ranks=4,gpus=1)
    assert graph['global_barrier'] is False
    assert len(topological_order(graph))==len(graph['nodes'])
    assert len(graph['flows'])==len(fs)
    assert sum(f['bytes'] for f in graph['flows'])==sum(f.bytes for f in fs)


def test_long_service_class_precedes_short_and_all_pairs_remain_whole():
    fs=[Message(0,0,3,10000),Message(1,1,3,100),Message(2,2,3,1000)]
    plan,info=construct(fs,fabric(),remote_slots=2)
    assert plan.order==(0,2,1)
    assert plan.messages==tuple(fs)
    assert [w['service_class'] for w in info['windows']]==sorted(w['service_class'] for w in info['windows'])
    assert info['classes']==3


def test_deterministic_input_order_and_positive_slot_validation():
    fs=[Message(i,i,3,10000) for i in range(3)]
    a,_=construct(fs,fabric());b,_=construct(fs[::-1],fabric())
    assert a.order==b.order
    for slots in (0,-1,True,1.5):
        with pytest.raises(ValueError):construct(fs,fabric(),remote_slots=slots)
