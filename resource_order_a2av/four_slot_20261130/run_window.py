"""Frozen three-condition check of adjacent four-slot matching-window order."""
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
from four_slot_20261130.window_order import improve
from four_slot_20261130.coordinated import dependency_depth
from revision_20261123.fast_reference.ordering_graph import build as graph_for
from revision_20261123.fast_reference.build_backend import build,digest
from revision_20261123.fast_reference.packet_adapter import run
from revision_20261124.run_fast_comparison import valid_result
from revision_20261123.tail_comparison import load_events

LIBRARY=ROOT/'.tools/queue-initialized-53632af5eeda998e/libns3.36.1-network-debug.so'
BASE=ROOT/'results/four-slot-coordinated-20261130'


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--case',type=int,action='append',help='baseline row index; default 4,7,0')
    args=p.parse_args();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    for name in ('window_order.py','run_window.py'):shutil.copy2(Path(__file__).with_name(name),out/name)
    prior=json.loads((BASE/'manifest.json').read_text())
    if prior['status']!='completed':raise ValueError('baseline incomplete')
    indices=args.case if args.case is not None else [4,7,0]
    if len(set(indices))!=len(indices) or any(i<0 or i>=len(prior['rows']) for i in indices):
        raise ValueError('unique valid case indices required')
    selected=[prior['rows'][i] for i in indices]
    state=dict(status='running',started_unix=time.time(),cases=[r['case'] for r in selected],
        slots=4,pool_mode='shared',automatic_retries=False,planning_timeout_s=1800,ns3_timeout_s=120,
        code_sha256={name:digest(out/name) for name in ('window_order.py','run_window.py')},rows=[])
    save(out/'manifest.json',state)
    net=network_for('tree','128','heterogeneous');binary=build()
    def timeout(*_):raise TimeoutError('planner reached 1800 seconds')
    signal.signal(signal.SIGALRM,timeout)
    try:
        for previous in selected:
            case=previous['case'];print('START',case,flush=True)
            original=read_plan(BASE/(case+'-plan'))
            row=dict(case=case,source=str(BASE/case),baseline_delivery_ns=previous['delivery_ns'],
                     source_plan_sha256=digest(BASE/(case+'-plan')/'plan.json'),status='planning')
            try:
                signal.alarm(1800);started=time.monotonic()
                plan,info=improve(original,net,slots=4)
                row['order_generation_s']=time.monotonic()-started
                row['proxy_before_us']=info['initial_cost_us'];row['proxy_after_us']=info['final_cost_us']
                row['swaps']=len(info['swaps']);row['passes']=info['passes']
                write_plan(out/(case+'-plan'),plan)
                save(out/(case+'-planning.json'),dict(**row,diagnostic=info))
                if plan.order==original.order:
                    # Keep new planning statistics; copy transport evidence only.
                    for key,value in previous.items():
                        if key not in row:row[key]=value
                    row.update(status='reused',replay_executed=False,source=str(BASE/case),
                               reduction_vs_coordinated_percent=0.)
                else:
                    graph=graph_for(plan,ranks=128,gpus=8);signal.alarm(0)
                    result=valid_result(run(graph,net,out/case,binary,remote_slots=4,local_slots=4,
                                           pool_mode='shared',timeout_s=120,network_library=LIBRARY))
                    row.update(result);row['replay_executed']=True
                    if result['status']=='success':
                        for field in ('backend_sha256','topology_sha256','routes_sha256','simulation_config_sha256',
                                      'physical_messages','physical_bytes','pool_mode'):
                            if result[field]!=previous[field]:raise ValueError('unpaired '+field)
                        if max(result['peak_slots'].values())>4:raise ValueError('slot limit exceeded')
                        load_events(out/case)
                        if dependency_depth(plan)!=dependency_depth(original):raise ValueError('FIFO structure changed')
                        row['reduction_vs_coordinated_percent']=100*(1-result['delivery_ns']/previous['delivery_ns'])
                        compress_traces(out/case)
            except Exception as exc:row.update(status='failed',error=repr(exc))
            finally:signal.alarm(0)
            state['rows'].append(row);save(out/'manifest.json',state)
            print('END',case,row['status'],row.get('delivery_ns'),row.get('swaps'),row.get('error'),flush=True)
        state['status']='completed' if all(r['status'] in ('success','reused') for r in state['rows']) else 'completed-with-failures'
    except BaseException as exc:
        state.update(status='interrupted',error=repr(exc));raise
    finally:state['finished_unix']=time.time();save(out/'manifest.json',state)


if __name__=='__main__':main()
