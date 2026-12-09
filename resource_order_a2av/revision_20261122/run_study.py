"""Approved frozen-plan endpoint-concurrency and topology sensitivity study.

No retries, no simulator-feedback optimization, no overwrite of historical data.
The only new planning is the four missing Leaf-Spine seeds. A planning phase
has a 30-minute hard limit; each packet replay has a 120-second limit.
"""
import argparse
import csv
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import resource
import shutil
import signal
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
HERE=Path(__file__).resolve().parent
OUT=ROOT/'results/revision-concurrency-20261122'
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(HERE))
from resource_order.model import Message,Plan
from resource_order.benchmark import network_for
from resource_order.experiments import demand
from replay import run,digest,BUILD

SEEDS=(83,97,109,131,149)
METHODS=('spreadout','spreadout-server','pairwise-xor','pairwise-xor-server',
         'small-first','large-first','no-resource','cover-joint','leximax')
SLOTS=(1,2,4,8)
FROZEN=('cover.py','refinement.py','experiments.py','topology.py','model.py','simai.py','scheduler.py')

def save(path,value):
    path=Path(path);tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(value,indent=2)+'\n');tmp.replace(path)

def load(path):return json.loads(Path(path).read_text())

def read_plan(path):
    data=load(Path(path)/'plan.json')
    return Plan.from_order(tuple(Message(**m) for m in data['messages']),data['order'])

def old_run(fabric,seed,method):
    if fabric=='tree':
        if method=='leximax':return ROOT/f'results/tree-heldout{seed}-4m-leximax-01/final'
        if method.startswith('pairwise'):
            return ROOT/f'results/pairwise-xor-heldout-01/s{seed}-{method}'
        return ROOT/f'results/tree-heldout{seed}-4m-base-01/tree-zipf-s{seed}-4096k-{method}'
    if seed!=83:return None
    prefix=ROOT/'results/revision-leaf-spine83-20261121'
    if method=='leximax':return prefix/'refine/final'
    if method.startswith('pairwise'):return prefix/method
    return prefix/f'base/leaf-spine-zipf-s83-4096k-{method}'

def write_plan(path,plan):
    path.mkdir(parents=True,exist_ok=False)
    save(path/'plan.json',dict(messages=[vars(m) for m in plan.messages],order=plan.order))

def worker(seed,phase):
    from resource_order.cover import initial_cover,cover_plan,minimize_joint
    from resource_order.refinement import minimize_leximax
    from resource_order.scheduler import interleaved_ranks
    net=network_for('leaf-spine','128','heterogeneous')
    flows=demand(128,4*2**20,'zipf',seed)
    folder=OUT/'plans'/f'leaf-spine-s{seed}'
    ranks=interleaved_ranks(net,across_racks=False)
    cover=initial_cover(ranks) if phase==1 else tuple(tuple(r) for r in load(folder/'phase1.json')['cover'])
    history=[];started=time.perf_counter()
    def checkpoint(c,record):
        history.append(record)
        state=dict(status='planning' if record['move'] is not None else 'stationary',
                   cover=c,rank_order=ranks,history=history,planning_s=time.perf_counter()-started)
        save(folder/f'phase{phase}.json',state)
        if len(history)%100==0 or record['move'] is None:
            print(json.dumps(dict(seed=seed,phase=phase,scan=len(history),
                                 elapsed_s=state['planning_s'],stationary=record['move'] is None)),flush=True)
    status='failed'
    try:
        if phase==1:
            final,_=minimize_joint(flows,cover,net,on_step=checkpoint,cache_pairs=True,
                                  native_bound=ROOT/'build/dependency_partial.so')
        else:
            final,_=minimize_leximax(flows,cover,net,on_step=checkpoint,
                                    native_bound=ROOT/'build/dependency_prefix.so',critical_pruning=False)
        write_plan(folder/('cover-joint' if phase==1 else 'leximax'),cover_plan(flows,final,ranks))
        status='completed'
    finally:
        usage=resource.getrusage(resource.RUSAGE_SELF)
        save(folder/f'phase{phase}-usage.json',dict(status=status,elapsed_s=time.perf_counter()-started,
             user_cpu_s=usage.ru_utime,system_cpu_s=usage.ru_stime,peak_rss_kib=usage.ru_maxrss,
             scope='Fresh planning process including imports, checkpoints and plan serialization; excludes ns-3.'))

def plan_leaf(seed):
    from resource_order.scheduler import baseline,construct,interleaved_ranks
    from resource_order.pairwise_control import pairwise_xor
    folder=OUT/'plans'/f'leaf-spine-s{seed}';folder.mkdir(parents=True,exist_ok=False)
    net=network_for('leaf-spine','128','heterogeneous');flows=demand(128,4*2**20,'zipf',seed)
    ranks=interleaved_ranks(net,across_racks=False)
    for method in METHODS[:7]:
        if method.startswith('pairwise'):
            plan=pairwise_xor(flows,128,ranks if method.endswith('server') else None)
        elif method=='no-resource':plan=construct(flows,net,shared=False)
        elif method=='spreadout-server':plan=baseline(flows,'spreadout',128,rank_order=ranks)
        else:plan=baseline(flows,method,128)
        write_plan(folder/method,plan)
    for phase in (1,2):
        command=[sys.executable,'-u',str(Path(__file__).resolve()),'--worker',str(seed),str(phase)]
        began=time.monotonic();print('PLANNING',seed,phase,flush=True)
        with (folder/f'phase{phase}.log').open('x') as stream:
            process=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
            while process.poll() is None:
                if time.monotonic()-began>=1800:
                    print('HARD TIMEOUT: stopping planning process',process.pid,flush=True)
                    os.killpg(process.pid,signal.SIGTERM)
                    try:process.wait(timeout=10)
                    except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait()
                    save(folder/f'phase{phase}-timeout.json',dict(status='timeout',limit_s=1800,command=command))
                    raise TimeoutError(f'Leaf-Spine seed {seed} phase {phase}; no retry')
                time.sleep(30)
                print(json.dumps(dict(seed=seed,phase=phase,pid=process.pid,alive=process.poll() is None,
                                      elapsed_s=round(time.monotonic()-began,1))),flush=True)
            if process.returncode:raise RuntimeError(f'planning failed {seed}/{phase}; no retry')

def compress_traces(path):
    # Keep events/FCT directly readable; losslessly compress high-volume diagnostics.
    for name in ('native_wan.csv','native_wan_queue.csv','native_injection.csv','stdout.log',
                 'qlen.txt','bw.txt','rate.txt','cnp.txt','pfc.txt','trace.out'):
        source=path/name
        if not source.exists() or source.stat().st_size<1024:continue
        target=path/(name+'.gz')
        with source.open('rb') as inp,gzip.open(target,'xb',compresslevel=1) as out:shutil.copyfileobj(inp,out)
        # Verify byte identity before removing this newly-generated uncompressed copy.
        hasher=hashlib.sha256()
        with gzip.open(target,'rb') as inp:
            for block in iter(lambda:inp.read(1024*1024),b''):hasher.update(block)
        if hasher.hexdigest()!=digest(source):raise ValueError('compression integrity failed')
        source.unlink()

def smoke():
    from resource_order.topology import build_topology
    from resource_order.scheduler import baseline
    from resource_order.simai import run as original_run
    net=build_topology('tree',racks=4,servers_per_rack=1,gpus_per_server=4)
    flows=demand(16,64*1024,'zipf',83);plan=baseline(flows,'spreadout',16)
    reference=OUT/'smoke/original'
    result=original_run(plan,net,reference,'/home/julius/fast/SimAI/bin/SimAI_simulator')
    if result['status']!='success':raise RuntimeError('original smoke failed; no retry')
    for capacity in SLOTS:
        result=run(plan,net,OUT/f'smoke/c{capacity}',capacity,reference=reference if capacity==1 else None)
        print('SMOKE',capacity,json.dumps(result),flush=True)
        if result['status']!='success':raise RuntimeError('new backend smoke failed; no retry')
        if result['peak_send_slots']<capacity or result['peak_receive_slots']<capacity:
            raise RuntimeError('smoke did not exercise requested concurrency')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker',nargs=2,type=int,metavar=('SEED','PHASE'))
    args=parser.parse_args();os.chdir(ROOT)
    if args.worker:worker(*args.worker);return
    OUT.mkdir(parents=True,exist_ok=False)
    old=load(ROOT/'results/tree-heldout83-4m-leximax-01/manifest.json')
    hashes={name:digest(ROOT/'resource_order'/name) for name in FROZEN}
    if any(old['source_sha256'][k]!=v for k,v in hashes.items()):raise ValueError('frozen planner changed')
    for fabric in ('tree','leaf-spine'):
        for seed in SEEDS:
            expected=[vars(f) for f in demand(128,4*2**20,'zipf',seed)]
            for method in METHODS:
                path=old_run(fabric,seed,method)
                if path and (load(path/'plan.json')['messages']!=expected or load(path/'result.json')['status']!='success'):
                    raise ValueError('historical input missing/inconsistent')
    manifest=dict(status='running',started_unix=time.time(),pid=os.getpid(),seeds=SEEDS,slots=SLOTS,
                  methods=METHODS,topologies=['tree','leaf-spine'],planning_timeout_s=1800,ns3_timeout_s=120,
                  source_sha256=hashes,study_sources={p.name:digest(p) for p in HERE.iterdir() if p.is_file()},
                  python=sys.version,platform=platform.platform(),affinity=sorted(os.sched_getaffinity(0)),
                  cpu=Path('/proc/cpuinfo').read_text().split('\n\n')[0],
                  frozen_backend_sha256=digest('/home/julius/fast/SimAI/bin/SimAI_simulator'),
                  isolated_build=load(BUILD/'manifest.json'))
    save(OUT/'manifest.json',manifest);rows=[]
    def record(row):
        rows.append(row)
        fields=('topology','seed','slots','method','status','delivery_ns','ack_drain_ns',
                'peak_send_slots','peak_receive_slots','wall_s','historical_exact','path','error')
        with (OUT/'summary.csv.tmp').open('w') as stream:
            writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)
        (OUT/'summary.csv.tmp').replace(OUT/'summary.csv')
        print(json.dumps(row),flush=True)
        manifest.update(completed=len(rows),last=row);save(OUT/'manifest.json',manifest)
    try:
        smoke()
        # Show both fabrics on the already-available first input before new planning.
        conditions=[(f,s) for s in SEEDS for f in ('tree','leaf-spine')]
        for fabric,seed in conditions:
            if fabric=='leaf-spine' and seed!=83:plan_leaf(seed)
            net=network_for(fabric,'128','heterogeneous')
            for capacity in SLOTS:
                for method in METHODS:
                    historical=old_run(fabric,seed,method)
                    source=historical or OUT/'plans'/f'leaf-spine-s{seed}'/method
                    plan=read_plan(source)
                    path=OUT/'runs'/f'{fabric}-s{seed}-c{capacity}-{method}'
                    result=run(plan,net,path,capacity,reference=historical if capacity==1 else None)
                    row=dict(topology=fabric,seed=seed,slots=capacity,method=method,path=str(path),
                             **{k:result.get(k) for k in ('status','delivery_ns','ack_drain_ns','peak_send_slots',
                                                        'peak_receive_slots','wall_s','historical_exact','error')})
                    record(row)
                    if result['status']!='success':raise RuntimeError('Replay failed; stopping without retry: '+str(path))
                    compress_traces(path)
        if len(rows)!=360:raise ValueError('incomplete matrix')
        manifest['status']='completed'
    except BaseException as exc:
        manifest.update(status='failed',error=repr(exc));raise
    finally:
        manifest['finished_unix']=time.time();save(OUT/'manifest.json',manifest)

if __name__=='__main__':main()
