"""Selecting unattempted capacities must not rerun the original failed batch."""
import json
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'revision_20261123'))
from revision_20261123 import run_fast_transport_check as controller


class FastTransportControllerTests(unittest.TestCase):
    def test_explicit_fresh_output_and_only_requested_capacity(self):
        def historical(plan, net, folder, slots, **kwargs):
            return dict(status='success', delivery_ns=100, ack_drain_ns=110,
                        measured_capacity=slots)

        def graph_run(graph, net, folder, binary, *, remote_slots, local_slots, pool_mode, **kwargs):
            return dict(status='success', delivery_ns=100, ack_drain_ns=110,
                        measured_capacity=remote_slots, local_capacity=local_slots, pool=pool_mode)

        with tempfile.TemporaryDirectory(prefix='fast-check-controller-test-') as temporary:
            target = Path(temporary)/'fresh'
            with patch.object(controller, 'build', return_value=Path('/unit/backend')), \
                 patch.object(controller, 'historical_run', side_effect=historical), \
                 patch.object(controller, 'run', side_effect=graph_run):
                controller.main(['--output', str(target), '--remote-slots', '4'])
                report = json.loads((target/'manifest.json').read_text())
                self.assertEqual(report['status'], 'completed')
                self.assertEqual(report['remote_slots'], [4])
                self.assertEqual([r['name'] for r in report['rows']],
                    ['fifo-shared-c4-historical', 'fifo-shared-c4', 'fifo-split-c4', 'fast-split-c4'])
                self.assertEqual([r['measured_capacity'] for r in report['rows']], [4,4,4,4])
                self.assertEqual([r['local_capacity'] for r in report['rows'][1:]], [2,2,2])
                original = (target/'manifest.json').read_bytes()
                with self.assertRaisesRegex(ValueError, 'existing acceptance output'):
                    controller.main(['--output', str(target), '--remote-slots', '4'])
                self.assertEqual((target/'manifest.json').read_bytes(), original)


if __name__ == '__main__':unittest.main()
