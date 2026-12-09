"""Small demand sensitivity pilot on the unchanged original 128-GPU tree."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'revision_20261122')]
from run_study import old_run,read_plan,write_plan,save,compress_traces
from resource_order.benchmark import network_for
from resource_order.experiments import demand
from resource_order.scheduler import baseline
from four_slot_20261130.ordering import construct
from four_slot_20261130.workloads import perturb_sizes
from revision_20261123.fast_reference.ordering_graph import build as graph_for
from revision_20261123.fast_reference.build_backend import build,digest
from revision_20261123.fast_reference.packet_adapter import run
from revision_20261124.run_fast_comparison import valid_result

LIBRARY=ROOT/'.tools/queue-initialized-53632af5eeda998e/libns3.36.1-network-debug.so'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--load',choices=('jitter','shared-hotspot'),required=True)
    parser.add_argument('--seed',type=int,default=83)
    args=parser.parse_args()
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    net=network_for('tree','128','heterogeneous')
    if args.load=='jitter':
        source=old_run('tree',args.seed,'leximax')
        messages=perturb_sizes(read_plan(source).messages,seed=20261130+args.seed)
        provenance=dict(source=str(source),sha256=digest(source/'plan.json'),
                        jitter_seed=20261130+args.seed,amplitude_ppm=10000)
    else:
        messages=tuple(demand(128,4*2**20,'zipf-shared',args.seed))
        provenance=dict(generator='resource_order.experiments.demand',
                        kind='zipf-shared',exponent=1.2,seed=args.seed)
    payload=[dict(id=f.id,src=f.src,dst=f.dst,bytes=f.bytes) for f in messages]
    save(out/'demand.json',payload)
    binary=build()
    state=dict(status='running',pid=os.getpid(),started_unix=time.time(),
               topology='unchanged original heterogeneous tree',load=args.load,seed=args.seed,
               slots=4,pool_mode='shared',ns3_timeout_s=120,planning_timeout_s=1800,
               source=provenance,demand_sha256=digest(out/'demand.json'),
               backend_sha256=digest(binary),network_library_sha256=digest(LIBRARY),
               code_sha256={str(p):digest(p) for p in (Path(__file__),Path(__file__).with_name('ordering.py'),
                                                     Path(__file__).with_name('workloads.py'))},
               automatic_retries=False,rows=[])
    save(out/'manifest.json',state)
    def timeout(*_):raise TimeoutError('planner reached 1800 seconds')
    signal.signal(signal.SIGALRM,timeout)
    try:
        for method in ('spreadout','large-first','slot-lpt','resource-lpt'):
            print('START',args.load,method,flush=True)
            row=dict(method=method,status='planning')
            started=time.monotonic()
            try:
                signal.alarm(1800)
                if method in ('spreadout','large-first'):
                    plan=baseline(messages,method,128);info={}
                else:plan,info=construct(messages,net,slots=4,resource_aware=method=='resource-lpt')
                row['order_generation_s']=time.monotonic()-started
                write_plan(out/(method+'-plan'),plan)
                graph=graph_for(plan,ranks=128,gpus=8)
                signal.alarm(0)
                row['preparation_s']=time.monotonic()-started
                save(out/(method+'-planning.json'),dict(**row,diagnostic=info))
                result=valid_result(run(graph,net,out/method,binary,remote_slots=4,local_slots=4,
                                       pool_mode='shared',timeout_s=120,network_library=LIBRARY))
                row.update(result)
                if result['status']=='success':compress_traces(out/method)
            except Exception as exc:row.update(status='failed',error=repr(exc))
            finally:signal.alarm(0)
            state['rows'].append(row);save(out/'manifest.json',state)
            print('END',args.load,method,row['status'],row.get('delivery_ns'),row.get('error'),flush=True)
        state['status']='completed' if all(r['status']=='success' for r in state['rows']) else 'completed-with-failures'
    except BaseException as exc:
        state.update(status='interrupted',error=repr(exc));raise
    finally:
        state['finished_unix']=time.time();save(out/'manifest.json',state)


if __name__=='__main__':main()
