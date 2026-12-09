"""Test-only prefix reuse in the unmodified joint optimizer.

Full trajectory replay requires a completed frozen supplement condition. The
single-iteration diagnostic can snapshot a live state or read an archived one.
Does not run ns-3 or replace production experiment timings.
"""
import argparse
import ctypes
import hashlib
import json
from pathlib import Path
import signal
import struct
import time
from unittest.mock import patch

from resource_order import cover
from resource_order.benchmark import network_for
from resource_order.model import Message
from resource_order.prefix_bound import prefix_evaluator


def check_iteration(flows,state,network,manifest,output):
    """Paired timings on one frozen state, not an optimizer restart."""
    costs=cover.isolated_costs(flows,network)
    rows=tuple(tuple(r) for r in state['cover'])
    moves,info=cover.proposals(flows,rows,network,positive_only=False)
    objective=max(info['proxy_us'],cover.dependency_bound(rows,costs))
    lib_full=Path('build/dependency_partial.so').resolve()
    if hashlib.sha256(lib_full.read_bytes()).hexdigest()!=manifest['joint_native_sha256']:
        raise ValueError('full evaluator differs from study')
    libraries={'full':ctypes.CDLL(str(lib_full)),
               'prefix':ctypes.CDLL(str(Path('build/dependency_prefix.so').resolve()))}
    factories={'full':cover.native_evaluator,'prefix':prefix_evaluator}
    records=[];reference=None
    for repeat in range(3):
        for mode in (('full','prefix') if repeat%2==0 else ('prefix','full')):
            began=time.perf_counter();evaluator=factories[mode](rows,costs,libraries[mode])
            setup=time.perf_counter()-began;began=time.perf_counter();cpu=time.process_time()
            best=objective;chosen=None;count=0;transcript=hashlib.sha256()
            try:
                for move in moves:
                    phi=info['proxy_us']-move['proxy_gain_us']
                    if phi>=best-1e-9:continue
                    cutoff=best-1e-9
                    value=evaluator(move['a'],move['b'],move['cycle'],cutoff)
                    transcript.update(struct.pack('!dd',cutoff,value));count+=1
                    candidate=max(phi,value)
                    if candidate<best-1e-9:best=candidate;chosen=move
                elapsed=time.perf_counter()-began;cpu_elapsed=time.process_time()-cpu
            finally:
                if hasattr(evaluator,'close'):evaluator.close()
            outcome=(best,chosen,count,transcript.hexdigest())
            if reference is None:reference=outcome
            if outcome!=reference:raise AssertionError('candidate evaluation sequence differs')
            if json.loads(json.dumps(chosen))!=state['history'][-1]['move']:
                raise AssertionError('choice differs from checkpoint decision')
            records.append(dict(mode=mode,repeat=repeat,setup_wall_s=setup,
                evaluation_wall_s=elapsed,evaluation_process_cpu_s=cpu_elapsed,
                calls=count,transcript_sha256=transcript.hexdigest()))
    result=dict(status='verified',objective_us=objective,selected_objective_us=reference[0],
        selected_move=reference[1],candidates=len(moves),evaluated=reference[2],measurements=records,
        scope='One captured iteration, all candidates and cutoff return values checked. Three alternating paired repetitions; not a full planning speedup or new communication result.')
    (output/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--study',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--iteration-only',action='store_true',help='Snapshot and compare one current iteration instead of replaying a complete trajectory')
    parser.add_argument('--checkpoint',type=Path,help='For iteration-only, replay an archived checkpoint instead of the live study checkpoint')
    args=parser.parse_args()
    if args.checkpoint and not args.iteration_only:parser.error('--checkpoint requires --iteration-only')
    if args.output.exists():parser.error('fresh output required')
    digest=lambda data:hashlib.sha256(data).hexdigest()
    expected_bytes=(args.checkpoint or args.study/'cover-joint-planning.json').read_bytes()
    expected=json.loads(expected_bytes)
    if not args.iteration_only and expected['status']!='stationary':parser.error('reference must be stationary')
    manifest=json.loads((args.study/'manifest.json').read_text())
    input_bytes=(args.study/'input.json').read_bytes()
    flows=tuple(Message(**f) for f in json.loads(input_bytes)['messages'])
    sources={}
    for name in ('cover.py','prefix_bound.py','model.py','topology.py','benchmark.py'):
        value=digest((Path('resource_order')/name).read_bytes())
        if value!=manifest['source_sha256'][name]:raise ValueError('reference source changed: '+name)
        sources[name]=value
    library=Path('build/dependency_prefix.so').resolve()
    if digest(library.read_bytes())!=manifest['native_sha256']:raise ValueError('prefix library differs')
    network=network_for('tree','128','heterogeneous')
    initial=cover.initial_cover(expected['rank_order'])
    args.output.mkdir(parents=True)
    def timeout(*_):raise TimeoutError('joint replay hard timeout; no retry')
    signal.signal(signal.SIGALRM,timeout);signal.alarm(180)
    if args.iteration_only:
        (args.output/'checkpoint.json').write_bytes(expected_bytes)
        (args.output/'input.json').write_bytes(input_bytes)
        (args.output/'provenance.json').write_text(json.dumps(dict(
            checkpoint_sha256=digest(expected_bytes),input_sha256=digest(input_bytes),
            source_sha256=sources,prefix_library_sha256=digest(library.read_bytes()),
            study=str(args.study.resolve())),indent=2)+'\n')
        try:check_iteration(flows,expected,network,manifest,args.output)
        finally:signal.alarm(0)
        return
    active=[];checked=0;calls=0
    def factory(state,costs,lib):
        if active:active.pop().close()
        evaluator=prefix_evaluator(state,costs,lib);active.append(evaluator)
        def evaluate(*values):
            nonlocal calls
            calls+=1
            return evaluator(*values)
        return evaluate
    def step(state,record):
        nonlocal checked
        normalized=json.loads(json.dumps(record))
        if checked>=len(expected['history']) or normalized!=expected['history'][checked]:
            raise AssertionError('trajectory differs at '+str(checked))
        checked+=1
        if checked%25==0:print(json.dumps(dict(checked_steps=checked)),flush=True)
    start=time.perf_counter();cpu=time.process_time()
    try:
        with patch.object(cover,'native_evaluator',factory):
            final,history=cover.minimize_joint(flows,initial,network,on_step=step,
                cache_pairs=True,native_bound=library)
        elapsed=time.perf_counter()-start;cpu_elapsed=time.process_time()-cpu
        if json.loads(json.dumps(final))!=expected['cover'] or len(history)!=len(expected['history']):
            raise AssertionError('final cover or history length differs')
        result=dict(status='verified',checked_steps=checked,dependency_calls=calls,
            complete_history_equal=True,final_cover_equal=True,
            prefix_wall_s=elapsed,prefix_process_cpu_s=cpu_elapsed,
            historical_reference_wall_s=expected['planning_s'],
            expected_sha256=digest(expected_bytes),input_sha256=digest(input_bytes),
            prefix_library_sha256=digest(library.read_bytes()),source_sha256=sources,
            scope='Test-only evaluator substitution. Same search, scores, cutoffs and stopping rule. Shared-host wall times are not a controlled speedup measurement. No new communication result or frozen-study change.')
        (args.output/'result.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps(result,indent=2))
    except Exception as exc:
        (args.output/'failure.json').write_text(json.dumps(dict(error=repr(exc),checked_steps=checked),indent=2)+'\n')
        raise
    finally:
        if active:active.pop().close()
        signal.alarm(0)


if __name__=='__main__':main()
