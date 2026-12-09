"""Analytic tests of a coarse whole-message FIFO link-queue surrogate."""
import unittest

from resource_order.model import Link, Message, Network, Plan
from revision_20261124.link_queue_score import evaluate


class LinkQueueScoreTests(unittest.TestCase):
    def test_single_message_counts_each_link_and_credit_ack_propagation(self):
        net = Network(2, [Link(0,2,.008,1), Link(2,1,.008,1)], 1)
        plan = Plan.from_order([Message(0,0,1,10)], [0])
        result = evaluate(plan, net, slots=1)
        self.assertEqual(result['events'][0,'data_release'], 2.)
        self.assertEqual(result['events'][0,'data_ready'], 24.)
        self.assertEqual(result['events'][0,'ack_done'], 26.)
        self.assertEqual(result['delivery_us'], 24.)

    def test_disjoint_paths_do_not_share_serialization(self):
        net = Network(4, [Link(0,4,.008,0), Link(4,1,.008,0),
                          Link(2,5,.008,0), Link(5,3,.008,0), Link(4,5,1,0)], 1)
        plan = Plan.from_order([Message(0,0,1,100), Message(1,2,3,20)], [0,1])
        result = evaluate(plan, net, slots=1)
        self.assertEqual(result['events'][0,'data_ready'], 200.)
        self.assertEqual(result['events'][1,'data_ready'], 40.)

    def test_shared_link_has_fifo_service_and_no_capacity_multiplication(self):
        net = Network(4, [Link(0,4,.008,0), Link(2,4,.008,0), Link(4,5,.008,0),
                          Link(5,1,.008,0), Link(5,3,.008,0)], 1)
        plan = Plan.from_order([Message(0,0,1,100), Message(1,2,3,20)], [0,1])
        for slots in (1,4):
            result = evaluate(plan, net, slots=slots)
            # The short message reaches the shared link at 20us, finishes
            # that link at 40us, and reaches its receiver at 60us.
            self.assertEqual(result['events'][1,'data_ready'], 60.)
            self.assertEqual(result['delivery_us'], 300.)

    def test_pooled_slots_and_ack_release_preserve_fifo(self):
        net = Network(3, [Link(0,3,.008,1), Link(3,1,.008,1), Link(3,2,.008,1)], 1)
        plan = Plan.from_order([Message(0,0,1,10), Message(1,0,2,10)], [0,1])
        one = evaluate(plan, net, slots=1)
        two = evaluate(plan, net, slots=2)
        self.assertEqual(one['events'][1,'data_release'], one['events'][0,'ack_done'])
        self.assertEqual(two['events'][0,'data_release'], 2.)
        self.assertEqual(two['events'][1,'data_release'], 2.)
        self.assertLess(two['delivery_us'], one['delivery_us'])
        with self.assertRaises(ValueError):evaluate(plan, net, slots=0)


if __name__ == '__main__':unittest.main()
