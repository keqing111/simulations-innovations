"""Controlled initialization experiment; not a new final scheduler.

Disable isolated-duration alignment, optionally use shared-path filling, and
compare the untouched seed with the SAME partial-cover joint descent. Never
select a seed or stopping point using ns-3 results.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import time

from .benchmark import network_for
from .experiments import demand
from .scheduler import construct
from .cover import queue_cover,cover_plan,minimize_joint
from .simai import run


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--topology',choices=['tree','leaf-spine'],required=True)
    p.add_argument('--scale',choices=['32','128'],default='32')
    p.add_argument('--seed',type=int,default=17)
    p.add_argument('--kib',type=int,default=1024)
    p.add_argument('--kind',choices=['unaligned','resource-fill'],required=True)
    p.add_argument('--native-bound',type=Path,required=True)
    p.add_argument('--binary',default='/home/julius/fast/SimAI/bin/SimAI_simulator')
    a=p.parse_args()
    if a.kib<=0:p.error('positive message scale required')
    a.output.mkdir(parents=True,exist_ok=False)
    native=a.native_bound.resolve(strict=True)
    sources={f.name:hashlib.sha256(f.read_bytes()).hexdigest()
             for f in Path(__file__).parent.iterdir() if f.suffix in ('.py','.cpp')}
    (a.output/'manifest.json').write_text(json.dumps(dict(arguments={k:str(v) if isinstance(v,Path) else v
        for k,v in vars(a).items()},source_sha256=sources,native_sha256=hashlib.sha256(native.read_bytes()).hexdigest()),indent=2))
    net=network_for(a.topology,a.scale,'heterogeneous');flows=demand(net.gpu_count,a.kib*1024,'zipf',a.seed)
    start=time.perf_counter()
    seed=construct(flows,net,alignment=False,shared=a.kind=='resource-fill',anchor_shared=False)
    seed_seconds=time.perf_counter()-start;rows=[];history=[]
    for optimized in (False,True):
        start=time.perf_counter();method=('partial-joint-' if optimized else 'seed-')+a.kind
        dest=a.output/f'{a.topology}-zipf-s{a.seed}-{a.kib}k-{method}'
        plan=seed
        if optimized:
            def checkpoint(c,r):
                history.append(r)
                state=dict(status='planning' if r['move'] else 'proxy_stationary',cover=c,history=history,
                           planning_s=seed_seconds+time.perf_counter()-start)
                f=a.output/'planning.json';tmp=f.with_suffix('.json.tmp')
                tmp.write_text(json.dumps(state));tmp.replace(f)
            c,_=minimize_joint(flows,queue_cover(seed,net.gpu_count),net,partial=True,cache_pairs=True,
                              native_bound=native,on_step=checkpoint)
            plan=cover_plan(flows,c,range(net.gpu_count))
        planning_ms=(seed_seconds+time.perf_counter()-start)*1000
        result=run(plan,net,dest,a.binary)
        row=dict(topology=a.topology,profile='heterogeneous',load='zipf',seed=a.seed,gpus=net.gpu_count,
                 kib_per_rank=a.kib,method=method,status=result['status'],
                 delivery_us=result.get('delivery_ns',0)/1000 if result['status']=='success' else None,
                 planning_ms=planning_ms,path=str(dest))
        rows.append(row);print(json.dumps(row),flush=True)
        tmp=a.output/'summary.csv.tmp'
        with tmp.open('w') as f:
            writer=csv.DictWriter(f,fieldnames=list(row));writer.writeheader();writer.writerows(rows)
        tmp.replace(a.output/'summary.csv')
    return int(any(r['status']!='success' for r in rows))


if __name__=='__main__':raise SystemExit(main())
