import unittest
from resource_order.cover_diagnostics import observed_chain,occupancy,capacity_certificate,interval_overlap_length,resource_gap_readiness


class CoverDiagnosticTests(unittest.TestCase):
    def test_overlap_partition_merges_active_windows(self):
        self.assertEqual(interval_overlap_length([(20,30)],[(0,25),(23,25),(28,40)]),7)
        self.assertEqual(interval_overlap_length([],[(1,3)]),0)

    def test_resource_gap_partition_matches_message_release_and_link_exit(self):
        import json,tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/'topology.txt').write_text('header\nheader\n0 2 100Gbps 1ns 0\n2 1 100Gbps 1ns 0\n2 3 100Gbps 1ns 0\n')
            (root/'plan.json').write_text(json.dumps({'wire_to_message':{'9':7,'10':8}}))
            (root/'commands.csv.events.csv').write_text('event,time_ns\nbegin,100\n')
            (root/'routes.csv').write_text('0,1,2\n2,1,1\n0,3,2\n2,3,3\n')
            packets='node_id,port_id,kind,payload_bytes,flow_id,start_ns,duration_ns\n0,1,0,10,9,110,10\n0,1,0,10,10,130,10\n'
            (root/'native_wan.csv').write_text(packets)
            messages=[dict(id=7,src=0,dst=1,start_ns=0),dict(id=8,src=0,dst=3,start_ns=28)]
            r=resource_gap_readiness(root,(0,2),messages)
            self.assertEqual((r['internal_nonpayload_ns'],r['released_pending_gap_ns'],r['no_released_pending_gap_ns']),(10,2,8))
            import gzip
            with gzip.open(root/'native_wan.csv.gz','wt') as stream:stream.write(packets)
            (root/'native_wan.csv').unlink()
            self.assertEqual(resource_gap_readiness(root,(0,2),messages),r)
            (root/'native_wan.csv').write_text('\n'.join(packets.splitlines()[:2])+'\n')
            with self.assertRaisesRegex(ValueError,'coverage incomplete'):resource_gap_readiness(root,(0,2),messages)

    def test_exact_capacity_floor_and_invalid_coverage(self):
        from resource_order.topology import build_topology
        from resource_order.model import Message
        from resource_order.cover import initial_cover,minimize_proxy
        net=build_topology('tree',racks=4,servers_per_rack=1,gpus_per_server=2,
                          overrides={(12,16):(100,.7),(13,16):(100,.7)})
        flows=[Message(0,0,4,1048576),Message(1,1,6,1048576),
               Message(2,2,4,1048576),Message(3,3,6,1048576)]
        cover=initial_cover((0,1,2,3,4,6,5,7))
        before=capacity_certificate(flows,cover,net)
        final,_=minimize_proxy(flows,cover,net)
        after=capacity_certificate(flows,final,net)
        self.assertFalse(before['capacity_proxy_globally_minimal'])
        self.assertTrue(after['capacity_proxy_globally_minimal'])
        self.assertEqual(after['exact_gap'],'0')
        self.assertEqual(before['exact_lower'],after['exact_lower'])
        self.assertTrue(all(v==0 for v in after['group_slack_us']))
        with self.assertRaises(ValueError):capacity_certificate(flows,[],net)

    def test_chain_telescopes_through_ack_and_credit(self):
        rows=[dict(id=0,send_predecessor=None,receive_predecessor=None,sender_ready_ns=0,
                   credit_arrive_ns=2,start_ns=2,data_ns=10,extra_release_wait_ns=0),
              dict(id=1,send_predecessor=0,receive_predecessor=None,sender_ready_ns=13,
                   credit_arrive_ns=2,start_ns=13,data_ns=20,extra_release_wait_ns=0),
              dict(id=2,send_predecessor=0,receive_predecessor=1,sender_ready_ns=13,
                   credit_arrive_ns=24,start_ns=24,data_ns=30,extra_release_wait_ns=0)]
        r=observed_chain(rows)
        self.assertEqual((r['delivery_ns'],r['transfer_ns'],r['ack_gate_ns'],r['credit_gate_ns']),(30,21,3,6))
        self.assertEqual([m['id'] for m in r['chain']],[2,1,0])
        rows[-1]['extra_release_wait_ns']=1
        with self.assertRaises(ValueError):observed_chain(rows)

    def test_occupancy_merges_and_clips(self):
        self.assertEqual(occupancy([(-2,2),(1,5),(7,12)],10,5),[1,1,.5,.5,1])
        self.assertEqual(occupancy([],10,2),[0,0])
