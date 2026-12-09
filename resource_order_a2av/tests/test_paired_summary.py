import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'revision_20261123'))
from paired_summary import analyze, normalize, verify_results, METHODS, POLICY


def record(seed,method,value,status='success',slots=1):
    return dict(topology='tree',seed=str(seed),slots=str(slots),method=method,
                status=status,delivery_ns=str(value) if value is not None else '',path='fixture')


class PairedSummaryTests(unittest.TestCase):
    def test_complete_matrix_accounting_without_inventing_results(self):
        result=analyze([record(83,'leximax',100)])
        self.assertEqual(len(result['cells']),400)
        self.assertEqual(sum(not r['derived'] for r in result['cells']),360)
        self.assertEqual(len(result['wide']),40)
        means=next(r for r in result['means'] if (r['topology'],r['slots'],r['method'])==('tree',1,'leximax'))
        self.assertEqual(means['n'],1);self.assertIsNone(means['sample_sd_ms'])
        self.assertEqual(means['not_recorded'],4)

    def test_ratios_are_paired_not_ratio_of_unpaired_means(self):
        result=analyze([record(83,'leximax',100),record(83,'spreadout',200),
                        record(97,'leximax',400),record(97,'spreadout',100),
                        record(109,'leximax',10)])
        row=next(r for r in result['comparisons'] if (r['topology'],r['slots'],r['candidate'],r['baseline'])==
                 ('tree',1,'leximax','spreadout'))
        self.assertEqual(row['n_pairs'],2)
        self.assertAlmostEqual(row['gm_speedup'],math.sqrt(.5))
        self.assertEqual((row['wins'],row['ties'],row['losses']),(1,0,1))
        self.assertIn('109',row['missing_baseline_seeds'])

    def test_failed_baseline_and_policy_stay_failed(self):
        rows=[record(83,m,100,slots=4) for m in METHODS if m not in ('cover-joint','spreadout')]
        rows += [record(83,'cover-joint',None,'failed',slots=4),record(83,'spreadout',None,'failed',slots=4)]
        result=analyze(rows)
        row=next(r for r in result['wide'] if (r['topology'],r['slots'],r['seed'])==('tree',4,83))
        self.assertIsNone(row['best7_ms'])
        self.assertEqual(row[POLICY+'_status'],'failed')
        self.assertIsNone(row[POLICY+'_ms'])

    def test_duplicate_or_invalid_success_fails_loudly(self):
        row=record(83,'leximax',100)
        with self.assertRaisesRegex(ValueError,'duplicate'):
            normalize([row,row])
        with self.assertRaisesRegex(ValueError,'positive'):
            normalize([record(83,'leximax',None)])
        with self.assertRaisesRegex(ValueError,'failed run'):
            normalize([record(83,'leximax',100,'failed')])

    def test_interrupted_is_not_success_or_unattempted(self):
        result=analyze([record(83,'large-first',None,'interrupted')])
        means=next(r for r in result['means'] if
                   (r['topology'],r['slots'],r['method'])==('tree',1,'large-first'))
        self.assertEqual((means['n'],means['interrupted'],means['not_recorded']),(0,1,4))
        self.assertIsNone(means['mean_ms'])
        with self.assertRaisesRegex(ValueError,'completion time'):
            normalize([record(83,'large-first',123,'interrupted')])

    def test_interrupted_verification_requires_existing_directory_not_result(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            row=record(83,'large-first',None,'interrupted')
            row['path']=directory
            verify_results([row])
            row['path']=str(Path(directory)/'missing')
            with self.assertRaisesRegex(ValueError,'interrupted'):
                verify_results([row])

    def test_failed_post_audit_metrics_are_not_valid_completion_times(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory)/'result.json').write_text(json.dumps(
                dict(status='failed',delivery_ns=123,error='unexpected route')))
            row=record(83,'large-first',None,'failed')
            row['path']=directory
            verify_results([row])


if __name__=='__main__':unittest.main()
