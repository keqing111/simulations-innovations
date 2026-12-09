import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from tests.summarize_supplement import validate_workload,condition_status,apply_authorized_retries,apply_authorized_stop,aggregate_comparisons


class SupplementAuditTests(unittest.TestCase):
    reference='MICRO model_parallel_NPU_group: 1 ep: 2 all_gpus: 2\n1\n0 0 0 NONE 0 0 NONE 0 0 ALLTOALL 4194304 0\n'

    def test_stop_requires_exact_authorization_and_current_attempt(self):
        receipt=dict(case='small',seed=83,source='old',output='new',observed_exit_code=143,
                     authorization='那么这次的补测结果我建议到此结束如何？以当前的结果作为实际结果。')
        protocol=dict(cells=[['small',83]])
        self.assertEqual(apply_authorized_stop({'small:83':'old'},protocol,receipt),{'small:83':'new'})
        for changes in ({'authorization':''},{'source':'wrong'},{'output':'old'},
                        {'observed_exit_code':0},{'seed':97}):
            with self.assertRaises(ValueError):
                apply_authorized_stop({'small:83':'old'},protocol,dict(receipt,**changes))

    def test_stop_remains_visible_in_descriptive_aggregate(self):
        row=dict(case='small',seed=83,best_simple_ns=200,old_ns=100,new_ns=150,
                 stopping='author_stopped')
        result=aggregate_comparisons(dict(cells=[['small',83]]),[row])['small']
        self.assertEqual(result['early_stopped'],1)
        self.assertEqual(result['control']['wins'],1)
        self.assertEqual(result['scalar_joint']['losses'],1)

    def test_family_aggregation_keeps_regressions_and_exact_ties(self):
        rows=[dict(case='small',seed=seed,best_simple_ns=b,old_ns=o,new_ns=n)
              for seed,b,o,n in [(1,200,100,100),(2,100,300,200),(3,100,50,100)]]
        protocol=dict(cells=[['small',seed] for seed in [1,2,3]])
        result=aggregate_comparisons(protocol,rows)['small']
        self.assertAlmostEqual(result['speedup_geomean'],1)
        self.assertEqual([result['control'][k] for k in ('wins','ties','losses')],[1,1,1])
        self.assertAlmostEqual(result['scalar_joint']['speedup_geomean'],.75**(1/3))
        self.assertEqual(aggregate_comparisons(protocol,rows[:2])['small'],dict(registered=3,complete=2))

    def test_family_aggregation_rejects_duplicate_unknown_and_invalid_times(self):
        row=dict(case='small',seed=1,best_simple_ns=200,old_ns=100,new_ns=100)
        protocol=dict(cells=[['small',1]])
        for rows in ([row,row],[dict(row,seed=2)],[dict(row,new_ns=0)],
                     [dict(row,new_ns=float('nan'))],[dict(row,new_ns=True)]):
            with self.assertRaises(ValueError):aggregate_comparisons(protocol,rows)
        with self.assertRaises(ValueError):
            aggregate_comparisons(dict(cells=[['small',1],['small',1]]),[row])

    def test_classical_aggregation_uses_its_declared_comparator(self):
        row=dict(case='classical',seed=1,classic_ns=300,prior_best_ns=150,old_ns=200,new_ns=100)
        result=aggregate_comparisons(dict(cells=[['classical',1]]),[row])['classical']
        self.assertAlmostEqual(result['speedup_geomean'],3)
        self.assertAlmostEqual(result['scalar_joint']['speedup_geomean'],2)

    def test_authorized_retry_selection_does_not_consult_results(self):
        item=dict(case='small',seed=83,previous='results/supplement-small-s83-01',
                  current='results/supplement-small-s83-02',prior_exit_code=143)
        receipt=dict(authorization='按原配置重跑两项（推荐）',attempts=[item])
        protocol=dict(cells=[['small',83]])
        self.assertEqual(apply_authorized_retries({},protocol,receipt),
                         {'small:83':'results/supplement-small-s83-02'})
        for changes in ({'seed':97},{'current':item['previous']},{'previous':'wrong'},
                        {'prior_exit_code':0}):
            with self.assertRaises(ValueError):
                apply_authorized_retries({},protocol,dict(receipt,attempts=[dict(item,**changes)]))
        with self.assertRaises(ValueError):
            apply_authorized_retries({},protocol,dict(receipt,attempts=[item,item]))
        with self.assertRaises(ValueError):
            apply_authorized_retries({},protocol,dict(receipt,authorization=''))

    def test_same_and_changed_registered_load(self):
        for amount in (4194304,1048576):
            messages=[dict(src=0,dst=1,bytes=amount),dict(src=1,dst=0,bytes=amount)]
            actual=self.reference.replace('ALLTOALL 4194304','ALLTOALL '+str(amount))
            validate_workload(actual,self.reference,messages)

    def test_incorrect_byte_count_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_workload(self.reference,self.reference,[dict(src=0,dst=1,bytes=1048576)])

    def test_other_execution_changes_are_rejected(self):
        messages=[dict(src=0,dst=1,bytes=4194304)]
        for actual in (self.reference.replace('all_gpus: 2','all_gpus: 4'),
                       self.reference.replace('ALLTOALL','ALLREDUCE'),
                       self.reference.replace('4194304 0','4194304 1')):
            with self.assertRaises(ValueError):validate_workload(actual,self.reference,messages)

    def test_interruption_overrides_stale_manifest_but_not_driver(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'manifest.json').write_text(json.dumps(dict(pid=123,status='running')))
            receipt=[dict(path=str(root),pid=123,observed_exit_code=143)]
            self.assertEqual(condition_status(root,receipt),'interrupted')
            (root/'driver.json').write_text(json.dumps(dict(status='completed')))
            self.assertEqual(condition_status(root,receipt),'completed')

    def test_receipt_must_match_run_identity(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'manifest.json').write_text(json.dumps(dict(pid=123,status='running')))
            with self.assertRaises(ValueError):
                condition_status(root,[dict(path=str(root),pid=999,observed_exit_code=143)])
            self.assertEqual(condition_status(root,[]),'unfinished')
            self.assertEqual(condition_status(root/'absent',[]),'not_started')


if __name__=='__main__':unittest.main()
