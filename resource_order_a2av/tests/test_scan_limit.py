import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from resource_order import benchmark
from resource_order.cover import initial_cover, minimize_joint, exchange, cover_plan, remaining_scans
from resource_order.refinement import minimize_leximax, minimize_two_phase
from resource_order.model import Message
from resource_order.topology import build_topology


class ScanLimitTests(unittest.TestCase):
    def setUp(self):
        self.net = build_topology('tree', racks=2, servers_per_rack=1, gpus_per_server=4)
        rng = random.Random(7)
        self.flows = [Message(s*8+d, s, d, rng.randrange(1000, 100000))
                      for s in range(8) for d in range(8) if s != d]
        self.initial = initial_cover(range(8))

    def test_zero_and_invalid_limits(self):
        for fn in (minimize_joint, minimize_leximax):
            with patch('resource_order.cover.proposals', side_effect=AssertionError('unexpected scan')):
                self.assertEqual(fn(self.flows, self.initial, self.net, max_scans=0), (self.initial, []))
            for value in (-1, True, 1.5):
                with self.assertRaises(ValueError):
                    fn(self.flows, self.initial, self.net, max_scans=value)
        with self.assertRaises(ValueError):
            remaining_scans(2, 3)

    def test_last_improving_move_is_committed_and_not_stationary(self):
        for fn in (minimize_joint, minimize_leximax):
            final, hist = fn(self.flows, self.initial, self.net, max_scans=1)
            self.assertEqual(len(hist), 1)
            m = hist[0]['move']
            self.assertIsNotNone(m)
            self.assertEqual(hist[0]['stop_reason'], 'scan_limit')
            self.assertEqual(final, exchange(self.initial, m['a'], m['b'], m['cycle']))
            self.assertEqual(cover_plan(self.flows, final, range(8)).messages, tuple(self.flows))

    def test_no_improvement_still_stops_early(self):
        for fn in (minimize_joint, minimize_leximax):
            final, hist = fn([], self.initial, self.net, max_scans=20)
            self.assertEqual(final, self.initial)
            self.assertEqual(len(hist), 1)
            self.assertIsNone(hist[0]['move'])
            self.assertNotIn('stop_reason', hist[0])

    def test_shared_limit_and_unchanged_uncapped_trajectory(self):
        first, h1 = minimize_joint(self.flows, self.initial, self.net, cache_pairs=True)
        expected, h2 = minimize_leximax(self.flows, first, self.net)
        final, histories = minimize_two_phase(self.flows, self.initial, self.net)
        self.assertEqual((final, histories), (expected, (h1, h2)))
        limited, (one, two) = minimize_two_phase(self.flows, self.initial, self.net, max_scans=1)
        self.assertEqual((len(one), len(two)), (1, 0))
        self.assertEqual(limited, minimize_joint(self.flows, self.initial, self.net, max_scans=1)[0])
        _, (one, two) = minimize_two_phase(self.flows, self.initial, self.net, max_scans=len(h1)+1)
        self.assertEqual((len(one), len(two)), (len(h1), 1))

    def test_benchmark_saves_post_move_cover_at_limit(self):
        def fake_run(plan, net, dest, binary):
            dest.mkdir()
            return dict(status='success', delivery_ns=123)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)/'runs'
            argv = ['benchmark', '--output', str(out), '--methods', 'cover-joint',
                    '--loads', 'balanced', '--topologies', 'tree', '--seeds', '7', '--max-total-scans', '1']
            with patch('sys.argv', argv), patch.object(benchmark, 'demand', return_value=self.flows), \
                 patch.object(benchmark, 'network_for', return_value=self.net), \
                 patch.object(benchmark, 'run', side_effect=fake_run):
                self.assertEqual(benchmark.main(), 0)
            saved = json.loads(next(out.glob('*.planning.json')).read_text())
            self.assertEqual(saved['status'], 'scan_limit')
            self.assertEqual(saved['checkpoint_position'], 'after_move')
            ranks = saved['rank_order']
            expected, _ = minimize_joint(self.flows, initial_cover(ranks), self.net, max_scans=1)
            self.assertEqual(saved['cover'], [list(r) for r in expected])

    def test_resume_completed_planning_does_not_spend_more_scans(self):
        for budget in (1, 4000):
            with tempfile.TemporaryDirectory() as folder:
                out = Path(folder)/'runs'
                argv = ['benchmark', '--output', str(out), '--methods', 'cover-joint',
                        '--loads', 'balanced', '--topologies', 'tree', '--seeds', '7',
                        '--max-total-scans', str(budget)]
                with patch.object(benchmark, 'demand', return_value=self.flows), \
                     patch.object(benchmark, 'network_for', return_value=self.net):
                    with patch('sys.argv', argv), patch.object(benchmark, 'run', side_effect=RuntimeError('before replay')):
                        with self.assertRaisesRegex(RuntimeError, 'before replay'):
                            benchmark.main()
                    state_path = next(out.glob('*.planning.json'))
                    before = state_path.read_bytes()
                    def fake_run(plan, net, dest, binary):
                        dest.mkdir()
                        return dict(status='success', delivery_ns=123)
                    with patch('sys.argv', argv+['--resume']), \
                         patch('resource_order.cover.minimize_joint', side_effect=AssertionError('unexpected scan')), \
                         patch.object(benchmark, 'run', side_effect=fake_run):
                        self.assertEqual(benchmark.main(), 0)
                    self.assertEqual(state_path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
