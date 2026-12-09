import random
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'revision_20261123'))
from fast_reference.export import export


def matrix(n, seed):
    rng = random.Random(seed)
    return [[rng.randrange(1, 10000) if s != d else 0 for d in range(n)] for s in range(n)]


class FastReferenceExportTests(unittest.TestCase):
    def test_capacity_extension_preserves_legacy_schedules(self):
        for servers, gpus in ((2, 2), (3, 4), (10, 8)):
            demand = matrix(servers*gpus, servers)
            original = export(demand, servers=servers, gpus=gpus, legacy=True)
            extended = export(demand, servers=servers, gpus=gpus)
            self.assertEqual(original['raw_output'], extended['raw_output'])
            self.assertTrue(extended['original_gpu_pair_audit'])

    def test_sixteen_servers_full_local_phases_and_gpu_provenance(self):
        result = export(matrix(128, 17), servers=16, gpus=8)
        self.assertTrue(result['original_gpu_pair_audit'])
        for phase in ('balance', 'intrinsic', 'inter', 'dispatch'):
            self.assertGreater(result['phase_bytes'][phase], 0)
        self.assertEqual(result['remote_bytes'], result['phase_bytes']['inter'])

    def test_single_server_and_zero_remote_demand(self):
        result = export(matrix(4, 19), servers=1, gpus=4)
        self.assertEqual(result['stages'], [])
        self.assertEqual(result['phase_bytes']['inter'], 0)
        self.assertGreater(result['phase_bytes']['intrinsic'], 0)

    def test_original_integer_limit_is_checked_not_silently_changed(self):
        with self.assertRaisesRegex(ValueError, 'frequency sum'):
            export([[0, 2**32-1, 2**32-1], [1, 0, 1], [1, 1, 0]], servers=3, gpus=1)


if __name__ == '__main__':
    unittest.main()
