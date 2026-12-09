"""Replay a completed optimizer trajectory with exact pruning, not a new ns-3 run.

Every score and selected move must agree at every iteration, not just the final
plan. Abort immediately on mismatch. Keep the reference experiment untouched.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from resource_order.benchmark import network_for
from resource_order.model import Message
from resource_order.refinement import minimize_leximax


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--native-bound',type=Path,required=True)
    args=parser.parse_args()
    reference=json.loads((args.reference/'planning.json').read_text())
    manifest=json.loads((args.reference/'manifest.json').read_text())
    if reference['status']!='stationary' or reference['history'][-1]['move'] is not None:
        parser.error('reference must be a completed trajectory')
    source=Path(manifest['arguments']['base_run'])/'plan.json'
    base=Path(manifest['arguments']['checkpoint'])
    digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    if digest(source)!=manifest['input_sha256'] or digest(base)!=manifest['checkpoint_sha256']:
        parser.error('reference inputs changed')
    initial=json.loads(base.read_text())
    plan=json.loads(source.read_text())
    flows=[Message(**f) for f in plan['messages']]
    cover=tuple(tuple(r) for r in initial['cover'])
    net=network_for(manifest['arguments']['topology'],manifest['arguments']['scale'],'heterogeneous')
    args.native_bound=args.native_bound.resolve(strict=True)
    args.output.mkdir(parents=True,exist_ok=False)
    package=Path(__file__).resolve().parents[1]/'resource_order'
    record=dict(reference=str(args.reference),reference_sha256=digest(args.reference/'planning.json'),
                native_sha256=digest(args.native_bound),reference_seconds=reference['refinement_s'],
                source_sha256={p.name:digest(p) for p in package.iterdir() if p.suffix in ('.py','.cpp')})
    (args.output/'manifest.json').write_text(json.dumps(record,indent=2))
    started=time.perf_counter();history=[]
    ignore={'critical_pruned','dependency_evaluations'}
    normalize=lambda r:json.loads(json.dumps({k:v for k,v in r.items() if k not in ignore},sort_keys=True))

    def save(c,r):
        index=r['iteration']
        old=reference['history'][index] if index<len(reference['history']) else None
        if old is None or normalize(r)!=normalize(old):
            (args.output/'mismatch.json').write_text(json.dumps(dict(index=index,expected=old,actual=r),indent=2))
            raise ValueError('accelerated optimizer trajectory differs at '+str(index))
        history.append(r)
        state=dict(cover=c,history=history,planning_s=time.perf_counter()-started,
                   checked_states=len(history),status='planning' if r['move'] else 'stationary')
        temp=args.output/'checkpoint.json.tmp'
        temp.write_text(json.dumps(state));temp.replace(args.output/'checkpoint.json')
        if index%100==0 or r['move'] is None:
            print(json.dumps({k:v for k,v in state.items() if k not in ('cover','history')}),flush=True)

    final,history=minimize_leximax(flows,cover,net,on_step=save,native_bound=args.native_bound,critical_pruning=True)
    if len(history)!=len(reference['history']) or final!=tuple(tuple(r) for r in reference['cover']):
        raise ValueError('final cover or iteration count differs')
    result=dict(status='verified',all_scores_and_moves_identical=True,final_cover_identical=True,
                states_checked=len(history),elapsed_s=time.perf_counter()-started,
                original_dependency_evaluations=sum(r['dependency_evaluations'] for r in reference['history']),
                accelerated_dependency_evaluations=sum(r['dependency_evaluations'] for r in history),
                critical_pruned=sum(r['critical_pruned'] for r in history),
                new_ns3_runs=0,note='Exact trajectory replay, not an independent communication measurement.')
    (args.output/'verification.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result),flush=True)


if __name__=='__main__':main()
