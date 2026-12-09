"""Check whole-message coordinated matching against retained paired baselines."""
import argparse
import json
from pathlib import Path
import shutil
import signal
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'revision_20261122')]
from run_study import read_plan,write_plan,save,compress_traces
from resource_order.benchmark import network_for
from four_slot_20261130.coordinated import construct,dependency_depth
from revision_20261123.fast_reference.ordering_graph import build as graph_for
from revision_20261123.fast_reference.build_backend import build,digest
from revision_20261123.fast_reference.packet_adapter import run
from revision_20261124.run_fast_comparison import valid_result
from revision_20261123.tail_comparison import load_events

LIBRARY=ROOT/'.tools/queue-initialized-53632af5eeda998e/libns3.36.1-network-debug.so'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,action='append',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    for name in ('coordinated.py','run_coordinated.py'):shutil.copy2(Path(__file__).with_name(name),out/name)
    net=network_for('tree','128','heterogeneous');binary=build()
    state=dict(status='running',started_unix=time.time(),sources=[str(p.resolve()) for p in args.source],
               code_sha256={name:digest(out/name) for name in ('coordinated.py','run_coordinated.py')},
               slots=4,pool_mode='shared',automatic_retries=False,planning_timeout_s=1800,ns3_timeout_s=120,rows=[])
    save(out/'manifest.json',state)
    def timeout(*_):raise TimeoutError('planner reached 1800 seconds')
    signal.signal(signal.SIGALRM,timeout)
    try:
        for index,source in enumerate(args.source):
            source=source.resolve();case=f'case{index}-{source.name}'
            print('START',case,flush=True)
            base=read_plan(source/'large-first-plan')
            refs={k:json.loads((source/k/'result.json').read_text()) for k in ('spreadout','large-first')}
            if any(r['status']!='success' for r in refs.values()):raise ValueError('baseline not completed')
            row=dict(case=case,source=str(source),source_plan_sha256=digest(source/'large-first-plan/plan.json'),status='planning')
            started=time.monotonic()
            try:
                signal.alarm(1800)
                plan,info=construct(base.messages,ranks=128)
                row['order_generation_s']=time.monotonic()-started
                write_plan(out/(case+'-plan'),plan)
                graph=graph_for(plan,ranks=128,gpus=8)
                row['preparation_s']=time.monotonic()-started
                signal.alarm(0)
                save(out/(case+'-planning.json'),dict(**row,diagnostic=info))
                result=valid_result(run(graph,net,out/case,binary,remote_slots=4,local_slots=4,
                                       pool_mode='shared',timeout_s=120,network_library=LIBRARY))
                row.update(result)
                if result['status']=='success':
                    for k in ('backend_sha256','topology_sha256','routes_sha256','simulation_config_sha256',
                              'physical_messages','physical_bytes','pool_mode'):
                        if result[k]!=refs['large-first'][k]:raise ValueError('unpaired '+k)
                    if max(result['peak_slots'].values())>4:raise ValueError('slot count exceeded')
                    events,_,_=load_events(out/case)
                    row['senders_started_by_10us']=len({f['src'] for f in events.values() if f['data_release']<=10000})
                    row['dependency_depth']=dependency_depth(plan)
                    row['reduction_vs_lpt_percent']=100*(1-result['delivery_ns']/refs['large-first']['delivery_ns'])
                    row['reduction_vs_spreadout_percent']=100*(1-result['delivery_ns']/refs['spreadout']['delivery_ns'])
                    compress_traces(out/case)
            except Exception as exc:row.update(status='failed',error=repr(exc))
            finally:signal.alarm(0)
            state['rows'].append(row);save(out/'manifest.json',state)
            print('END',case,row['status'],row.get('delivery_ns'),row.get('error'),flush=True)
        state['status']='completed' if all(r['status']=='success' for r in state['rows']) else 'completed-with-failures'
    except BaseException as exc:
        state.update(status='interrupted',error=repr(exc));raise
    finally:state['finished_unix']=time.time();save(out/'manifest.json',state)


if __name__=='__main__':main()
