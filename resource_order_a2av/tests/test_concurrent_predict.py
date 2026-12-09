import random
import unittest
import tempfile
import subprocess
from pathlib import Path

from resource_order.concurrent_predict import evaluate, isolated_profile, prepare_isolated_profile
from resource_order.model import Link, Message, Network, Plan
from resource_order.predict import evaluate as one_slot


def star(n):
    return Network(n, [Link(i, n, 8., 1.) for i in range(n)], 1)


class ConcurrentPredictTests(unittest.TestCase):
    def test_native_scalar_profile_matches_python(self):
        source = Path(__file__).resolve().parents[1] / 'resource_order/concurrent_profile.cpp'
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp) / 'profile.so'
            subprocess.run(['g++', '-std=c++17', '-O3', '-ffp-contract=off', '-fPIC', '-shared',
                            str(source), '-o', str(library)], check=True, capture_output=True)
            net = star(7)
            rng = random.Random(37)
            flows = [Message(100+i, s, d, rng.randrange(1, 10000))
                     for i, (s, d) in enumerate((s, d) for s in range(7)
                                                for d in range(7) if s != d)]
            for slots in (1, 2, 4, 8):
                py = prepare_isolated_profile(flows, net, slots=slots, keep_events=False)
                native = prepare_isolated_profile(flows, net, slots=slots, keep_events=False, native_library=library)
                for k in range(6):
                    order = [f.id for f in flows]; rng.shuffle(order)
                    a, b = py(order), native(order)
                    self.assertAlmostEqual(a['predicted_ns'], b['predicted_ns'], places=6)
                    self.assertAlmostEqual(a['exposure_us2'], b['exposure_us2'], places=6)
            with self.assertRaises(ValueError):
                native([flows[0].id] * len(flows))
            empty = prepare_isolated_profile([], net, slots=2, keep_events=False, native_library=library)
            self.assertEqual(empty([])['predicted_ns'], 0.)

    def test_heap_recurrence_matches_event_model_all_slots(self):
        for seed in range(6):
            rng = random.Random(seed)
            net = Network(7, [Link(i, 7, rng.choice((4., 8., 16.)), rng.choice((0., 1., 3.)))
                              for i in range(7)], 1)
            flows = [Message(i, s, d, rng.randrange(1, 10000))
                     for i, (s, d) in enumerate((s, d) for s in range(7)
                                                for d in range(7) if s != d)]
            order = list(range(len(flows)))
            rng.shuffle(order)
            plan = Plan.from_order(flows, order)
            for slots in (1, 2, 4, 8):
                exact = evaluate(plan, net, slots=slots, shared=False)['events']
                prof = isolated_profile(plan, net, slots=slots)
                for key in exact:
                    self.assertAlmostEqual(exact[key], prof['events'][key], places=6)
                expected = {}
                for f in flows:
                    start = exact[f.id, 'data_release'] / 1000
                    for e in net.path(f.src, f.dst):
                        expected[e] = expected.get(e, 0.) + start * f.bytes * .008 / net.links[e].gbps
                self.assertAlmostEqual(prof['exposure_us2'], max(expected.values()), places=6)

    def test_exposure_can_tie_for_different_orders(self):
        # Two whole messages from one sender, zero propagation. Both orders
        # finish at 11 us. The common sender has invariant waiting-work area;
        # the receiver resources have different areas under the two orders.
        net = Network(3, [Link(i, 3, 8., 0.) for i in range(3)], 1)
        flows = [Message(0, 0, 1, 10000), Message(1, 0, 2, 1000)]
        a = isolated_profile(Plan.from_order(flows, [0, 1]), net)
        b = isolated_profile(Plan.from_order(flows, [1, 0]), net)
        self.assertEqual(a['predicted_ns'], b['predicted_ns'])
        # On this equal-capacity example, the common sender makes the maximum
        # exposure invariant: do not claim this metric always favors big-first.
        self.assertEqual(a['exposure_us2'], b['exposure_us2'])
        self.assertNotEqual(a['resource_exposure_us2'], b['resource_exposure_us2'])

    def test_single_slot_preserves_frozen_model(self):
        net = star(6)
        for seed in range(5):
            rng = random.Random(seed)
            flows = [Message(i, s, d, rng.randrange(1, 10000))
                     for i, (s, d) in enumerate((s, d) for s in range(6)
                                                for d in range(6) if s != d)]
            order = list(range(len(flows)))
            rng.shuffle(order)
            plan = Plan.from_order(flows, order)
            for shared in (False, True):
                old = one_slot(plan, net, shared=shared)
                new = evaluate(plan, net, shared=shared)
                self.assertEqual(set(old['events']), set(new['events']))
                for key in old['events']:
                    self.assertAlmostEqual(old['events'][key], new['events'][key], places=6)

    def test_sender_pool_reuses_early_completed_slot(self):
        plan = Plan.from_order([Message(0, 0, 1, 100000), Message(1, 0, 2, 1000),
                                Message(2, 0, 3, 1000)], [0, 1, 2])
        result = evaluate(plan, star(4), slots=2)
        e = result['events']
        self.assertEqual(e[2, 'data_release'], e[1, 'ack_done'])
        self.assertLess(e[2, 'data_release'], e[0, 'ack_done'])
        self.assertEqual(result['peak_send_slots'], 2)

    def test_receiver_pool_reuses_early_completed_slot(self):
        plan = Plan.from_order([Message(0, 0, 3, 100000), Message(1, 1, 3, 1000),
                                Message(2, 2, 3, 1000)], [0, 1, 2])
        e = evaluate(plan, star(4), slots=2)['events']
        self.assertEqual(e[2, 'credit_send'], e[1, 'data_ready'])
        self.assertLess(e[2, 'credit_send'], e[0, 'data_ready'])

    def test_fifo_blocks_ready_later_message(self):
        flows = [Message(0, 1, 3, 100000), Message(1, 2, 3, 100000),
                 Message(2, 0, 3, 1000), Message(3, 0, 4, 1000)]
        e = evaluate(Plan.from_order(flows, range(4)), star(5), slots=2)['events']
        self.assertLess(e[3, 'credit_arrive'], e[2, 'credit_arrive'])
        self.assertEqual(e[3, 'data_release'], e[2, 'data_release'])

    def test_capacity_does_not_grow_with_slots(self):
        flows = [Message(0, 0, 1, 100000), Message(1, 0, 2, 100000)]
        plan = Plan.from_order(flows, [0, 1])
        result = evaluate(plan, star(3), slots=2)
        self.assertAlmostEqual(result['predicted_ns'], 204000.)
        self.assertGreaterEqual(result['predicted_ns'], 200000.)

    def test_ack_holds_send_slot_after_data(self):
        plan = Plan.from_order([Message(0, 0, 1, 1000), Message(1, 0, 2, 1000)], [0, 1])
        e = evaluate(plan, star(3), slots=1)['events']
        self.assertEqual(e[1, 'data_release'] - e[0, 'data_ready'], 2000.)

    def test_empty_and_invalid_slots(self):
        plan = Plan.from_order([], [])
        self.assertEqual(evaluate(plan, star(2), slots=4)['predicted_ns'], 0.)
        for slots in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                evaluate(plan, star(2), slots=slots)


if __name__ == '__main__':
    unittest.main()
