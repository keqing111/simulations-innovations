"""Analytical witness: a single-slot dependency bound is not a C>1 bound."""
import unittest

from resource_order.cover import initial_cover, isolated_costs, dependency_bound
from resource_order.concurrent_predict import evaluate
from resource_order.model import Link, Message, Network, Plan


class MultislotDependencyScopeTests(unittest.TestCase):
    def test_ack_gated_single_slot_bound_does_not_apply_to_two_slots(self):
        # Each two-hop path has 100 us one-way propagation. The source link
        # is 8 Gbps = 1000 B/us; its capacity is unchanged between C=1 and C=2.
        net = Network(3,[Link(i,3,8.,50.) for i in range(3)],1)
        messages = [Message(0,0,1,1024),Message(1,0,2,1024)]
        plan = Plan.from_order(messages,[0,1])
        old = dependency_bound(initial_cover(range(3)),isolated_costs(messages,net))
        self.assertAlmostEqual(old,402.048,places=6)
        one = evaluate(plan,net,slots=1,shared=True)['predicted_ns']/1000
        two = evaluate(plan,net,slots=2,shared=True)['predicted_ns']/1000
        self.assertAlmostEqual(one,402.048,places=6)
        self.assertAlmostEqual(two,202.048,places=6)
        self.assertLess(two,old)
        # The payload capacity lower bound remains valid: 2048 B / 1000 B/us.
        self.assertGreaterEqual(two,2.048)


if __name__=='__main__':
    unittest.main()
