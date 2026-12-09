"""One fixed development input, three new replays, no simulation-guided search."""
import json
import os
from pathlib import Path
import signal
import sys
import time
import resource

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'revision_20261122')]
from run_study import old_run,read_plan,write_plan,save
from resource_order.benchmark import network_for
from revision_20261123.fast_reference.build_backend import build,digest
from revision_20261123.fast_reference.ordering_graph import build as graph_for
from revision_20261123.fast_reference.packet_adapter import run
from revision_20261124.queue_loader import configure
from revision_20261124.run_fast_comparison import valid_result
from revision_20261125.window_order import construct

LIBRARY=ROOT/'.tools/queue-initialized-53632af5eeda998e/libns3.36.1-network-debug.so'
OUT=ROOT/'results/revision-window-pilot-20261125'


def main():
    OUT.mkdir(parents=True,exist_ok=False)
    net=network_for('tree','128','heterogeneous');source=old_run('tree',83,'cover-joint')
    original=read_plan(source);binary=build()
    _,libraries,receipt=configure(binary,json.loads((binary.parent/'manifest.json').read_text()),LIBRARY,os.environ)
    state=dict(status='running',pid=os.getpid(),seed=83,topology='tree',remote_slots=4,local_slots=2,
        pool_mode='split',development=True,planning_timeout_s=1800,ns3_timeout_s=120,rows=[],
        input_path=str(source),input_sha256=digest(source/'plan.json'),backend_sha256=digest(binary),
        libraries=libraries,queue_library_receipt=receipt,
        code_sha256={str(p):digest(p) for p in (Path(__file__),Path(__file__).with_name('window_order.py'))},
        methods=['phase1','window-resource','window-isolated'],automatic_retries=False)
    save(OUT/'manifest.json',state)
    def timeout(signum,frame):raise TimeoutError('pilot planning exceeded 1800 seconds')
    signal.signal(signal.SIGALRM,timeout)
    try:
        for method in state['methods']:
            started=time.perf_counter();row=dict(method=method,status='planning')
            try:
                signal.alarm(1800)
                plan,diagnostic=((original,{}) if method=='phase1' else
                    construct(original.messages,net,remote_slots=4,local_slots=2,
                              shared=method=='window-resource'))
                write_plan(OUT/(method+'-plan'),plan)
                graph=graph_for(plan,ranks=128,gpus=8)
                row.update(planning_wall_s=time.perf_counter()-started,
                           planning_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                           dependency_changed=plan.dependency_key()!=original.dependency_key())
                save(OUT/(method+'-planning.json'),dict(**row,diagnostic=diagnostic))
                signal.alarm(0)
                if digest(LIBRARY)!=libraries[str(LIBRARY)]:raise ValueError('pinned library changed')
                print('REPLAY',method,flush=True)
                result=valid_result(run(graph,net,OUT/method,binary,remote_slots=4,local_slots=2,
                                       pool_mode='split',timeout_s=120,network_library=LIBRARY))
                row.update(result)
            except Exception as exc:row.update(status='failed',error=repr(exc))
            finally:signal.alarm(0)
            state['rows'].append(row);save(OUT/'manifest.json',state)
            print(method,row['status'],row.get('delivery_ns'),row.get('error'),flush=True)
        state['status']='completed' if all(r['status']=='success' for r in state['rows']) else 'completed-with-failures'
    except BaseException as exc:
        state.update(status='interrupted',error=repr(exc));raise
    finally:save(OUT/'manifest.json',state)


if __name__=='__main__':main()
