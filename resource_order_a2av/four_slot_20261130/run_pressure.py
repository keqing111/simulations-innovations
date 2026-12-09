"""Frozen four-slot algorithm, six prespecified demand conditions; no retries."""
import argparse
from collections import Counter
import os
from pathlib import Path
import platform
import shutil
import signal
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'revision_20261122')]
from run_study import write_plan,save,compress_traces
from resource_order.benchmark import network_for
from resource_order.scheduler import baseline
from four_slot_20261130.slot_first import construct
from four_slot_20261130 import plan as window_planner
from four_slot_20261130.pressure_inputs import mixed_popularity
from revision_20261123.fast_reference.ordering_graph import build as graph_for
from revision_20261123.fast_reference.build_backend import build,digest
from revision_20261123.fast_reference.packet_adapter import run
from revision_20261124.run_fast_comparison import valid_result
from revision_20261123.tail_comparison import load_events

LIBRARY=ROOT/'.tools/queue-initialized-53632af5eeda998e/libns3.36.1-network-debug.so'


def prepare_input(out,cell):
    case=f"s{cell['seed']}-{cell['mib']}m-shared{cell['shared_percent']}"
    folder=out/case;folder.mkdir(parents=True,exist_ok=False)
    flows=mixed_popularity(128,cell['mib']*2**20,seed=cell['seed'],shared_percent=cell['shared_percent'])
    path=folder/'demand.json';save(path,[vars(f) for f in flows])
    return case,flows,path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--seed',type=int,default=157)
    parser.add_argument('--planner',choices=('slot-first','window-planner'),default='slot-first')
    args=parser.parse_args()
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    snap=out/'source';snap.mkdir()
    files=[Path(__file__),Path(__file__).with_name('slot_first.py'),Path(__file__).with_name('pressure_inputs.py'),
           ROOT/'resource_order/experiments.py',ROOT/'resource_order/scheduler.py']
    if args.planner=='window-planner':
        files += [Path(__file__).with_name(name) for name in ('__init__.py','coordinated.py','window_order.py')]
    for p in files:shutil.copy2(p,snap/p.name)
    net=network_for('tree','128','heterogeneous');binary=build()
    cells=[dict(seed=args.seed,mib=mib,shared_percent=p) for mib in (1,4) for p in (0,25,100)]
    methods=('spreadout','large-first',args.planner)
    state=dict(status='running',pid=os.getpid(),started_unix=time.time(),cells=cells,methods=methods,
               python=sys.version,platform=platform.platform(),cpu_count=os.cpu_count(),
               slots=4,pool_mode='shared',planning_timeout_s=1800,ns3_timeout_s=120,
               automatic_retries=False,code_sha256={str(p):digest(p) for p in files},rows=[])
    save(out/'manifest.json',state)
    def timeout(*_):raise TimeoutError('planner reached 1800 seconds')
    signal.signal(signal.SIGALRM,timeout)
    try:
        for cell in cells:
            case,flows,demand_file=prepare_input(out,cell)
            incoming=Counter()
            for f in flows:incoming[f.dst]+=f.bytes
            work=net.work_us(flows)
            descriptors=dict(max_receive_bytes=max(incoming.values()),min_receive_bytes=min(incoming.values()),
                             capacity_bound_us=max(work.values()),messages=len(flows),bytes=sum(f.bytes for f in flows))
            save(out/case/'input_stats.json',descriptors)
            signature=None
            for method in methods:
                print('START',case,method,flush=True)
                row=dict(**cell,case=case,method=method,status='planning',demand_sha256=digest(demand_file))
                started=time.monotonic()
                try:
                    signal.alarm(1800)
                    if method=='slot-first':plan,info=construct(flows,net,slots=4,resource_aware=False)
                    elif method=='window-planner':plan,info=window_planner(flows,net,slots=4)
                    else:plan=baseline(flows,method,128);info={}
                    row['order_generation_s']=time.monotonic()-started
                    write_plan(out/case/(method+'-plan'),plan)
                    graph=graph_for(plan,ranks=128,gpus=8)
                    row['preparation_s']=time.monotonic()-started
                    signal.alarm(0)
                    save(out/case/(method+'-planning.json'),dict(**row,diagnostic=info))
                    target=out/case/method
                    result=valid_result(run(graph,net,target,binary,remote_slots=4,local_slots=4,
                                           pool_mode='shared',timeout_s=120,network_library=LIBRARY))
                    row.update(result)
                    if result['status']=='success':
                        current=tuple(result[k] for k in ('backend_sha256','topology_sha256','routes_sha256',
                            'simulation_config_sha256','physical_messages','physical_bytes','pool_mode'))
                        if signature is None:signature=current
                        if signature!=current:raise ValueError('paired configuration mismatch')
                        if result['physical_messages']!=len(flows) or result['physical_bytes']!=descriptors['bytes']:
                            raise ValueError('payload mismatch')
                        if max(result['peak_slots'].values())>4:raise ValueError('slot limit exceeded')
                        events,_,_=load_events(target)
                        row['senders_started_by_10us']=len({f['src'] for f in events.values() if f['data_release']<=10000})
                        compress_traces(target)
                except Exception as exc:row.update(status='failed',error=repr(exc))
                finally:signal.alarm(0)
                state['rows'].append(row);save(out/'manifest.json',state)
                print('END',case,method,row['status'],row.get('delivery_ns'),row.get('error'),flush=True)
        state['status']='completed' if all(r['status']=='success' for r in state['rows']) else 'completed-with-failures'
    except BaseException as exc:
        state.update(status='interrupted',error=repr(exc));raise
    finally:
        state['finished_unix']=time.time();save(out/'manifest.json',state)


if __name__=='__main__':main()
