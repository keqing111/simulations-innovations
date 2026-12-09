import unittest
import json
from pathlib import Path
import tempfile
from collections import Counter
from four_slot_20261130.pressure_inputs import mixed_popularity
from resource_order.experiments import demand


class PressureInputsTests(unittest.TestCase):
    def test_case_directory_exists_before_demand_write(self):
        from four_slot_20261130.run_pressure import prepare_input
        with tempfile.TemporaryDirectory() as temp:
            case,flows,path=prepare_input(Path(temp),dict(seed=157,mib=1,shared_percent=25))
            self.assertEqual(len(json.loads(path.read_text())),128*127)
            self.assertEqual(sum(f.bytes for f in flows),128*2**20)
            with self.assertRaises(FileExistsError):
                prepare_input(Path(temp),dict(seed=157,mib=1,shared_percent=25))

    def test_endpoints_equal_existing_distributions(self):
        for percentage,kind in ((0,'zipf'),(100,'zipf-shared')):
            fs=mixed_popularity(16,1048576,seed=157,shared_percent=percentage)
            ref=demand(16,1048576,kind,157)
            self.assertEqual({(f.src,f.dst):f.bytes for f in fs},{(f.src,f.dst):f.bytes for f in ref})

    def test_all_rows_exact_and_positive(self):
        for percentage in (0,1,25,50,99,100):
            fs=mixed_popularity(16,123456,seed=157,shared_percent=percentage)
            rows=Counter()
            for f in fs:rows[f.src]+=f.bytes
            self.assertEqual(dict(rows),{i:123456 for i in range(16)})
            self.assertEqual(len({f.id for f in fs}),16*15)
            self.assertTrue(all(f.bytes>0 for f in fs))
            self.assertEqual(fs,mixed_popularity(16,123456,seed=157,shared_percent=percentage))

    def test_invalid_percentage(self):
        for p in (-1,101,1.5,True):
            with self.assertRaises(ValueError):mixed_popularity(4,100,seed=1,shared_percent=p)


if __name__=='__main__':unittest.main()
