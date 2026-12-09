import unittest

from resource_order.cover_report import comparison_tables,main_matrix_report,partial_matrix_report


class ComparisonTests(unittest.TestCase):
    def test_partial_table_keeps_initialization_and_original_method_separate(self):
        base=dict(gpus='32',topology='tree',profile='heterogeneous',load='zipf',seed='71',kib_per_rank='1024')
        rows=[dict(base,method=m,delivery_us=v) for m,v in
              [('no-resource',100),('cover-joint',90),('partial-joint-greedy',110)]]
        text=partial_matrix_report(rows)
        self.assertIn('| — | — | 100.000 | 90.000 | — | 110.000 | — |',text)
        with self.assertRaises(ValueError):partial_matrix_report(rows+[rows[0]])

    def test_capacity_profiles_are_separate_comparison_groups(self):
        rows={}
        for profile,actual in [('uniform',50.),('heterogeneous',200.)]:
            for method,time in [('cover-joint',actual),('spreadout',100.)]:
                rows[(128,'tree','zipf',31,4096,profile,method)]=dict(
                    gpus=128,topology='tree',load='zipf',seed=31,kib_per_rank=4096,
                    profile=profile,method=method,delivery_us=time)
        tables=comparison_tables(rows)
        self.assertEqual(len(tables['study-comparisons']),2)
        self.assertEqual({r['profile']:r['geometric_speedup'] for r in tables['study-comparisons']},
                         {'uniform':2.,'heterogeneous':.5})
        self.assertTrue(all(r['conditions']==1 for r in tables['study-comparisons']))
        self.assertEqual(tables['study-transfer-comparisons'],[])

    def test_main_matrix_keeps_missing_cases_and_profiles_out(self):
        methods=('spreadout','spreadout-server','no-resource','small-first','large-first','cover-joint')
        def row(seed,method,profile='heterogeneous',value=100.):
            return dict(gpus='128',topology='tree',load='zipf',seed=str(seed),kib_per_rank='4096',
                        profile=profile,method=method,delivery_us=value,planning_ms=2000.)
        data=[row(s,m,value=50. if m=='cover-joint' else 100.) for s in (31,47,59) for m in methods
              if not (s==59 and m=='cover-joint')]
        data.append(row(59,'cover-joint','uniform',1.))
        partial=main_matrix_report(data)
        self.assertIn('完整条件：2/12',partial)
        self.assertIn('| tree | 4 | 2/3 | spreadout | 待完成 | 待完成 |',partial)
        self.assertNotIn('2.0000×',partial)
        data.append(row(59,'cover-joint',value=50.))
        complete=main_matrix_report(data)
        self.assertIn('完整条件：3/12',complete)
        self.assertIn('| tree | 4 | 3/3 | spreadout | 2.0000× | 3/0/0 |',complete)
        with self.assertRaises(ValueError):main_matrix_report(data+[data[0]])
