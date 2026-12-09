import subprocess
import sys
import tempfile
import unittest
import random
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'revision_20261123'))
from fast_reference.dependencies import build, topological_order
from fast_reference.export import export
from fast_reference.graph_io import encode
from fast_reference.ordering_graph import build as ordering_graph
from resource_order.model import Message, Plan
from resource_order.simai import encode as encode_order
from fast_reference.packet_adapter import audit


class PacketDagRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='packet-dag-test-')
        cls.folder = Path(cls.temp.name)
        cls.binary = cls.folder / 'runtime-test'
        source = ROOT / 'revision_20261123/fast_reference/runtime_test.cc'
        subprocess.run(['g++', '-std=c++14', '-O2', '-Wall', '-Wextra', '-Werror',
                        str(source), '-o', str(cls.binary)], check=True, capture_output=True, text=True)
        cls.scan_binary=cls.folder/'scan-reference'
        reference=ROOT/'tests/fixtures/packet_dag_scan_reference.h'
        subprocess.run(['g++','-std=c++14','-O2',f'-DDAG_REFERENCE_HEADER="{reference}"',
                        str(source),'-o',str(cls.scan_binary)],check=True,capture_output=True,text=True)
        cls.frozen_binary = cls.folder / 'frozen-runtime-test'
        subprocess.run(['g++', '-std=c++14', '-O2', '-DCHECK_FROZEN_FIFO',
                        '-I', str(ROOT/'revision_20261122'),
                        '-I', str(ROOT/'tests/fixtures'),
                        str(source), '-o', str(cls.frozen_binary)],
                       check=True, capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_graph(self, graph, remote=1, local=1):
        encoded, ids = encode(graph, remote_slots=remote, local_slots=local)
        path = self.folder/'graph.txt';path.write_text(encoded)
        run = subprocess.run([str(self.binary), str(path)], capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)
        events = {}
        rows = []
        for line in run.stdout.splitlines():
            time, kind, flow, rank, stage = line.split(',')
            rows.append(dict(time_ns=time,event=kind,flow_id=flow,rank=rank,stage=stage))
            if int(flow) >= 0:
                key = int(flow), kind
                self.assertNotIn(key, events)
                events[key] = int(time)
        self.assertEqual(len(events), 5*len(graph['flows']))
        metrics = audit(graph,rows,remote_slots=remote,local_slots=local,pool_mode='split')
        self.assertEqual(metrics['physical_bytes'],sum(f['bytes'] for f in graph['flows']))
        self.assertEqual(metrics['physical_messages'],len(graph['flows']))
        if not graph['flows']:
            self.assertEqual(metrics['delivery_ns'],0)
            self.assertEqual(metrics['ack_drain_ns'],0)
            self.assertTrue(all(value == 0 for value in metrics['peak_slots'].values()))
        times = {}
        for name in topological_order(graph):
            node = graph['nodes'][name]
            minimum = max((times[p] for p in node['after']), default=0)
            if node['kind'] == 'gate':
                times[name] = minimum
            else:
                times[name] = events[node['flow'], node['kind']]
                self.assertGreaterEqual(times[name], minimum, name)
        return events

    def test_native_graphs_complete_and_obey_every_dependency(self):
        for servers, gpus in ((1, 4), (2, 2), (3, 4)):
            n = servers*gpus
            matrix = [[(s*37+d*83)%97+1 if s != d else 0 for d in range(n)] for s in range(n)]
            graph = build(export(matrix, servers=servers, gpus=gpus), servers=servers, gpus=gpus)
            for slots in (1, 2, 4):
                self.run_graph(graph, remote=slots, local=slots)

    def test_registering_future_payloads_does_not_rescan_all_ready_credits(self):
        # All receive requests are dependency-ready, but C=1 allows just one.
        # No data-release is ready until an asynchronous credit callback.
        # Registration must not scan the 24k blocked requests 24k times.
        count=24000
        graph=dict(servers=2,gpus=1,flows=[dict(id=i,src=0,dst=1,bytes=1,stage=i)
            for i in range(count)],nodes={})
        names=('credit_send','credit_arrive','data_release','data_ready','ack_done')
        for i in range(count):
            for kind,name in enumerate(names):
                graph['nodes'][f'f{i}:{name}']=dict(kind=name,flow=i,
                    after=[] if kind==0 else [f'f{i}:{names[kind-1]}'])
        text,_=encode(graph,remote_slots=1,local_slots=1)
        path=self.folder/'registration-scale.txt';path.write_text(text)
        run=subprocess.run([str(self.binary),str(path),'--registration-only'],
                           capture_output=True,text=True,timeout=5)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertIn('registered,24000',run.stdout)
        self.assertNotIn('data_release',run.stdout)

    def test_full_large_graph_progresses_without_scanning_blocked_pools(self):
        count=24000
        graph=dict(servers=2,gpus=1,flows=[dict(id=i,src=0,dst=1,bytes=1,stage=i)
            for i in range(count)],nodes={})
        names=('credit_send','credit_arrive','data_release','data_ready','ack_done')
        for i in range(count):
            for k,name in enumerate(names):
                graph['nodes'][f'f{i}:{name}']=dict(kind=name,flow=i,
                    after=[] if k==0 else [f'f{i}:{names[k-1]}'])
        text,_=encode(graph,remote_slots=1,local_slots=1)
        path=self.folder/'progress-scale.txt';path.write_text(text)
        run=subprocess.run([str(self.binary),str(path)],capture_output=True,text=True,timeout=5)
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(sum(',data_ready,' in line for line in run.stdout.splitlines()),24000)
        self.assertIn(',finished,',run.stdout)

    def test_indexed_executor_has_identical_trace_to_scan_reference(self):
        for seed in range(6):
            rng=random.Random(seed);n=12
            matrix=[[rng.randrange(1,1000) if s!=d else 0 for d in range(n)] for s in range(n)]
            graph=build(export(matrix,servers=3,gpus=4),servers=3,gpus=4)
            for slots in (1,2,4):
                text,_=encode(graph,remote_slots=slots,local_slots=2)
                path=self.folder/'differential.txt';path.write_text(text)
                for mode in ([],['--synchronous']):
                    expected=subprocess.run([str(self.scan_binary),str(path),*mode],capture_output=True,
                                            text=True,timeout=10)
                    actual=subprocess.run([str(self.binary),str(path),*mode],capture_output=True,
                                          text=True,timeout=10)
                    self.assertEqual(expected.returncode,0,expected.stderr)
                    self.assertEqual(actual.returncode,0,actual.stderr)
                    self.assertEqual(actual.stdout,expected.stdout,(seed,slots,mode))

    def test_pregranted_remote_credit_does_not_block_local_balance(self):
        # A single *shared* receive pool would reserve ranks 1 and 3 for remote
        # data before the local balancing needed to release those data sends.
        # Separate local/remote pools retain the source algorithm's overlap.
        original = dict(stages=[dict(stage=0, quota=100, matching=[1, 0])], flows=[
            dict(src=0, dst=1, bytes=10, phase='balance', stage=1),
            dict(src=2, dst=3, bytes=10, phase='balance', stage=0),
            dict(src=1, dst=3, bytes=100, phase='inter', stage=0),
            dict(src=3, dst=1, bytes=100, phase='inter', stage=0)])
        events = self.run_graph(build(original, servers=2, gpus=2))
        self.assertEqual(events[2, 'credit_send'], 0)
        self.assertLess(events[2, 'credit_send'], events[1, 'data_ready'])
        self.assertGreaterEqual(events[2, 'data_release'], events[0, 'data_ready'])
        self.assertGreaterEqual(events[3, 'data_release'], events[1, 'data_ready'])

    def test_empty_graph_finishes_and_invalid_capacities_rejected(self):
        graph = build(dict(flows=[], stages=[]), servers=1, gpus=1)
        self.assertEqual(self.run_graph(graph), {})
        with self.assertRaises(ValueError):
            encode(graph, remote_slots=0, local_slots=1)

    def test_truncated_graph_rejected(self):
        path = self.folder/'invalid.txt';path.write_text('packet-dag-v1 2 1 1 1 shared 1 5\n')
        run = subprocess.run([str(self.binary), str(path)], capture_output=True, text=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn('truncated', run.stderr)

    def test_fast_remote_stream_stays_serial_despite_larger_physical_slot_cap(self):
        # Source-derived characterization, not a performance benchmark:
        # CUDA stream1 finishes quiet() before its next inter-node kernel.
        original = dict(
            stages=[dict(stage=k, quota=100, matching=[(s+k+1)%4 for s in range(4)])
                    for k in range(3)],
            flows=[dict(src=0, dst=2*(k+1), bytes=100, phase='inter', stage=k)
                   for k in range(3)])
        graph = build(original, servers=4, gpus=2)
        for slots in (1, 4, 8):
            events = self.run_graph(graph, remote=slots, local=2)
            for current in (1, 2):
                self.assertGreaterEqual(events[current,'data_release'], events[current-1,'ack_done'])

        # The same executor must not silently impose that FAST-specific
        # completion dependency on ordinary FIFO schedules with spare slots.
        messages = tuple(Message(k,0,2*(k+1),100) for k in range(3))
        fifo = ordering_graph(Plan.from_order(messages,range(3)), ranks=8, gpus=2)
        events = self.run_graph(fifo, remote=4, local=2)
        self.assertLess(max(events[k,'data_release'] for k in range(3)),
                        min(events[k,'ack_done'] for k in range(3)))

    def test_uniform_pool_matches_frozen_fifo_event_times(self):
        # This establishes event-state semantics with artificial fixed delays,
        # not exact ns-3 packet-event ordering under shared queue contention.
        for seed in range(4):
            rng = random.Random(seed)
            messages = [Message(100+i, s, d, 1000+i) for i,(s,d) in enumerate(
                (s,d) for s in range(6) for d in range(6) if s != d)]
            order = [f.id for f in messages];rng.shuffle(order)
            plan = Plan.from_order(messages, order)
            graph = ordering_graph(plan, ranks=6, gpus=2)
            _, commands, _ = encode_order(plan, 6)
            command_path = self.folder/'commands.csv';command_path.write_text(commands)
            for slots in (1, 2, 4, 8):
                text, _ = encode(graph, remote_slots=slots, local_slots=slots, pool_mode='shared')
                path = self.folder/'graph.txt';path.write_text(text)
                actual = subprocess.run([str(self.binary), str(path)], capture_output=True, text=True, timeout=10)
                expected = subprocess.run([str(self.frozen_binary), str(path), str(command_path)],
                                          capture_output=True, text=True, timeout=10)
                self.assertEqual(actual.returncode, 0, actual.stderr)
                self.assertEqual(expected.returncode, 0, expected.stderr)

                def event_times(output):
                    events = {}
                    for row in output.splitlines():
                        t, kind, flow, rank, stage = row.split(',')
                        if kind in ('credit_send','credit_arrive','data_release','data_ready','ack_done') and int(flow)>=0:
                            events[int(flow),kind] = int(t)
                    return events

                self.assertEqual(event_times(actual.stdout), event_times(expected.stdout), (seed, slots))


if __name__ == '__main__':
    unittest.main()
