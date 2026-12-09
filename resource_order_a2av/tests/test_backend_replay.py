import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from resource_order.model import Message,Plan
from tests.replay_backend import load_network,check_inputs,route_map


class BackendReplayTests(unittest.TestCase):
    def test_route_map_ignores_only_row_order(self):
        self.assertEqual(route_map(b'0,3,1\n1,3,3\n'),route_map(b'1,3,3\n0,3,1\n'))
        self.assertNotEqual(route_map(b'0,3,1\n'),route_map(b'0,3,2\n'))
        self.assertNotEqual(route_map(b'0,3,1\n1,3,3\n'),route_map(b'0,3,1\n'))

    def test_route_map_rejects_duplicates_and_bad_rows(self):
        for data in (b'0,3,1\n0,3,1\n',b'0,3,1\n0,3,2\n',b'0,3\n',b'-1,3,1\n'):
            with self.assertRaises(ValueError):route_map(data)

    def test_existing_controlled_case_inputs_are_identical(self):
        reference=Path(__file__).resolve().parents[1]/'results/cover-mechanism-01/initial'
        if not reference.exists():self.skipTest('local reference artifact unavailable')
        raw=json.loads((reference/'plan.json').read_text())
        plan=Plan.from_order([Message(**f) for f in raw['messages']],raw['order'])
        network=load_network(reference/'topology.txt')
        self.assertEqual(network.gpu_count,8)
        check_inputs(plan,network,reference)

    def test_invalid_topology_is_rejected(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'topology.txt'
            for text in ('3 1 1 1 1 A100\n1 2\n0 1 400Gbps 0.7us 1\n',
                         '3 2 1 1 1 A100\n1 2\n0 1 400Gbps 0.7us 0\n'):
                path.write_text(text)
                with self.assertRaises(ValueError):load_network(path)


if __name__=='__main__':unittest.main()
