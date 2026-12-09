from pathlib import Path
import tempfile
import unittest
from revision_20261123.render_sensitivity import prepare_data,render


def fixture():
    # Test-only times, deliberately not read from a scientific result folder.
    methods=('spreadout','spreadout-server','pairwise-xor','pairwise-xor-server',
             'small-first','large-first','no-resource','cover-joint','leximax')
    return [dict(topology=top,seed=seed,slots=slots,method=method,status='success',
                 delivery_ns=1000000 if method=='leximax' else 2000000)
            for top in ('tree','leaf-spine') for slots in (1,2,4,8)
            for seed in (83,97,109,131,149) for method in methods]


class SensitivityRenderTests(unittest.TestCase):
    def test_partial_campaign_requires_explicit_preview(self):
        with self.assertRaisesRegex(ValueError,'unfinished'):prepare_data(fixture()[:-1])
        grid,_=prepare_data(fixture()[:-1],preview=True)
        self.assertEqual(grid[-1][0]['n_pairs'],4)

    def test_failed_pair_retains_denominator_and_dispersion_missingness(self):
        rows=fixture()
        rows[0].update(status='failed',delivery_ns=None)
        grid,result=prepare_data(rows)
        self.assertEqual(grid[0][0]['n_pairs'],4)
        self.assertAlmostEqual(grid[0][0]['gm_time_reduction_pct'],50.)
        self.assertEqual(grid[0][0]['missing_baseline_seeds'],'83')
        self.assertEqual(len(result['wide']),40)

    def test_renderer_writes_two_formats_without_relabeling_missing_zero(self):
        grid,_=prepare_data([],preview=True)
        self.assertTrue(all(r['n_pairs']==0 for row in grid for r in row))
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            render(grid,root,preview=True,test_label='SYNTHETIC SOFTWARE TEST — NOT EXPERIMENTAL DATA')
            for ext in ('pdf','png'):self.assertGreater((root/f'sensitivity.{ext}').stat().st_size,1000)


if __name__=='__main__':unittest.main()
