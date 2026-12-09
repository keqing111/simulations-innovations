import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from resource_order import benchmark
from resource_order import cover
from resource_order.model import Message
from resource_order.topology import build_topology


class BenchmarkCoverTests(unittest.TestCase):
    def test_seed_probe_preserves_unoptimized_control(self):
        from resource_order import seed_probe
        flows=[Message(0,0,2,100),Message(1,1,3,200),Message(2,2,0,300)]
        net=build_topology('tree',racks=2,servers_per_rack=1,gpus_per_server=2);seen=[]
        def fake_run(plan,network,dest,binary):
            self.assertEqual(plan.messages,tuple(flows));seen.append(plan)
            dest.mkdir();return dict(status='success',delivery_ns=123)
        def fake_descent(messages,c,network,**kwargs):
            self.assertTrue(kwargs['partial'])
            kwargs['on_step'](c,dict(move=None,iteration=0))
            return c,[]
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)/'runs'
            argv=['probe','--output',str(out),'--topology','tree','--kind','resource-fill',
                  '--native-bound',__file__]
            with patch('sys.argv',argv),patch.object(seed_probe,'demand',return_value=flows),\
                 patch.object(seed_probe,'network_for',return_value=net),patch.object(seed_probe,'run',side_effect=fake_run),\
                 patch.object(seed_probe,'minimize_joint',side_effect=fake_descent):
                self.assertEqual(seed_probe.main(),0)
            self.assertEqual(len(seen),2)
            self.assertEqual(seen[0].dependency_key(),seen[1].dependency_key())
            with (out/'summary.csv').open() as f:rows=list(csv.DictReader(f))
            self.assertEqual([r['method'] for r in rows],['seed-resource-fill','partial-joint-resource-fill'])

    def test_partial_modes_keep_messages_and_explicit_initializations(self):
        flows=[Message(0,0,2,100),Message(1,1,3,200),Message(2,2,0,300)]
        net=build_topology('tree',racks=2,servers_per_rack=1,gpus_per_server=2);seen={}
        def fake_run(plan,network,dest,binary):
            self.assertEqual(plan.messages,tuple(flows));seen[dest.name]=plan
            dest.mkdir();return dict(status='success',delivery_ns=123)
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)/'runs'
            argv=['benchmark','--output',str(out),'--methods','no-resource','partial-replay-greedy',
                  'partial-joint-greedy','partial-joint-cyclic','--seeds','7','--loads','balanced','--topologies','tree']
            with patch('sys.argv',argv),patch.object(benchmark,'demand',return_value=flows),\
                 patch.object(benchmark,'network_for',return_value=net),patch.object(benchmark,'run',side_effect=fake_run):
                self.assertEqual(benchmark.main(),0)
            prefix='tree-balanced-s7-1024k-'
            self.assertEqual(seen[prefix+'no-resource'].dependency_key(),seen[prefix+'partial-replay-greedy'].dependency_key())
            for method in ['partial-joint-greedy','partial-joint-cyclic']:
                saved=json.loads((out/(prefix+method+'.planning.json')).read_text())
                self.assertEqual(saved['status'],'proxy_stationary')
                self.assertTrue(any(v is None for row in saved['cover'] for v in row))
                self.assertEqual(len(seen[prefix+method].order),len(flows))

    def test_resume_repeats_checkpoint_state_not_committed_move(self):
        import random
        rng=random.Random(27)
        flows=[Message(i*6+j,i,j,rng.randrange(1,100000)) for i in range(6) for j in range(6) if i!=j]
        net=build_topology('tree',racks=2,servers_per_rack=1,gpus_per_server=3)
        ranks=benchmark.interleaved_ranks(net,across_racks=False)
        expected,h=cover.minimize_joint(flows,cover.initial_cover(ranks),net,cache_pairs=True)
        self.assertGreater(len(h),2)
        real=cover.minimize_joint;seen=[]
        def interrupted(*args,**kwargs):
            callback=kwargs['on_step']
            def save_then_stop(c,record):
                callback(c,record)
                if record['iteration']==1:raise RuntimeError('test interruption')
            kwargs['on_step']=save_then_stop
            return real(*args,**kwargs)
        def fake_run(plan,network,dest,binary):
            seen.append(plan);dest.mkdir();return dict(status='success',delivery_ns=123)
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)/'runs'
            argv=['benchmark','--output',str(out),'--methods','cover-joint','--seeds','7',
                  '--loads','balanced','--topologies','tree']
            with patch.object(benchmark,'demand',return_value=flows),patch.object(benchmark,'network_for',return_value=net),\
                 patch.object(benchmark,'run',side_effect=fake_run):
                with patch('sys.argv',argv),patch.object(cover,'minimize_joint',side_effect=interrupted):
                    with self.assertRaisesRegex(RuntimeError,'test interruption'):benchmark.main()
                with patch('sys.argv',argv+['--resume']):self.assertEqual(benchmark.main(),0)
                state=json.loads(next(out.glob('*.planning.json')).read_text())
                self.assertEqual(state['cover'],[list(row) for row in expected])
                # Cache is rebuilt after interruption, so the diagnostic count
                # of regenerated cycles can differ; decisions and scores cannot.
                canonical=lambda items:[{k:v for k,v in row.items() if k!='cycles_checked'} for row in items]
                self.assertEqual(canonical(state['history']),canonical(json.loads(json.dumps(h))))
                self.assertEqual(len(seen),1)
                with patch('sys.argv',argv+['--resume']):self.assertEqual(benchmark.main(),0)
                self.assertEqual(len(seen),1)  # completed run never sampled again
                with patch('sys.argv',[*argv,'--resume','--kib','4096']):
                    with self.assertRaises(SystemExit):benchmark.main()

    def test_same_messages_reach_all_methods_and_cover_has_checkpoint(self):
        flows=[Message(0,0,2,100),Message(1,1,3,200),Message(2,2,0,300)]
        net=build_topology('tree',racks=2,servers_per_rack=1,gpus_per_server=2);seen=[]
        def fake_run(plan,network,dest,binary):
            self.assertEqual(plan.messages,tuple(flows));self.assertIs(network,net)
            seen.append(plan);dest.mkdir();return dict(status='success',delivery_ns=123)
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder)/'runs'
            argv=['benchmark','--output',str(out),'--methods','spreadout-server','cover-capacity',
                  'cover-joint','cover-dependency','--seeds','7','--loads','balanced','--topologies','tree']
            real_replace=Path.replace
            with patch('sys.argv',argv),patch.object(benchmark,'demand',return_value=flows),\
                 patch.object(benchmark,'network_for',return_value=net),patch.object(benchmark,'run',side_effect=fake_run),\
                 patch.object(Path,'replace',autospec=True,side_effect=real_replace) as replacements:
                self.assertEqual(benchmark.main(),0)
            self.assertEqual(sum(call.args[0].name=='summary.csv.tmp' for call in replacements.call_args_list),4)
            self.assertFalse((out/'summary.csv.tmp').exists())
            self.assertEqual(len(seen),4)
            with (out/'summary.csv').open() as f:rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),4)
            for row in rows[1:]:
                p=Path(row['path']);d=json.loads((p/'cover-planning.json').read_text())
                self.assertIsNone(d['history'][-1]['move'])
                self.assertTrue(Path(str(p)+'.planning.json').exists())
