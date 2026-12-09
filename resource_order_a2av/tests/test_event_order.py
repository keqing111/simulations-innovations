import pytest
from resource_order.model import Message, Link, Network
from revision_20261125.event_order import construct
from revision_20261123.fast_reference.ordering_graph import build
from revision_20261123.fast_reference.dependencies import topological_order


def fabric():
    return Network(4, [Link(0,4,80,0), Link(1,4,80,0), Link(4,6,8,0),
                       Link(2,5,80,0), Link(5,6,8,0), Link(6,3,80,0)], 1)


def test_equal_long_flows_separate_resources_with_multislot_receiver():
    messages = [Message(i,i,3,10000) for i in range(3)]
    p,d = construct(messages, fabric(), remote_slots=2)
    q,e = construct(messages, fabric(), remote_slots=2, shared=False)
    assert p.order == (0,2,1) and q.order == (0,1,2)
    assert d['peak_receive'] == 2
    assert d['predicted_delivery_us'] < e['predicted_delivery_us']
    graph = build(p, ranks=4, gpus=1)
    assert graph['global_barrier'] is False
    assert len(topological_order(graph)) == len(graph['nodes'])


def test_short_flow_switches_partner_before_unrelated_long_flow_finishes():
    net = Network(4, [Link(i,4,8,0) for i in range(4)], 1)
    fs = [Message(0,0,1,100000), Message(1,2,3,1000), Message(2,2,1,1000),
          Message(3,3,0,1000)]
    p,d = construct(fs, net, remote_slots=2)
    assert p.order[0] == 0
    assert d['events'][3]['data_us'] < d['events'][0]['data_us']
    assert p.messages == tuple(fs)
    assert len(p.order) == len(set(p.order)) == len(fs)


def test_order_is_deterministic_and_pools_remain_bounded():
    net = Network(4, [Link(i,4,8,.1) for i in range(4)], 2)
    fs = [Message(i*4+j,i,j,1000) for i in range(4) for j in range(4) if i!=j]
    a,d = construct(fs, net, remote_slots=2, local_slots=1)
    b,_ = construct(fs[::-1], net, remote_slots=2, local_slots=1)
    assert a.order == b.order
    for sending in (True, False):
        changes = {}
        for f in fs:
            pool = 'local' if f.src//2 == f.dst//2 else 'remote'
            end = d['events'][f.id]['ack_us' if sending else 'data_us']
            key = (f.src if sending else f.dst, pool)
            changes.setdefault(key, []).extend([(d['events'][f.id]['reserve_us'],1),(end,-1)])
        for (_,pool), events in changes.items():
            count=0
            for _,delta in sorted(events):
                count+=delta
                assert 0<=count<=(1 if pool=='local' else 2)
            assert count==0
    for slots in (0,True,-1,1.5):
        with pytest.raises(ValueError):construct(fs, net, remote_slots=slots)
