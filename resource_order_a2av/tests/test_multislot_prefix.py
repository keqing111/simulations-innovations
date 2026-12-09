"""Exact model tests only: no packet replay or performance claim."""
import ctypes
import heapq
import random
import subprocess
import tempfile
import unittest
from pathlib import Path

from resource_order.cover import (initial_cover, isolated_costs, dependency_bound,
                                 alternating_cycles, exchange, cover_plan, proposals, minimize_joint)
from resource_order.concurrent_predict import evaluate
from resource_order.model import Message
from resource_order.refinement import minimize_leximax, resource_proxy, score_key
from resource_order.topology import build_topology
from revision_20261123.multislot_prefix import prefix_evaluator
from revision_20261123.concurrent_refinement import minimize


def heap_time(cover, costs, slots, cutoff=float('inf')):
    """Independent full replay; no prefix reuse or native code."""
    n = len(cover[0])
    tx, rx = [[0.] * slots for _ in range(n)], [[0.] * slots for _ in range(n)]
    issued, started = [0.] * n, [0.] * n
    maximum = 0.
    for row in cover:
        for src, dst in enumerate(row):
            if (src, dst) not in costs:
                continue
            forward, reverse, serial = costs[src, dst]
            grant = max(issued[dst], heapq.heappop(rx[dst]))
            start = max(started[src], heapq.heappop(tx[src]), grant + reverse)
            done = start + forward + serial
            heapq.heappush(tx[src], done + reverse)
            heapq.heappush(rx[dst], done)
            issued[dst], started[src] = grant, start
            maximum = max(maximum, done)
            if maximum >= cutoff:
                return maximum
    return maximum


class MultislotPrefixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='resource-order-multislot-test-')
        cls.library = Path(cls.tmp.name) / 'prefix.so'
        source = Path(__file__).resolve().parents[1] / 'revision_20261123/multislot_prefix.cpp'
        subprocess.run(['g++', '-std=c++17', '-O3', '-ffp-contract=off', '-fPIC', '-shared',
                        str(source), '-o', str(cls.library)], check=True, capture_output=True)
        cls.lib = ctypes.CDLL(str(cls.library))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def problem(self, n=8, seed=4, sparse=False):
        net = build_topology('tree', racks=2, servers_per_rack=1, gpus_per_server=n//2)
        rng = random.Random(seed)
        flows = tuple(Message(s*n+d, s, d, rng.randrange(1000, 100000))
                      for s in range(n) for d in range(n)
                      if s != d and (not sparse or rng.random() < .6))
        return net, flows, initial_cover(range(n))

    def test_all_cycles_match_full_heap_with_early_cutoff(self):
        for n in (4, 8):
            for sparse in (False, True):
                net, flows, cover = self.problem(n, 19, sparse)
                costs = isolated_costs(flows, net)
                for slots in (1, 2, 4, 8):
                    fast = prefix_evaluator(cover, costs, self.lib, slots=slots)
                    self.assertEqual(fast.original_us, heap_time(cover, costs, slots))
                    for a in range(len(cover)):
                        for b in range(a+1, len(cover)):
                            for cycle in alternating_cycles(cover[a], cover[b]):
                                changed = exchange(cover, a, b, cycle)
                                expected = heap_time(changed, costs, slots)
                                for cutoff in (0., expected*.2, expected/2, expected,
                                               expected+1e-9, float('inf')):
                                    self.assertEqual(fast(a, b, cycle, cutoff),
                                                     heap_time(changed, costs, slots, cutoff))
                                if slots == 1:
                                    self.assertEqual(expected, dependency_bound(changed, costs))
                    fast.close()

    def test_partial_empty_and_reversed_exchange(self):
        cover = ((None, 2, None), (2, None, 0), (1, 0, 2))
        for costs in ({}, {(s, d): (.7, .4, float(1+s+d))
                          for s in range(3) for d in range(3)}):
            for slots in (1, 2, 8):
                fast = prefix_evaluator(cover, costs, self.lib, slots=slots)
                for a, b in ((0, 2), (2, 0), (1, 1)):
                    for cycle in ((), (0,), (1,), (0, 1, 2)):
                        changed = [list(row) for row in cover]
                        for s in cycle:
                            changed[a][s], changed[b][s] = changed[b][s], changed[a][s]
                        for cutoff in (0., 1., 4., float('inf')):
                            self.assertEqual(fast(a, b, cycle, cutoff),
                                             heap_time(changed, costs, slots, cutoff))
                fast.close()

    def test_ack_duration_is_independent_of_credit_duration(self):
        # Source 0 sends twice; its first ACK releases the one send slot.
        # f01: grant 0, start 2, data 5, ACK 15; f02: start 15, data 19.
        cover = ((1, None, None), (2, None, None))
        costs = {(0,1):(3.,2.,0.,10.), (0,2):(4.,1.,0.,7.)}
        fast = prefix_evaluator(cover, costs, self.lib, slots=1)
        self.assertEqual(fast.original_us, 19.)
        fast.close()
        fast = prefix_evaluator(cover, costs, self.lib, slots=2)
        self.assertEqual(fast.original_us, 6.)
        fast.close()

    def test_calibrated_search_uses_explicit_costs_and_rejects_missing_pairs(self):
        net, flows, cover = self.problem(4, 7)
        costs = {(f.src,f.dst):(10000.,0.,0.,0.) for f in flows}
        final, history = minimize(flows, cover, net, slots=1, native_library=self.library,
                                  costs_override=costs)
        self.assertEqual(history[0]['endpoint_estimate_us'], 30000.)
        self.assertEqual(history[0]['timing_model'], 'trace-calibrated')
        with self.assertRaises(ValueError):
            minimize(flows, cover, net, slots=1, native_library=self.library,costs_override={})

    def test_matches_independent_event_engine(self):
        for seed in range(3):
            net, flows, cover = self.problem(8, seed, True)
            costs = isolated_costs(flows, net)
            for slots in (1, 2, 4, 8):
                fast = prefix_evaluator(cover, costs, self.lib, slots=slots)
                plan = cover_plan(flows, cover, range(8))
                result = evaluate(plan, net, slots=slots, shared=False)
                self.assertAlmostEqual(fast.original_us * 1000, result['predicted_ns'], places=6)
                fast.close()

    def test_one_slot_preserves_original_search(self):
        for seed in (3, 4, 7):
            net, flows, cover = self.problem(8, seed)
            expected, history = minimize_leximax(flows, cover, net)
            actual, multi = minimize(flows, cover, net, slots=1, native_library=self.library)
            self.assertEqual(actual, expected)
            self.assertEqual(len(history), len(multi))
            for a, b in zip(history, multi):
                for key in ('proxy_us', 'joint_us', 'score_key', 'dependency_evaluations', 'move'):
                    self.assertEqual(a[key], b[key])
                self.assertEqual(a['dependency_bound_us'], b['isolated_multislot_us'])

    def test_scalar_phase_one_slot_preserves_original_search(self):
        for seed in (3, 4, 7):
            net, flows, cover = self.problem(8, seed)
            expected, history = minimize_joint(flows, cover, net, cache_pairs=True)
            actual, multi = minimize(flows, cover, net, slots=1, native_library=self.library, phase='scalar')
            self.assertEqual(actual, expected)
            self.assertEqual(len(history), len(multi))
            for a, b in zip(history, multi):
                self.assertEqual(a['move'], b['move'])
                self.assertEqual(a['dependency_bound_us'], b['isolated_multislot_us'])
                self.assertAlmostEqual(a['joint_us'], b['joint_us'], places=9)

    def test_scalar_multislot_phase_reaches_stationarity(self):
        net, flows, cover = self.problem(8, 7)
        costs = isolated_costs(flows, net)
        for slots in (2, 4, 8):
            final, history = minimize(flows, cover, net, slots=slots, native_library=self.library, phase='scalar')
            for before, after in zip(history, history[1:]):
                self.assertLess(after['objective_us'], before['objective_us']-1e-9)
            moves, _ = proposals(flows, final, net, positive_only=False)
            for move in moves:
                changed = exchange(final, move['a'], move['b'], move['cycle'])
                value = max(resource_proxy(flows, changed, net), heap_time(changed, costs, slots))
                self.assertGreaterEqual(value, history[-1]['objective_us']-1e-9)

    def test_multislot_search_preserves_bytes_and_is_locally_stationary(self):
        net, flows, cover = self.problem(8, 12)
        costs = isolated_costs(flows, net)
        for slots in (2, 4, 8):
            final, history = minimize(flows, cover, net, slots=slots, native_library=self.library)
            self.assertEqual(cover_plan(flows, final, range(8)).messages, flows)
            for src in range(8):
                self.assertEqual(sorted(row[src] for row in final), [d for d in range(8) if d != src])
            for row in final:
                self.assertEqual(sorted(row), list(range(8)))
            for before, after in zip(history, history[1:]):
                self.assertLess(after['score_key'], before['score_key'])
            moves, _ = proposals(flows, final, net, positive_only=False)
            for move in moves:
                changed = exchange(final, move['a'], move['b'], move['cycle'])
                key = score_key(resource_proxy(flows, changed, net), heap_time(changed, costs, slots))
                self.assertGreaterEqual(key, history[-1]['score_key'])

    def test_invalid_inputs_and_lifetime(self):
        cover = initial_cover(range(4))
        for slots in (0, -1, True, 1.5, 1025):
            with self.assertRaises(ValueError):
                prefix_evaluator(cover, {}, self.lib, slots=slots)
        for bad in ((), ((0,), (0, 1)), ((4, 1, 2, 3),)):
            with self.assertRaises(ValueError):
                prefix_evaluator(bad, {}, self.lib, slots=2)
        for costs in ({(0, 1): (0., 0., -1.)}, {(0, 1): (float('nan'), 0., 1.)}):
            with self.assertRaises(ValueError):
                prefix_evaluator(cover, costs, self.lib, slots=2)
        fast = prefix_evaluator(cover, {}, self.lib, slots=2)
        for args in ((-1, 1, (0,)), (0, 1, (4,)), (0, 1, (0, 0)), (0, 1, (), float('nan'))):
            with self.assertRaises(ValueError):
                fast(*args)
        self.assertEqual(fast.original_us, 0.)
        fast.close()
        with self.assertRaises(ValueError):
            fast(0, 1, ())


if __name__ == '__main__':
    unittest.main()
