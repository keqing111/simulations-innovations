"""One approved trace-assisted search and one validation replay; no retries.

Source timings come ONLY from tree/83/C4 frozen first-stage trace. The search
starts from that plan, keeps the full alternating-cycle neighborhood, and uses
the existing two-component ordering with measured endpoint durations replacing
isolated ones. Source-trace reconstruction is not held-out evidence.
"""
import argparse
import csv
import ctypes
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import time
from time import sleep as planner_sleep

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'revision_20261122')]
from run_study import load,save,read_plan,write_plan
from replay import run,digest
from resource_order.benchmark import network_for
from resource_order.cover import cover_plan
from revision_20261123.concurrent_refinement import minimize
from revision_20261123.build_multislot import build
from revision_20261123.multislot_prefix import prefix_evaluator
from revision_20261123.resume_study import deadline_command
from revision_20261124.trace_calibration import extract,reconstruct
from revision_20261124.run_fast_comparison import valid_result

SOURCE=ROOT/'results/revision-concurrency-20261122/runs/tree-s83-c4-cover-joint'
CHECKPOINT=ROOT/'results/tree-heldout83-4m-base-01/tree-zipf-s83-4096k-cover-joint.planning.json'
OUT=ROOT/'results/revision-calibrated-pilot-20261124'


def wait_planner(command, log, on_start=None):
    process=subprocess.Popen(command,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    try:
        if on_start:on_start(process.pid)
        while process.poll() is None:
            print('PLANNING',process.pid,flush=True)
            planner_sleep(30)
        return process.returncode
    finally:
        # A controller cancellation must not orphan a live planning worker.
        if process.poll() is None:
            try:os.killpg(process.pid,signal.SIGTERM)
            except ProcessLookupError:pass
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:pass
                process.wait()


def worker(output):
    manifest=load(output/'manifest.json')
    for path,sha in manifest['sources'].items():
        if digest(path)!=sha:raise ValueError('source changed: '+path)
    library=Path(manifest['native']['binary'])
    if digest(library)!=manifest['native']['binary_sha256']:raise ValueError('library changed')
    plan=read_plan(SOURCE);source=load(CHECKPOINT)
    costs={(s,d):tuple(v) for s,d,v in load(output/'calibration.json')['costs']}
    started=time.perf_counter();history=[]
    def checkpoint(cover,step):
        history.append(step)
        save(output/'planning.json',dict(status='stationary' if step['move'] is None else 'planning',
            cover=cover,rank_order=source['rank_order'],history=history,planning_s=time.perf_counter()-started))
        if len(history)%25==0 or step['move'] is None:
            print(json.dumps(dict(iteration=step['iteration'],joint_us=step['joint_us'],
                                  elapsed_s=time.perf_counter()-started,stationary=step['move'] is None)),flush=True)
    status='failed'
    try:
        cover,_=minimize(plan.messages,tuple(tuple(r) for r in source['cover']),
            network_for('tree','128','heterogeneous'),slots=4,native_library=library,
            phase='refine',costs_override=costs,on_step=checkpoint)
        write_plan(output/'plan',cover_plan(plan.messages,cover,source['rank_order']))
        status='completed'
    finally:
        usage=resource.getrusage(resource.RUSAGE_SELF)
        save(output/'planning-usage.json',dict(status=status,wall_s=time.perf_counter()-started,
             user_cpu_s=usage.ru_utime,system_cpu_s=usage.ru_stime,peak_rss_kib=usage.ru_maxrss))


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=OUT)
    parser.add_argument('--worker',action='store_true')
    args=parser.parse_args(argv);output=args.output.resolve()
    if args.worker:
        worker(output);return
    output.mkdir(parents=True,exist_ok=False)
    state=dict(status='preparing',pid=os.getpid(),started_unix=time.time(),
        seed=83,topology='tree',slots=4,pool_mode='shared',planning_timeout_s=1800,
        ns3_timeout_s=120,retries=False,scope='single-input simulation-assisted offline development',
        rows=[],sources={str(p):digest(p) for p in (
            SOURCE/'plan.json',SOURCE/'commands.csv.events.csv',CHECKPOINT,Path(__file__),
            ROOT/'revision_20261124/trace_calibration.py',
            ROOT/'revision_20261123/concurrent_refinement.py',ROOT/'revision_20261123/multislot_prefix.py',
            ROOT/'revision_20261123/multislot_prefix.cpp')})
    save(output/'manifest.json',state)
    try:
        plan=read_plan(SOURCE);checkpoint=load(CHECKPOINT)
        cover=tuple(tuple(r) for r in checkpoint['cover'])
        if cover_plan(plan.messages,cover,checkpoint['rank_order']).dependency_key()!=plan.dependency_key():
            raise ValueError('checkpoint and trace source queues differ')
        with (SOURCE/'commands.csv.events.csv').open() as f:
            costs,meta=extract(plan,csv.DictReader(f),load(SOURCE/'plan.json')['wire_to_message'])
        predictions=reconstruct(cover,costs,slots=4)
        error=max(abs(x-y) for pair,v in predictions.items() for x,y in zip(v,meta['observed'][pair]))
        library=build();state['native']=load(library.parent/'manifest.json')
        fast=prefix_evaluator(cover,costs,ctypes.CDLL(str(library)),slots=4)
        predicted=fast.original_us;fast.close()
        if error>1e-6 or abs(predicted-meta['observed_delivery_us'])>1e-6:
            raise ValueError('calibrated recurrence did not reconstruct source trace')
        save(output/'calibration.json',dict(costs=[(s,d,v) for (s,d),v in sorted(costs.items())],
            max_reconstruction_error_us=error,observed_delivery_us=meta['observed_delivery_us'],
            prefix_prediction_us=predicted,source=str(SOURCE),interpretation='training-trace fit, not validation'))
        state['status']='planning';save(output/'manifest.json',state)
        command=deadline_command([sys.executable,'-u',str(Path(__file__).resolve()),
                                  '--worker','--output',str(output)],1800)
        def record_pid(pid):
            state['worker_pid']=pid;save(output/'manifest.json',state)
        with (output/'planning.log').open('x') as log:
            returncode=wait_planner(command,log,on_start=record_pid)
        if returncode:
            state.update(status='planning-timeout' if returncode in (124,137) else 'planning-failed',
                         returncode=returncode)
            return
        final=load(output/'planning.json')
        if final['status']!='stationary':raise ValueError('planner did not reach local stop')
        state['status']='replaying';save(output/'manifest.json',state)
        print('REPLAY one candidate; timeout 120s',flush=True)
        result=run(read_plan(output/'plan'),network_for('tree','128','heterogeneous'),
                   output/'replay',4,timeout_s=120)
        state['rows'].append(valid_result(result))
        state['status']='completed' if result['status']=='success' else 'replay-failed'
    except BaseException as exc:
        state.update(status='failed',error=repr(exc));raise
    finally:
        state['finished_unix']=time.time();save(output/'manifest.json',state)


if __name__=='__main__':main()
