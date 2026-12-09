import unittest
import subprocess
import tempfile
from pathlib import Path

from resource_order.concurrent_predict import isolated_profile
from resource_order.cover import cover_plan, initial_cover
from resource_order.exposure_refinement import minimize_exposure
from resource_order.model import Link, Message, Network
from resource_order.refinement import resource_proxy


class ExposureRefinementTests(unittest.TestCase):
    def test_native_and_python_choose_identical_swaps(self):
        net, flows, cover = self.case()
        source = Path(__file__).resolve().parents[1] / 'resource_order/concurrent_profile.cpp'
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp) / 'profile.so'
            subprocess.run(['g++', '-std=c++17', '-O3', '-ffp-contract=off', '-fPIC', '-shared',
                            str(source), '-o', str(library)], check=True, capture_output=True)
            for slots in (1, 2, 4):
                python = minimize_exposure(flows, cover, net, slots=slots)
                native = minimize_exposure(flows, cover, net, slots=slots, native_library=library)
                self.assertEqual(python, native)

    def case(self):
        net = Network(4, [Link(i, 4, 8., .1) for i in range(4)], 1)
        flows = [Message(i, s, d, 1000000 if (s, d) == (0, 3) else 1000)
                 for i, (s, d) in enumerate((s, d) for s in range(4) for d in range(4) if s != d)]
        return net, flows, initial_cover(range(4))

    def test_improves_metric_without_changing_groups_or_bytes(self):
        net, flows, original = self.case()
        updated, history = minimize_exposure(flows, original, net, slots=2)
        self.assertCountEqual(updated, original)
        self.assertAlmostEqual(resource_proxy(flows, original, net), resource_proxy(flows, updated, net))
        self.assertLess(history[-1]['exposure_us2'], history[0]['exposure_us2'])
        self.assertIsNone(history[-1]['adjacent_swap'])
        self.assertEqual(set(cover_plan(flows, updated, range(4)).order), {f.id for f in flows})
        for r in history:
            self.assertLessEqual(r['dependency_us'], r['dependency_guard_us'])

    def test_stops_at_admissible_adjacent_stationarity(self):
        net, flows, cover = self.case()
        updated, history = minimize_exposure(flows, cover, net, slots=2)
        last = history[-1]
        optimum = last['exposure_us2'], last['dependency_us']
        for i in range(len(updated)-1):
            candidate = list(updated)
            candidate[i], candidate[i+1] = candidate[i+1], candidate[i]
            p = isolated_profile(cover_plan(flows, candidate, range(4)), net, slots=2)
            key = round(p['exposure_us2'], 6), round(p['predicted_ns']/1000, 6)
            if key[1] <= last['dependency_guard_us']:
                self.assertGreaterEqual(key, optimum)
        again, rerun = minimize_exposure(flows, cover, net, slots=2)
        self.assertEqual((updated, history), (again, rerun))

    def test_checkpoint_describes_current_cover(self):
        net, flows, cover = self.case()
        def checkpoint(current, record):
            profile = isolated_profile(cover_plan(flows, current, range(4)), net, slots=2)
            self.assertAlmostEqual(profile['exposure_us2'], record['exposure_us2'], places=5)
        minimize_exposure(flows, cover, net, slots=2, on_step=checkpoint)


if __name__ == '__main__':
    unittest.main()
