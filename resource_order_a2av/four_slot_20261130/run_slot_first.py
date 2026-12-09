"""Replay the slot-first ablation on exactly the retained pilot demands."""
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'revision_20261122')]
from run_study import read_plan,write_plan,save,compress_traces
from resource_order.benchmark import network_for
from four_slot_20261130.slot_first import construct
from revision_20261123.fast_reference.ordering_graph import build as graph_for
from revision_20261123.fast_reference.build_backend import build,digest
from revision_20261123.fast_reference.packet_adapter import run
from revision_20261124.run_fast_comparison import valid_result

LIBRARY=ROOT/'.tools/queue-initialized-53632af5eeda998e/libns3.36.1-network-debug.so'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,action='append',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    net=network_for('tree','128','heterogeneous');binary=build()
    state=dict(status='running',pid=os.getpid(),started_unix=time.time(),
        slots=4,pool_mode='shared',ns3_timeout_s=120,planning_timeout_s=1800,
        code_sha256={str(p):digest(p) for p in (Path(__file__),Path(__file__).with_name('slot_first.py'))},
        automatic_retries=False,rows=[])
    save(out/'manifest.json',state)
    def timeout(*_):raise TimeoutError('planner reached 1800 seconds')
    signal.signal(signal.SIGALRM,timeout)
    try:
        for source in args.source:
            source=source.resolve()
            prior=json.loads((source/'manifest.json').read_text())
            if prior['status']!='completed':raise ValueError('source pilot must be complete')
            seed=prior['seed'];load=prior.get('load','zipf');case=f'{load}-s{seed}'
            original=read_plan(source/'large-first-plan')
            old={r['method']:r for r in prior['rows']}
            for method in ('slot-first','slot-first-resource'):
                print('START',case,method,flush=True)
                target=out/case/method;plan_folder=out/case/(method+'-plan')
                row=dict(case=case,seed=seed,load=load,method=method,source=str(source),
                         source_sha256=digest(source/'large-first-plan/plan.json'),status='planning')
                started=time.monotonic()
                try:
                    signal.alarm(1800)
                    plan,info=construct(original.messages,net,slots=4,resource_aware=method=='slot-first-resource')
                    row['order_generation_s']=time.monotonic()-started
                    write_plan(plan_folder,plan)
                    graph=graph_for(plan,ranks=128,gpus=8)
                    signal.alarm(0)
                    row['preparation_s']=time.monotonic()-started
                    save(out/case/(method+'-planning.json'),dict(**row,diagnostic=info))
                    result=valid_result(run(graph,net,target,binary,remote_slots=4,local_slots=4,
                                           pool_mode='shared',timeout_s=120,network_library=LIBRARY))
                    row.update(result)
                    if result['status']=='success':
                        for field in ('backend_sha256','topology_sha256','routes_sha256',
                                      'simulation_config_sha256','physical_messages','physical_bytes','pool_mode'):
                            if result[field]!=old['large-first'][field]:raise ValueError('unpaired '+field)
                        if max(result['peak_slots'].values())>4:raise ValueError('slot limit exceeded')
                        row['reduction_vs_lpt_percent']=100*(1-result['delivery_ns']/old['large-first']['delivery_ns'])
                        row['reduction_vs_spreadout_percent']=100*(1-result['delivery_ns']/old['spreadout']['delivery_ns'])
                        compress_traces(target)
                except Exception as exc:
                    row.update(status='failed',error=repr(exc))
                    row.pop('reduction_vs_lpt_percent',None);row.pop('reduction_vs_spreadout_percent',None)
                finally:signal.alarm(0)
                state['rows'].append(row);save(out/'manifest.json',state)
                print('END',case,method,row['status'],row.get('delivery_ns'),row.get('error'),flush=True)
        state['status']='completed' if all(r['status']=='success' for r in state['rows']) else 'completed-with-failures'
    except BaseException as exc:
        state.update(status='interrupted',error=repr(exc));raise
    finally:
        state['finished_unix']=time.time();save(out/'manifest.json',state)


if __name__=='__main__':main()
