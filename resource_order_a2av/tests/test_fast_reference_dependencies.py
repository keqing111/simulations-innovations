import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'revision_20261123'))
from fast_reference.dependencies import build, topological_order
from fast_reference.export import export


def ancestors(graph, key):
    result, pending = set(), list(graph['nodes'][key]['after'])
    while pending:
        node = pending.pop()
        if node not in result:
            result.add(node); pending.extend(graph['nodes'][node]['after'])
    return result


def fixture():
    # Three physical stages reuse alternate receive buffers. Different local
    # destinations force real redistribution at each receiver.
    stages = [dict(stage=k, quota=100, matching=[1, 0]) for k in range(3)]
    flows = [dict(src=0, dst=1, bytes=10, phase='balance', stage=1),
             dict(src=0, dst=1, bytes=20, phase='intrinsic', stage=0)]
    for k in range(3):
        flows.extend([dict(src=0, dst=2, bytes=100, phase='inter', stage=k),
                      dict(src=2, dst=3, bytes=100, phase='dispatch', stage=k)])
    return dict(flows=flows, stages=stages)


class FastReferenceDependencyTests(unittest.TestCase):
    def test_local_payloads_and_inter_channels_are_preserved(self):
        original = fixture(); graph = build(original, servers=2, gpus=2)
        expected = [dict(f,stage=-1) if f['phase']=='balance' else f for f in original['flows']]
        self.assertEqual([{k:v for k,v in f.items() if k not in ('id','export_records')}
                          for f in graph['flows']],expected)
        self.assertEqual(len(topological_order(graph)), len(graph['nodes']))
        self.assertEqual(len(graph['nodes']['payload_finished']['after']), len(original['flows']))

    def test_balance_coalesces_remote_target_records_not_native_stages(self):
        original = fixture()
        original['flows'].append(dict(src=0,dst=1,bytes=17,phase='balance',stage=0))
        graph = build(original,servers=2,gpus=2)
        flow = graph['flows'][0]
        self.assertEqual(flow['bytes'],27)
        self.assertEqual(flow['stage'],-1)
        self.assertEqual(flow['export_records'],[0,8])
        self.assertEqual(sum(f['bytes'] for f in graph['flows']),sum(f['bytes'] for f in original['flows']))
        for f in graph['flows']:
            records = [original['flows'][i] for i in f['export_records']]
            self.assertEqual(f['bytes'],sum(x['bytes'] for x in records))
            self.assertTrue(all((x['src'],x['dst'],x['phase'])==(f['src'],f['dst'],f['phase']) for x in records))

    def test_send_waits_for_balance_but_not_intrinsic(self):
        graph = build(fixture(), servers=2, gpus=2)
        first = ancestors(graph, 'f2:data_release')
        self.assertIn('f0:data_ready', first)
        self.assertNotIn('f1:data_ready', first)
        self.assertIn('f2:ack_done', ancestors(graph, 'f4:data_release'))
        # Initial credit can be issued before sender-side balance.
        self.assertNotIn('f0:data_ready', ancestors(graph, 'f2:credit_send'))

    def test_double_buffer_not_single_buffer_or_barrier(self):
        graph = build(fixture(), servers=2, gpus=2)
        second = ancestors(graph, 'f4:credit_send')
        third = ancestors(graph, 'f6:credit_send')
        self.assertIn('f2:data_ready', second)
        self.assertNotIn('f3:data_ready', second)
        self.assertIn('f3:data_ready', third)
        self.assertIn('f4:data_ready', third)
        self.assertNotIn('f5:data_ready', third)

    def test_dispatch_waits_for_own_arrival_and_local_stream(self):
        graph = build(fixture(), servers=2, gpus=2)
        self.assertIn('f2:data_ready', ancestors(graph, 'f3:data_release'))
        self.assertIn('f3:data_ready', ancestors(graph, 'f5:data_release'))
        self.assertNotIn('f4:data_ready', ancestors(graph, 'f3:data_release'))

    def test_native_schedules_and_zero_flows_have_acyclic_graphs(self):
        for servers, gpus in ((1, 4), (2, 2), (3, 4), (16, 8)):
            n = servers*gpus
            matrix = [[(s*73+d*29)%101+1 if s != d else 0 for d in range(n)] for s in range(n)]
            native = export(matrix, servers=servers, gpus=gpus)
            graph = build(native, servers=servers, gpus=gpus)
            self.assertEqual(len(topological_order(graph)), len(graph['nodes']))
        empty = build(dict(flows=[], stages=[]), servers=1, gpus=1)
        self.assertEqual(empty['nodes']['payload_finished']['after'], [])

    def test_invalid_reference_and_cycle_are_rejected(self):
        graph = build(fixture(), servers=2, gpus=2)
        graph['nodes']['f0:data_release']['after'].append('missing')
        with self.assertRaisesRegex(ValueError, 'unknown'):
            topological_order(graph)
        graph['nodes']['f0:data_release']['after'][-1] = 'f0:data_ready'
        with self.assertRaisesRegex(ValueError, 'cyclic'):
            topological_order(graph)


if __name__ == '__main__':
    unittest.main()
