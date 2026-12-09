import unittest
from collections import defaultdict
from four_slot_20261130.workloads import perturb_sizes
from resource_order.experiments import demand


class WorkloadTests(unittest.TestCase):
    def test_preserves_rows_and_pairs(self):
        flows=demand(16,2**20,'zipf',83)
        changed=perturb_sizes(flows,seed=20261130)
        def totals(fs):
            rows=defaultdict(int)
            for f in fs:rows[f.src]+=f.bytes
            return dict(rows)
        self.assertEqual(totals(flows),totals(changed))
        self.assertEqual([(f.id,f.src,f.dst) for f in flows],[(f.id,f.src,f.dst) for f in changed])
        self.assertTrue(all(f.bytes>0 for f in changed))
        self.assertNotEqual(tuple(flows),changed)
        self.assertEqual(changed,perturb_sizes(flows,seed=20261130))
        reverse=perturb_sizes(flows[::-1],seed=20261130)
        self.assertEqual(changed,reverse[::-1])

    def test_zero_and_invalid(self):
        flows=demand(4,1000,'zipf',83)
        self.assertEqual(tuple(flows),perturb_sizes(flows,seed=1,amplitude_ppm=0))
        for value in (-1,1000000,1.5):
            with self.assertRaises(ValueError):perturb_sizes(flows,seed=1,amplitude_ppm=value)


if __name__=='__main__':unittest.main()
