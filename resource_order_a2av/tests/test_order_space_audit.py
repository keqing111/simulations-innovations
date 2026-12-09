import itertools
import unittest

from resource_order.cover import initial_cover, cover_plan, queue_cover
from resource_order.model import Message, Plan
from revision_20261123.order_space_audit import certificate


class OrderSpaceTests(unittest.TestCase):
    def flows(self, n):
        return tuple(Message(s*n+d,s,d,1) for s in range(n) for d in range(n) if s != d)

    def test_complete_cover_is_representable(self):
        for n in (2,3,8):
            plan = cover_plan(self.flows(n), initial_cover(range(n)), range(n))
            c = certificate(plan,n)
            self.assertTrue(c['compatible_with_nminus1'])
            self.assertEqual(c['minimum_order_layers'],n-1)
            self.assertEqual(c['equal_rank_mismatches'],0)

    def test_dense_three_endpoint_counterexample(self):
        plan = Plan.from_order(self.flows(3),(1,2,3,5,6,7))
        c = certificate(plan,3)
        self.assertFalse(c['compatible_with_nminus1'])
        self.assertEqual(c['first_mismatch'],dict(src=0,dst=2,send_position=2,receive_position=1))
        self.assertGreater(c['minimum_order_layers'],2)

    def test_all_small_orders_against_independent_layering(self):
        flows = self.flows(3)
        # Exhaustive six-message UNIT TEST, not a scheduling algorithm.
        for order in itertools.permutations(f.id for f in flows):
            plan = Plan.from_order(flows,order)
            c = certificate(plan,3)
            layered = queue_cover(plan,3)
            self.assertEqual(c['minimum_order_layers'],len(layered))
            self.assertEqual(c['compatible_with_nminus1'],len(layered)==2)
            self.assertEqual(cover_plan(flows,layered,range(3)).dependency_key(),plan.dependency_key())
            chain = c['longest_endpoint_chain']
            self.assertEqual(len(chain),len(layered))
            ids = {(f.src,f.dst):f.id for f in flows}
            for a,b in zip(chain,chain[1:]):
                self.assertIn(ids[tuple(a)],(plan.send_after[ids[tuple(b)]],plan.receive_after[ids[tuple(b)]]))

    def test_rejects_sparse_and_invalid_dimensions(self):
        with self.assertRaises(ValueError):
            certificate(Plan.from_order(self.flows(3)[:-1],(1,2,3,5,6)),3)
        with self.assertRaises(ValueError):
            certificate(Plan.from_order([],[]),1)


if __name__ == '__main__':
    unittest.main()
