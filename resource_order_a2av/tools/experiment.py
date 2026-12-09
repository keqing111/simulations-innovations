"""Portable configuration-driven experiment entry; frozen algorithm bodies unchanged.

New output only; records failures and does not retry. Plan-only mode needs no ns-3.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import signal
import sys
import time
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from resource_order.model import Plan,Message
from resource_order.benchmark import network_for
from resource_order.experiments import demand
from resource_order.topology import build_topology
from resource_order.scheduler import baseline,construct,interleaved_ranks
from resource_order.cover import initial_cover,cover_plan,minimize_joint
from resource_order.refinement import minimize_two_phase
from resource_order.pairwise_control import pairwise_xor

def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,indent=2)+'\n')

def configuration(c):
    if c.get('scale','128') not in ('8','32','128'):raise ValueError('scale must be 8/32/128')
    if c.get('topology') not in ('tree','leaf-spine'):raise ValueError('topology')
    if c.get('slots') not in (1,2,4,8):raise ValueError('slots')
    if c.get('pool_mode') not in ('shared','split'):raise ValueError('pool_mode')
    if c.get('engine') not in ('legacy','graph'):raise ValueError('engine')
    if c['engine']=='legacy' and (c['slots']!=1 or c['pool_mode']!='shared' or 'fast' in c['methods']):
        raise ValueError('legacy executor requires single shared slots, no FAST')
    if not 1<=c.get('planning_timeout_s',1800)<=1800:raise ValueError('planning timeout')
    if not 1<=c.get('network_timeout_s',120)<=120:raise ValueError('network timeout')
    if not 1<=c.get('max_scans',4000)<=4000:raise ValueError('scan allowance')
    if len(c['methods'])!=len(set(c['methods'])):raise ValueError('duplicate methods')
    allowed={'resource-order','scalar','spreadout','spreadout-server','xor','xor-server',
             'small-first','large-first','no-resource','isolated-group','four-slot','coordinated','fast'}
    if set(c['methods'])-allowed:raise ValueError('unknown method')
    for cell in c['cells']:
        if cell['kib_per_rank']<=0 or cell['load'] not in ('balanced','zipf','zipf-shared','mixed'):raise ValueError('cell')
    return c

def make_plan(method,flows,net,c):
    ranks=interleaved_ranks(net,across_racks=False);n=net.gpu_count
    info={};native=ROOT/'build/dependency_partial.so'
    native=native if native.exists() else None
    if method in ('resource-order','scalar','isolated-group'):
        cover=initial_cover(ranks)
        if method=='resource-order':
            cover,h=minimize_two_phase(flows,cover,net,max_scans=c.get('max_scans',4000),native_bound=native)
            info={'phase1':h[0],'phase2':h[1]}
        elif method=='scalar':
            cover,h=minimize_joint(flows,cover,net,max_scans=c.get('max_scans',4000),native_bound=native)
            info={'phase1':h}
        else:
            from resource_order.isolated_objective import minimize_isolated
            cover,h=minimize_isolated(flows,cover,net);info={'history':h}
        p=cover_plan(flows,cover,ranks)
    elif method=='four-slot':
        from four_slot_20261130 import plan
        p,info=plan(flows,net,slots=c['slots'])
    elif method=='coordinated':
        from four_slot_20261130.coordinated import construct as coordinate
        p,info=coordinate(flows,ranks=n)
    elif method.startswith('xor'):
        p=pairwise_xor(flows,n,ranks if method.endswith('server') else None)
    elif method=='spreadout-server':p=baseline(flows,'spreadout',n,rank_order=ranks)
    elif method=='no-resource':p=construct(flows,net,shared=False)
    else:p=baseline(flows,method,n)
    return p,info

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--config',type=Path,required=True)
    ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--plan-only',action='store_true')
    ap.add_argument('--runtime',type=Path,default=ROOT/'.tools/runtime.json')
    a=ap.parse_args();c=configuration(json.loads(a.config.read_text()))
    out=a.output.resolve();out.mkdir(parents=True,exist_ok=False)
    runtime={} if a.plan_only else json.loads(a.runtime.read_text())
    state={'status':'running','config':c,'plan_only':a.plan_only,'rows':[],
           'interface_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
    save(out/'manifest.json',state)
    def expired(*_):raise TimeoutError('planning time limit')
    signal.signal(signal.SIGALRM,expired)
    for index,cell in enumerate(c['cells']):
        net=(build_topology(c['topology'],racks=2,servers_per_rack=1,gpus_per_server=4)
             if c['scale']=='8' else network_for(c['topology'],c['scale'],'heterogeneous'))
        if cell['load']=='mixed':
            from four_slot_20261130.pressure_inputs import mixed_popularity
            flows=mixed_popularity(net.gpu_count,cell['kib_per_rank']*1024,seed=cell['seed'],shared_percent=cell['shared_percent'])
        else:flows=demand(net.gpu_count,cell['kib_per_rank']*1024,cell['load'],cell['seed'])
        save(out/f'input-{index}.json',[vars(f) for f in flows])
        for method in c['methods']:
            folder=out/f'cell-{index}-{method}';folder.mkdir()
            row={'cell':index,'method':method,**cell};start=time.perf_counter()
            try:
                signal.alarm(c.get('planning_timeout_s',1800))
                if method=='fast':
                    from revision_20261123.fast_reference.export import export
                    from revision_20261123.fast_reference.dependencies import build
                    matrix=[[0]*net.gpu_count for _ in range(net.gpu_count)]
                    for f in flows:matrix[f.src][f.dst]=f.bytes
                    exported=export(matrix,servers=net.gpu_count//net.gpus_per_server,gpus=net.gpus_per_server)
                    graph=build(exported,servers=net.gpu_count//net.gpus_per_server,gpus=net.gpus_per_server)
                    save(folder/'fast-export.json',exported);save(folder/'graph.json',graph)
                else:
                    p,info=make_plan(method,flows,net,c)
                    save(folder/'plan.json',{'messages':[vars(f) for f in p.messages],'order':p.order})
                    save(folder/'planning.json',info)
                row['planning_s']=time.perf_counter()-start;signal.alarm(0)
                if a.plan_only:row['status']='planned'
                elif c['engine']=='legacy':
                    from resource_order.simai import run
                    row.update(run(p,net,folder/'replay',runtime['legacy_binary'],timeout_s=c.get('network_timeout_s',120)))
                else:
                    from revision_20261123.fast_reference.ordering_graph import build
                    from revision_20261123.fast_reference.packet_adapter import run
                    if method!='fast':graph=build(p,ranks=net.gpu_count,gpus=net.gpus_per_server)
                    row.update(run(graph,net,folder/'replay',runtime['graph_binary'],
                        remote_slots=c['slots'],local_slots=c['slots'],pool_mode=c['pool_mode'],
                        timeout_s=c.get('network_timeout_s',120),network_library=runtime['queue_library']))
                if row['status'] not in ('success','planned'):
                    row.pop('delivery_ns',None);row.pop('ack_drain_ns',None)
            except Exception as exc:row.update(status='failed',error=str(exc))
            finally:signal.alarm(0)
            state['rows'].append(row);save(out/'manifest.json',state)
            print(json.dumps({k:row.get(k) for k in ('cell','method','status','delivery_ns','planning_s','error')}),flush=True)
    state['status']='completed' if all(r['status'] in ('success','planned') for r in state['rows']) else 'completed-with-failures'
    save(out/'manifest.json',state)
    with (out/'summary.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=['cell','method','seed','load','kib_per_rank','shared_percent','status','delivery_ns','planning_s','error'],extrasaction='ignore')
        w.writeheader();w.writerows(state['rows'])
    return int(state['status']!='completed')

if __name__=='__main__':raise SystemExit(main())
