"""Replay preregistered cover checkpoints; diagnostics only, never choose a winner."""
import argparse
import csv
import hashlib
import json
from pathlib import Path

from .benchmark import network_for
from .cover import initial_cover,exchange,cover_plan,isolated_costs,dependency_bound,proposals
from .experiments import demand
from .simai import run


def at_steps(state,steps):
    history=state['history'];wanted=set(steps)
    if not wanted or min(wanted)<0 or max(wanted)>=len(history):raise ValueError('requested state not saved yet')
    c=initial_cover(state['rank_order']);selected={}
    for index,record in enumerate(history):
        if record['iteration']!=index:raise ValueError('non-contiguous history')
        if index in wanted:selected[index]=c
        if index<len(history)-1:
            move=record['move']
            if move is None:raise ValueError('history continued past stationary state')
            c=exchange(c,move['a'],move['b'],move['cycle'])
    if c!=tuple(tuple(row) for row in state['cover']):raise ValueError('replayed cover differs from saved state')
    return selected


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--benchmark',type=Path,required=True);p.add_argument('--checkpoint',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True);p.add_argument('--steps',type=int,nargs='+',required=True)
    p.add_argument('--topology',choices=['tree','leaf-spine'],required=True);p.add_argument('--seed',type=int,required=True)
    p.add_argument('--kib',type=int,required=True);a=p.parse_args()
    meta=json.loads((a.benchmark/'manifest.json').read_text());args=meta['arguments']
    if args.get('trace') or args['loads']!=['zipf']:raise ValueError('diagnostic currently expects synthetic Zipf')
    if a.topology not in args['topologies'] or a.seed not in args['seeds'] or a.kib not in args['kib']:
        raise ValueError('condition outside benchmark')
    for name in ('cover.py','experiments.py','model.py','topology.py','simai.py'):
        if hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()!=meta['source_sha256'][name]:
            raise ValueError('algorithm/execution source changed: '+name)
    raw=a.checkpoint.read_bytes();state=json.loads(raw);selected=at_steps(state,a.steps)
    net=network_for(a.topology,args['scale'],args['profile']);flows=demand(net.gpu_count,a.kib*1024,'zipf',a.seed)
    costs=isolated_costs(flows,net)
    a.output.mkdir(parents=True,exist_ok=False)
    (a.output/'checkpoint-snapshot.json').write_bytes(raw)
    (a.output/'manifest.json').write_text(json.dumps(dict(arguments={k:str(v) if isinstance(v,Path) else v for k,v in vars(a).items()},
        benchmark_manifest=meta,checkpoint_sha256=hashlib.sha256(raw).hexdigest(),
        purpose='fixed trajectory diagnostic; not final plans or best-of-simulation selection'),indent=2)+'\n')
    rows=[]
    for step,c in sorted(selected.items()):
        _,info=proposals(flows,c,net,pairs=set());d=dependency_bound(c,costs);h=state['history'][step]
        if abs(info['proxy_us']-h['proxy_us'])>1e-8 or abs(d-h['dependency_bound_us'])>1e-8:
            raise ValueError('replayed scores disagree with checkpoint')
        dest=a.output/f'exchange-{step:04d}';result=run(cover_plan(flows,c,state['rank_order']),net,dest,args['binary'])
        row=dict(exchanges=step,proxy_us=info['proxy_us'],dependency_us=d,joint_us=max(info['proxy_us'],d),
            status=result['status'],delivery_us=result.get('delivery_ns',0)/1000 if result['status']=='success' else None,path=str(dest))
        rows.append(row);print(json.dumps(row),flush=True)
        with (a.output/'summary.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=list(row));w.writeheader();w.writerows(rows)
    return int(any(r['status']!='success' for r in rows))


if __name__=='__main__':raise SystemExit(main())
