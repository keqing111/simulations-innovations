"""Packet inputs must retain repeated physical GPU pairs from native FAST."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'revision_20261123'))
from fast_reference import packet_adapter
from fast_reference.dependencies import build
from resource_order.model import Message, Plan
from resource_order.simai import validate_fct
from resource_order.topology import build_topology


class FastPacketPreparationTests(unittest.TestCase):
    def test_repeated_physical_pair_is_not_rejected_or_merged(self):
        original = dict(stages=[dict(stage=k, quota=100, matching=[1, 0]) for k in range(2)],
                        flows=[dict(src=0, dst=2, bytes=100, phase='inter', stage=0),
                               dict(src=0, dst=2, bytes=200, phase='inter', stage=1),
                               dict(src=2, dst=0, bytes=500, phase='inter', stage=1)])
        graph = build(original, servers=2, gpus=2)
        net = build_topology('tree', racks=2, servers_per_rack=1, gpus_per_server=2)
        with tempfile.TemporaryDirectory(prefix='fast-packet-input-test-') as temporary:
            root = Path(temporary)
            binary = root/'backend';binary.write_bytes(b'not an executable: unit fixture')
            (root/'manifest.json').write_text(json.dumps(dict(status='built',
                binary_sha256=packet_adapter.digest(binary), libraries={})))
            # Only the external process is replaced. All preparation/validation
            # runs normally; no packet experiment or retry occurs in this test.
            with patch.object(packet_adapter.subprocess, 'run',
                              side_effect=subprocess.TimeoutExpired('unit fixture', 0)):
                result = packet_adapter.run(graph, net, root/'run', binary,
                                            remote_slots=4, local_slots=2)
            self.assertEqual(result['status'], 'failed')
            self.assertIn('TimeoutExpired', result['error'])
            folder = root/'run'
            self.assertEqual((folder/'schedule.csv').read_text().splitlines(),
                             ['0,2,100,0', '0,2,200,0', '2,0,500,0'])
            payload = json.loads((folder/'plan.json').read_text())
            messages = tuple(Message(**f) for f in payload['messages'])
            self.assertEqual([(f.id, f.src, f.dst, f.bytes) for f in messages],
                             [(0,0,2,100), (1,0,2,200), (2,2,0,500)])
            mapping = {int(k):v for k,v in payload['wire_to_message'].items()}
            self.assertEqual(mapping, {0:0, 1:1, 2:2})
            send, recv = {}, {}
            lines = (folder/'commands.csv').read_text().splitlines()
            for line in lines[1:]:
                rank, stage, s, r, peer = map(int, line.split(','))
                if s >= 0:self.assertNotIn(s, send);send[s] = rank
                if r >= 0:self.assertNotIn(r, recv);recv[r] = rank
            self.assertEqual(send, {0:0, 1:0, 2:2})
            self.assertEqual(recv, {0:2, 1:2, 2:0})
            # Each physical QP must be independently accounted for in FCT.
            lines = ['00000000 00000200 0 0 100 0 0 0 0',
                     '00000000 00000200 0 0 200 0 0 0 1',
                     '00000200 00000000 0 0 500 0 0 0 2']
            validate_fct(SimpleNamespace(messages=messages), mapping, lines)
            with self.assertRaises(ValueError):
                validate_fct(SimpleNamespace(messages=messages), mapping, lines[:1]+lines[2:])
            # The original unsplit-demand invariant must not be weakened.
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                Plan.from_order(messages, range(3))


if __name__ == '__main__':unittest.main()
