"""Frozen-algorithm workload boundaries and a classical-objective control.

See results/supplement-protocol-20261118.json before interpreting this study.
No resume/overwrite/retry; incomplete optimizer states are never simulated.
"""
import argparse
from collections import defaultdict
from dataclasses import asdict
import csv
import ctypes
import hashlib
import json
import os
from pathlib import Path
import random
import signal
import time
import traceback

from .benchmark import network_for
from .cover import initial_cover, cover_plan, minimize_joint
from .experiments import demand
from .isolated_objective import minimize_isolated
from .model import Message
from .pairwise_control import pairwise_xor, normalized_config
from .refinement import minimize_leximax
from .scheduler import baseline, construct, interleaved_ranks
from .simai import run


def shared_destinations(messages, n, seed):
    """Preserve each source's exact byte multiset, align destination popularity.

    Rank order is one random permutation shared across sources, with self removed.
    This isolates correlation, unlike renormalizing a different Zipf distribution.
    """
    messages=tuple(messages); groups=defaultdict(list)
    for f in messages:groups[f.src].append(f)
    if set(groups)!=set(range(n)) or any(
        {f.dst for f in fs}!=set(range(n))-{s} or len(fs)!=n-1 for s,fs in groups.items()):
        raise ValueError('requires dense off-diagonal demands')
    popularity=list(range(n));random.Random(seed).shuffle(popularity)
    changed={}
    for src,fs in groups.items():
        for f,dst in zip(sorted(fs,key=lambda f:(-f.bytes,f.id)),(d for d in popularity if d!=src)):
            changed[f.id]=Message(f.id,src,dst,f.bytes)
    return tuple(changed[f.id] for f in messages)


def save_json(path, value):
    path=Path(path);temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(value,indent=2)+'\n');temp.replace(path)


def check_native_interfaces(joint, refinement):
    """The two existing optimizers have different, deliberately separate ABIs."""
    getattr(ctypes.CDLL(str(joint)), 'cover_dependency_bound')
    prefix=ctypes.CDLL(str(refinement))
    for name in ('cover_prefix_create','cover_prefix_evaluate','cover_prefix_destroy'):
        getattr(prefix,name)


def execute(args):
    read=lambda p:json.loads(Path(p).read_text())
    digest=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
    protocol=read(args.protocol)
    if [args.case,args.seed] not in protocol['cells']:
        raise ValueError('condition is not in the prespecified matrix')
    check_native_interfaces(args.native_joint,args.native_bound)
    joint_expected=read('results/tree-heldout83-4m-base-01/manifest.json')['native_bound_sha256']
    if digest(args.native_joint)!=joint_expected:raise ValueError('joint native evaluator changed')
    with Path(protocol['source_table']).open() as f:source=list(csv.DictReader(f))
    ref=Path(next(r['path'] for r in source if r['cohort']=='held-out'
                  and r['method']=='spreadout' and int(r['seed'])==args.seed))
    original=tuple(Message(**f) for f in read(ref/'plan.json')['messages'])
    if args.case=='shared':messages=shared_destinations(original,128,args.seed)
    elif args.case=='small':messages=tuple(demand(128,2**20,'zipf',args.seed))
    elif args.case=='balanced':messages=tuple(demand(128,4*2**20,'balanced',args.seed))
    else:messages=original
    net=network_for('tree','128','heterogeneous')
    ranks=interleaved_ranks(net,across_racks=False);initial=initial_cover(ranks)
    args.output.mkdir(parents=True,exist_ok=False)
    package=Path(__file__).parent
    frozen=read(protocol['core_audit'])['core_files_sha256']
    if any(digest(package/name)!=value for name,value in frozen.items()):
        raise ValueError('frozen algorithm or execution source changed')
    expected_native=read('results/tree-heldout83-4m-leximax-01/manifest.json')['native_sha256']
    if digest(args.native_bound)!=expected_native:raise ValueError('native evaluator changed')
    manifest=dict(case=args.case,seed=args.seed,pid=os.getpid(),started_unix=time.time(),
        protocol=str(args.protocol.resolve()),protocol_sha256=digest(args.protocol),
        source_plan=str((ref/'plan.json').resolve()),source_plan_sha256=digest(ref/'plan.json'),
        source_sha256={p.name:digest(p) for p in package.iterdir() if p.suffix in ('.py','.cpp')},
        native_sha256=digest(args.native_bound),joint_native_sha256=digest(args.native_joint),
        reused_baselines=str(args.reuse_baselines) if args.reuse_baselines else None,
        binary=str(args.binary.resolve()),
        hard_timeout_s=protocol['condition_timeout_s'],status='running',
        planning_timing='Elapsed wall time; concurrent study processes may run. Not an online-cost benchmark.')
    save_json(args.output/'manifest.json',manifest)
    save_json(args.output/'input.json',asdict(cover_plan(messages,initial,ranks)))
    rows=[]; prior=read(ref/'result.json')

    def simulate(method,plan,planning_s):
        path=args.output/method
        result=run(plan,net,path,str(args.binary),timeout_s=120,send_latency_ns=prior['send_latency_ns'])
        inputs=((path/'topology.txt').read_bytes(),(path/'routes.csv').read_bytes(),
                normalized_config(path/'ns3.conf'),result['backend_sha256'])
        expected=((ref/'topology.txt').read_bytes(),(ref/'routes.csv').read_bytes(),
                  normalized_config(ref/'ns3.conf'),prior['backend_sha256'])
        if inputs!=expected:raise ValueError('backend/topology/route/config differs from frozen study')
        row=dict(method=method,status=result['status'],delivery_ns=result.get('delivery_ns'),
                 planning_s=planning_s,path=str(path.resolve()))
        rows.append(row);save_json(args.output/'results.json',rows)
        print(json.dumps(row),flush=True)
        if result['status']!='success':raise RuntimeError('network run failed; not automatically retried')

    def optimize(method,optimizer,start,**options):
        began=time.perf_counter();history=[]
        def checkpoint(c,record):
            history.append(record)
            state=dict(status='stationary' if record['move'] is None else 'planning',
                cover=c,rank_order=ranks,history=history,planning_s=time.perf_counter()-began)
            save_json(args.output/(method+'-planning.json'),state)
            if record['iteration']%100==0 or record['move'] is None:
                print(json.dumps(dict(method=method,iteration=record['iteration'],
                                      status=state['status'],planning_s=state['planning_s'])),flush=True)
        final,_=optimizer(messages,start,net,on_step=checkpoint,**options)
        seconds=time.perf_counter()-began
        simulate(method,cover_plan(messages,final,ranks),seconds)
        return final

    if args.case=='classical':
        optimize('isolated-group',minimize_isolated,initial)
    else:
        reused=set()
        if args.reuse_baselines:
            # Reuse completed simulations only after an explicit diagnosed
            # launcher repair, never recover an arbitrary partial optimizer.
            old_manifest=read(args.reuse_baselines/'manifest.json')
            if (old_manifest['case'],old_manifest['seed'])!=(args.case,args.seed):
                raise ValueError('reused condition differs')
            if read(args.reuse_baselines/'input.json')['messages']!=[asdict(f) for f in messages]:
                raise ValueError('reused messages differ')
            from tests.summarize_supplement import audit_run
            for row in read(args.reuse_baselines/'results.json'):
                if row['method'] not in protocol['simple_methods'] or row['method'] in reused:
                    raise ValueError('reuse is limited to unique baseline records')
                actual=audit_run(row['path'],[asdict(f) for f in messages],ref)
                if actual['delivery_ns']!=row['delivery_ns']:raise ValueError('reused timing differs')
                rows.append(dict(row,reused=True));reused.add(row['method'])
            save_json(args.output/'results.json',rows)
        for method in protocol['simple_methods']:
            if method in reused:continue
            began=time.perf_counter()
            if method=='no-resource':plan=construct(messages,net,shared=False)
            elif method.startswith('pairwise-xor'):
                plan=pairwise_xor(messages,128,ranks if method.endswith('server') else None)
            elif method=='spreadout-server':plan=baseline(messages,'spreadout',128,rank_order=ranks)
            else:plan=baseline(messages,method,128)
            simulate(method,plan,time.perf_counter()-began)
        joint=optimize('cover-joint',minimize_joint,initial,cache_pairs=True,native_bound=args.native_joint)
        optimize('leximax',minimize_leximax,joint,native_bound=args.native_bound,critical_pruning=False)
    manifest.update(status='completed',finished_unix=time.time());save_json(args.output/'manifest.json',manifest)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case',choices=['classical','shared','small','balanced'],required=True)
    parser.add_argument('--seed',type=int,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--protocol',type=Path,default=Path('results/supplement-protocol-20261118.json'))
    parser.add_argument('--native-bound',type=Path,default=Path('build/dependency_prefix.so'))
    parser.add_argument('--native-joint',type=Path,default=Path('build/dependency_partial.so'))
    parser.add_argument('--reuse-baselines',type=Path,help='explicitly checked completed runs from a diagnosed launcher failure')
    parser.add_argument('--binary',type=Path,default=Path('/home/julius/fast/SimAI/bin/SimAI_simulator'))
    args=parser.parse_args()
    if args.output.exists():parser.error('fresh output directory required')
    args.native_bound=args.native_bound.resolve(strict=True);args.binary=args.binary.resolve(strict=True)
    args.native_joint=args.native_joint.resolve(strict=True)
    protocol=json.loads(args.protocol.read_text())
    def expired(signum,frame):raise TimeoutError('prespecified per-condition wall-clock limit')
    signal.signal(signal.SIGALRM,expired);signal.alarm(protocol['condition_timeout_s'])
    started=time.time()
    try:
        execute(args)
    except BaseException as exc:
        if args.output.exists():save_json(args.output/'driver.json',dict(status='timeout' if isinstance(exc,TimeoutError) else 'failed',
            pid=os.getpid(),started_unix=started,finished_unix=time.time(),error=repr(exc),traceback=traceback.format_exc()))
        raise
    finally:signal.alarm(0)
    save_json(args.output/'driver.json',dict(status='completed',exit_code=0,pid=os.getpid(),
                                           started_unix=started,finished_unix=time.time()))
    return 0


if __name__=='__main__':raise SystemExit(main())
