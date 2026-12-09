import copy
import unittest

from paper.tools.build_boundary_table import render
from tests.summarize_supplement import aggregate_comparisons


class BoundaryTableTests(unittest.TestCase):
    def setUp(self):
        self.protocol = dict(cells=[[case, 1] for case in ('small', 'shared', 'balanced')],
                             simple_methods=['simple'])
        rows = [dict(case=case, seed=1, best_simple_ns=100, old_ns=200, new_ns=200)
                for case, seed in self.protocol['cells']]
        cells = [dict(case=case, seed=seed, status='completed', results=[
            dict(method=m, status='success', planning_s=t)
            for m, t in [('simple', .1), ('cover-joint', 10), ('leximax', 20)]])
            for case, seed in self.protocol['cells']]
        self.snapshot = dict(cells=cells, comparisons=rows,
                             aggregate=aggregate_comparisons(self.protocol, rows))

    def test_complete_preserves_loss_tie_and_additive_planning(self):
        text = render(self.protocol, self.snapshot)
        self.assertEqual(text.count('0.5000× | 0/0/1 | 1.0000× | 0/1/0 | 30.0'), 3)

    def test_rejects_incomplete_duplicate_stale_or_failed(self):
        variants = []
        for mutation in (
            lambda s: s['cells'][0].update(status='unfinished'),
            lambda s: s['cells'].append(s['cells'][0]),
            lambda s: s['comparisons'].pop(),
            lambda s: s['aggregate']['small']['control'].update(speedup_geomean=7),
            lambda s: s['cells'][0]['results'][1].update(planning_s=float('nan')),
            lambda s: s['cells'][0]['results'][0].update(status='failed'),
        ):
            snapshot = copy.deepcopy(self.snapshot)
            mutation(snapshot)
            variants.append(snapshot)
        for snapshot in variants:
            with self.assertRaises(ValueError):
                render(self.protocol, snapshot)

    def test_explicit_stop_is_reported_not_promoted_to_stationarity(self):
        protocol=copy.deepcopy(self.protocol)
        snapshot=copy.deepcopy(self.snapshot)
        protocol['cells'][0][1]=83
        snapshot['cells'][0].update(seed=83,status='evaluated_early_stop',path='stop-output')
        snapshot['comparisons'][0].update(seed=83,stopping='author_stopped')
        snapshot['aggregate']=aggregate_comparisons(protocol,snapshot['comparisons'])
        with self.assertRaises(ValueError):render(protocol,snapshot)
        snapshot['stop_receipt']=dict(case='small',seed=83,output='stop-output',authorization='explicit')
        text=render(protocol,snapshot)
        self.assertIn('1 (1 early-stopped)',text)
        self.assertIn('not a comparison under one common stopping rule',text)


if __name__ == '__main__':
    unittest.main()
