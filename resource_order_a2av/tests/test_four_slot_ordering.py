import unittest

from resource_order.benchmark import network_for
from resource_order.experiments import demand
from resource_order.model import Message, Network, Link
from four_slot_20261130.ordering import construct


class FourSlotOrderingTests(unittest.TestCase):
    def setUp(self):
        self.net = Network(4, [Link(i,4,100,1) for i in range(4)], 1)
        self.messages = tuple(Message(i*4+j,i,j,10+(i+j)%3)
                              for i in range(4) for j in range(4) if i != j)

    def test_cover_and_length_priority(self):
        for resource in (False, True):
            plan, _ = construct(self.messages,self.net,slots=4,resource_aware=resource)
            self.assertEqual(plan.messages,self.messages)
            self.assertEqual(set(plan.order),{f.id for f in self.messages})
            by_id = {f.id:f.bytes for f in self.messages}
            sizes = [by_id[i] for i in plan.order]
            self.assertEqual(sizes,sorted(sizes,reverse=True))

    def test_deterministic_input_permutation(self):
        for resource in (False, True):
            p,_ = construct(self.messages,self.net,resource_aware=resource)
            q,_ = construct(self.messages[::-1],self.net,resource_aware=resource)
            self.assertEqual(p.order,q.order)

    def test_invalid_and_empty(self):
        for slots in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                construct(self.messages,self.net,slots=slots)
        p,meta = construct([],self.net)
        self.assertEqual(p.order,())
        self.assertEqual(meta['bands'],{})

    def test_no_added_runtime_dependencies(self):
        from revision_20261123.fast_reference.ordering_graph import build
        from resource_order.model import Plan
        plan,_ = construct(self.messages,self.net)
        self.assertEqual(plan,Plan.from_order(self.messages,plan.order))
        graph=build(plan,ranks=4,gpus=1)
        self.assertFalse(graph['global_barrier'])
        self.assertEqual(len(graph['flows']),len(self.messages))

    def test_resource_ties_can_change_queues(self):
        # Same endpoint topology, heterogeneous demand; topology-aware tie
        # breaking must not silently reduce to source-ID order.
        flows = tuple(Message(i*4+j,i,j,100) for i in range(4) for j in range(4) if i!=j)
        p,_=construct(flows,self.net,resource_aware=False)
        q,_=construct(flows,self.net,resource_aware=True)
        self.assertNotEqual(p.dependency_key(),q.dependency_key())

    def test_unique_sizes_reduce_to_large_first(self):
        from resource_order.scheduler import baseline
        flows=tuple(Message(f.id,f.src,f.dst,100+index) for index,f in enumerate(self.messages))
        plan,_=construct(flows,self.net)
        expected=baseline(flows,'large-first',4)
        self.assertEqual(plan.order,expected.order)


if __name__ == '__main__':
    unittest.main()
