"""Reuse one frozen whole-message cover on unseen demand seeds; never reoptimize.

This is an explicitly separate offline-template experiment, not per-input
cover-joint. Training input and template hashes remain in the manifest.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import time

from .benchmark import network_for
from .cover import cover_plan
from .experiments import demand
from .scheduler import baseline,construct
from .simai import run


def load_template(root):
    root=Path(root);meta=json.loads((root/'manifest.json').read_text())
    state=json.loads((root/'planning.json').read_text())
    if state['status']!='proxy_stationary' or state['history'][-1]['move'] is not None:
        raise ValueError('only converged templates may transfer')
    c=tuple(tuple(row) for row in state['cover']);ranks=tuple(state['rank_order']);n=len(ranks)
    if set(ranks)!=set(range(n)) or len(c)!=n-1 or any(set(row)!=set(ranks) or len(row)!=n for row in c):
        raise ValueError('invalid complete cover')
    for s in ranks:
        if sorted(row[s] for row in c)!=[d for d in range(n) if d!=s]:raise ValueError('template duplicates or omits a pair')
    if n!=int(meta['scale']):raise ValueError('template scale mismatch')
    return meta,state,c,ranks


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--template',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--seeds',type=int,nargs='+',default=[47,59]);p.add_argument('--kib',type=int,default=4096)
    p.add_argument('--binary',default='/home/julius/fast/SimAI/bin/SimAI_simulator')
    a=p.parse_args();meta,state,c,ranks=load_template(a.template)
    if a.kib<=0:p.error('positive input size required')
    a.output.mkdir(parents=True,exist_ok=False)
    manifest=dict(arguments={k:str(v) if isinstance(v,Path) else v for k,v in vars(a).items()},
        template_manifest=meta,offline_template_planning_s=state['planning_s'],
        template_sha256=hashlib.sha256((a.template/'planning.json').read_bytes()).hexdigest(),
        source_sha256={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in Path(__file__).parent.iterdir() if f.suffix in ('.py','.cpp')})
    (a.output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    net=network_for(meta['topology'],meta['scale'],meta['profile']);rows=[]
    for seed in a.seeds:
        flows=demand(len(ranks),a.kib*1024,'zipf',seed)
        for method in ('cover-template','spreadout','spreadout-server','no-resource'):
            start=time.perf_counter()
            if method=='cover-template':plan=cover_plan(flows,c,ranks)
            elif method=='no-resource':plan=construct(flows,net,shared=False)
            else:plan=baseline(flows,'spreadout',len(ranks),rank_order=ranks if method=='spreadout-server' else None)
            planning_ms=(time.perf_counter()-start)*1000
            dest=a.output/f'{meta["topology"]}-zipf-s{seed}-{a.kib}k-{method}'
            result=run(plan,net,dest,a.binary)
            row=dict(topology=meta['topology'],profile=meta['profile'],load='zipf',seed=seed,gpus=len(ranks),
                kib_per_rank=a.kib,method=method,status=result['status'],
                delivery_us=result.get('delivery_ns',0)/1000 if result['status']=='success' else None,
                planning_ms=planning_ms,predicted_us=None,path=str(dest))
            rows.append(row);print(json.dumps(row),flush=True)
            with (a.output/'summary.csv').open('w') as f:
                w=csv.DictWriter(f,fieldnames=list(row));w.writeheader();w.writerows(rows)
    return int(any(r['status']!='success' for r in rows))


if __name__=='__main__':raise SystemExit(main())
