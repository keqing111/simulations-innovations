from pathlib import Path
import gzip
import tempfile
import unittest

from resource_order.cover_diagnostics import interval_difference, resource_gap_queue_state


class GapQueueTests(unittest.TestCase):
    def test_interval_difference_merges_and_splits(self):
        self.assertEqual(interval_difference([(0,10),(8,20),(30,40)],[(2,4),(4,8),(15,35)]),
                         [(0,2),(8,15),(35,40)])
        self.assertEqual(interval_difference([],[(0,10)]),[])
        self.assertEqual(interval_difference([(0,10)],[(0,10)]),[])

    def fixture(self,root,states):
        (root/'topology.txt').write_text('header\nswitches\n0 1 100Gbps 1us 0\n')
        (root/'commands.csv.events.csv').write_text('time_ns,event\n0,begin\n')
        (root/'native_wan.csv').write_text(
            'start_ns,node_id,port_id,duration_ns,kind,payload_bytes\n'
            '0,0,1,10,0,100\n20,0,1,3,1,0\n30,0,1,10,0,100\n')
        (root/'native_wan_queue.csv').write_text('time_ns,node_id,port_id,queue_bytes\n'+states)

    def test_gap_partition_including_unknown_initial_queue(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);self.fixture(root,'15,0,1,10\n22,0,1,0\n')
            result=resource_gap_queue_state(root,(0,1))
            self.assertEqual(result['internal_nonpayload_ns'],20)
            self.assertEqual(result['nonpayload_wire_service_ns'],3)
            self.assertEqual(result['tx_idle_queue_positive_ns'],5)
            self.assertEqual(result['tx_idle_queue_empty_ns'],7)
            self.assertEqual(result['tx_idle_queue_unknown_ns'],5)
            self.assertEqual((result['payload_first_start_ns'],result['payload_last_end_ns'],
                              result['payload_service_ns']),(0,40,20))

    def test_tied_timestamps_use_final_observed_postevent_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);self.fixture(root,'10,0,1,10\n10,0,1,0\n')
            result=resource_gap_queue_state(root,(0,1))
            self.assertEqual(result['tx_idle_queue_empty_ns'],17)
            self.assertEqual(result['tx_idle_queue_positive_ns'],0)
            self.fixture(root,'')
            self.assertEqual(resource_gap_queue_state(root,(0,1))['tx_idle_queue_unknown_ns'],17)

    def test_compressed_traces_preserve_exact_partition(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);self.fixture(root,'15,0,1,10\n22,0,1,0\n')
            expected=resource_gap_queue_state(root,(0,1))
            for name in ('native_wan.csv','native_wan_queue.csv'):
                path=root/name
                with gzip.open(str(path)+'.gz','wb') as stream:stream.write(path.read_bytes())
                path.unlink()
            self.assertEqual(resource_gap_queue_state(root,(0,1)),expected)


if __name__=='__main__':unittest.main()
