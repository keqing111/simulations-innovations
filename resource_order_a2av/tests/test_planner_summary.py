import importlib.util
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location('planner_summary',
    Path(__file__).resolve().parents[1]/'revision_20261123/planner_summary.py')
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class PlannerSummaryTests(unittest.TestCase):
    def checkpoint(self):
        return dict(status='stationary', planning_s=3.5, history=[
            dict(iteration=0, move={'a':0}, dependency_evaluations=4),
            dict(iteration=1, move=None, dependency_evaluations=2)])

    def test_scan_and_exchange_are_distinct_and_missing_usage_stays_missing(self):
        row = MODULE.extract(self.checkpoint())
        self.assertEqual((row['scans_recorded'], row['accepted_exchanges']), (2, 1))
        self.assertEqual(row['dependency_evaluations'], 6)
        self.assertIsNone(row['process_peak_rss_mib'])

    def test_wall_and_process_scope_are_not_conflated(self):
        usage = dict(status='completed', elapsed_s=20, user_cpu_s=5,
                     system_cpu_s=1, peak_rss_kib=2048)
        row = MODULE.extract(self.checkpoint(), usage)
        self.assertEqual(row['checkpoint_wall_s'], 3.5)
        self.assertEqual(row['worker_elapsed_s'], 20)
        self.assertEqual(row['process_peak_rss_mib'], 2)

    def test_uncommitted_move_and_malformed_stationarity(self):
        cp = self.checkpoint(); cp['history'][-1]['move'] = {'a':1}
        with self.assertRaises(ValueError): MODULE.extract(cp)
        cp['status'] = 'planning'
        self.assertIsNone(MODULE.extract(cp)['accepted_exchanges'])
        cp['history'][-1]['iteration'] = 7
        with self.assertRaises(ValueError): MODULE.extract(cp)

    def test_no_records_does_not_invent_measurements(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows, evidence = MODULE.collect(Path(tmp))
        self.assertEqual(len(rows), 20)
        self.assertTrue(all(r['status']=='not-recorded' for r in rows))
        self.assertEqual(evidence, {})

    def test_recovers_new_planner_location_without_overwriting_old_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            recovered=root/'results/revision-concurrency-recover-20261123/plans/leaf-spine-s149'
            recovered.mkdir(parents=True)
            (recovered/'phase1.json').write_text('{}')
            path,usage,_=MODULE.locations(root,'leaf-spine',149,1)
            self.assertEqual(path,recovered/'phase1.json')
            self.assertEqual(usage,recovered/'phase1-usage.json')
            original=root/'results/revision-concurrency-continue-20261123/plans/leaf-spine-s149'
            original.mkdir(parents=True)
            (original/'phase1.json').write_text('{}')
            self.assertEqual(MODULE.locations(root,'leaf-spine',149,1)[0],original/'phase1.json')


if __name__ == '__main__': unittest.main()
