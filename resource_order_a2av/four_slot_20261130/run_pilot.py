"""Fixed original tree, seed83, shared four-send/four-receive slots.

Retain every positive, negative and failed result. Fresh output only; no retry.
"""
import json
import argparse
import os
from pathlib import Path
import signal
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'revision_20261122')]
from run_study import old_run,read_plan,write_plan,save,compress_traces
from resource_order.benchmark import network_for
from resource_order.scheduler import baseline
from four_slot_20261130.ordering import construct
from revision_20261123.fast_reference.ordering_graph import build as graph_for
from revision_20261123.fast_reference.build_backend import build,digest
from revision_20261123.fast_reference.packet_adapter import run
from revision_20261124.run_fast_comparison import valid_result

OUT=ROOT/'results/four-slot-fixed-tree-pilot-20261130'
LIBRARY=ROOT/'.tools/queue-initialized-53632af5eeda998e/libns3.36.1-network-debug.so'


def main():
    global OUT
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seed',type=int,default=83)
    parser.add_argument('--output',type=Path,default=OUT)
    parser.add_argument('--include-phase-one',action='store_true')
    args=parser.parse_args()
    OUT=args.output.resolve()
    OUT.mkdir(parents=True,exist_ok=False)
    net=network_for('tree','128','heterogeneous')
    source=old_run('tree',args.seed,'leximax')
    original=read_plan(source)
    binary=build()
    methods=('spreadout','large-first','resource-order','slot-lpt','resource-lpt')
    if args.include_phase_one:methods=methods+('original-phase-one',)
    state=dict(status='running',pid=os.getpid(),started_unix=time.time(),
               topology='unchanged original heterogeneous tree',seed=args.seed,
               slots=4,pool_mode='shared',planning_timeout_s=1800,ns3_timeout_s=120,
               source_plan=str(source),source_sha256=digest(source/'plan.json'),
               backend_sha256=digest(binary),network_library_sha256=digest(LIBRARY),
               code_sha256={str(p):digest(p) for p in (Path(__file__),Path(__file__).with_name('ordering.py'))},
               methods=methods,rows=[],automatic_retries=False)
    save(OUT/'manifest.json',state)
    def timeout(*_):raise TimeoutError('planner reached 1800 seconds')
    signal.signal(signal.SIGALRM,timeout)
    try:
        for method in methods:
            print('START',method,flush=True)
            row=dict(method=method,status='planning')
            started=time.monotonic()
            try:
                signal.alarm(1800)
                if method=='resource-order':plan,info=original,{'reused_frozen_plan':True}
                elif method=='original-phase-one':
                    phase_source=old_run('tree',args.seed,'cover-joint')
                    plan=read_plan(phase_source)
                    if plan.messages!=original.messages:
                        raise ValueError('frozen phase-one demand does not match')
                    info={'reused_frozen_plan':True,'source':str(phase_source),
                          'source_sha256':digest(phase_source/'plan.json')}
                elif method in ('spreadout','large-first'):
                    plan=baseline(original.messages,method,128);info={}
                else:
                    plan,info=construct(original.messages,net,slots=4,resource_aware=method=='resource-lpt')
                write_plan(OUT/(method+'-plan'),plan)
                graph=graph_for(plan,ranks=128,gpus=8)
                signal.alarm(0)
                row['preparation_s']=time.monotonic()-started
                save(OUT/(method+'-planning.json'),dict(**row,diagnostic=info))
                result=valid_result(run(graph,net,OUT/method,binary,remote_slots=4,local_slots=4,
                                       pool_mode='shared',timeout_s=120,network_library=LIBRARY))
                row.update(result)
                if result['status']=='success':compress_traces(OUT/method)
            except Exception as exc:
                row.update(status='failed',error=repr(exc))
            finally:signal.alarm(0)
            state['rows'].append(row);save(OUT/'manifest.json',state)
            print('END',method,row['status'],row.get('delivery_ns'),row.get('error'),flush=True)
        state['status']='completed' if all(r['status']=='success' for r in state['rows']) else 'completed-with-failures'
    except BaseException as exc:
        state.update(status='interrupted',error=repr(exc));raise
    finally:
        state['finished_unix']=time.time();save(OUT/'manifest.json',state)


if __name__=='__main__':main()
