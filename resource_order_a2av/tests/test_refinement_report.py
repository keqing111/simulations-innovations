import unittest
from summarize_refinement import aggregate, METHODS


class RefinementReportTests(unittest.TestCase):
    def rows(self, seed, final):
        return [dict(cohort='held-out', seed=seed, method=m, status='success',
                     delivery_ns=final if m == 'leximax' else 1000) for m in METHODS]

    def test_missing_and_failed_do_not_become_zero_or_subset_mean(self):
        rows = self.rows(83, 900)
        for extra in ([], [dict(cohort='held-out', seed=97, method='leximax', status='failed')]):
            result = aggregate(rows + extra, [83,97])
            self.assertEqual(result['complete'], 1)
            self.assertFalse(result['aggregate_released'])
            self.assertNotIn('vs_old_geomean', result)

    def test_full_mean_includes_regression_and_one_nanosecond_tie(self):
        rows = self.rows(83, 900) + self.rows(97, 1100) + self.rows(109, 1001)
        result = aggregate(rows, [83,97,109])
        self.assertTrue(result['aggregate_released'])
        self.assertEqual(result['old_win_tie_loss'], [1,1,1])
        self.assertEqual(result['best_win_tie_loss'], [1,1,1])
        self.assertAlmostEqual(result['vs_old_geomean'], (1000/900*1000/1100*1000/1001)**(1/3))


if __name__ == '__main__':
    unittest.main()
