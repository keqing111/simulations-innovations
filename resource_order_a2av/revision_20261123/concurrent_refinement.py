"""Experimental two-phase search with D_C instead of D_1; frozen code untouched.

All candidate enumeration, scalar resource costs, quantization and tie rules
are inherited from the original implementation. Only the endpoint recurrence
uses the configured pooled concurrency. This is not a DCQCN model.
"""
import ctypes

from resource_order.cover import proposals,isolated_costs,exchange
from resource_order.refinement import QUANTUM_US,score_key,proxy_from_work
from revision_20261123.multislot_prefix import prefix_evaluator


def minimize(messages,cover,network,*,slots,native_library,on_step=None,phase='refine',costs_override=None):
    if phase not in ('scalar','refine'):
        raise ValueError('phase must be scalar or refine')
    messages=tuple(messages)
    costs=isolated_costs(messages,network) if costs_override is None else costs_override
    if set(costs)!={(f.src,f.dst) for f in messages}:
        raise ValueError('explicit timing costs must cover exactly the demand pairs')
    work={(f.src,f.dst):tuple((e,f.bytes*.008/network.links[e].gbps)
                            for e in network.path(f.src,f.dst)) for f in messages}
    library=ctypes.CDLL(str(native_library))
    history,cache,affected=[],{},None
    while True:
        moves,_=proposals(messages,cover,network,positive_only=False,pairs=affected)
        if affected is not None:
            for pair in affected:cache.pop(pair,None)
        for move in moves:cache.setdefault((move['a'],move['b']),[]).append(move)
        moves=[m for items in cache.values() for m in items]
        moves.sort(key=lambda m:(-round(m['proxy_gain_us'],9),m['a'],m['b'],m['cycle']))
        fast=prefix_evaluator(cover,costs,library,slots=slots)
        try:
            phi=proxy_from_work(cover,work);dependency=fast.original_us
            current=best_key=score_key(phi,dependency)
            objective=best_objective=max(phi,dependency)
            best,best_cover,evaluations=None,None,0
            for move in moves:
                predicted_phi=phi-move['proxy_gain_us']
                cutoff=best_objective-1e-9 if phase=='scalar' else (best_key[0]+1)*QUANTUM_US
                if (predicted_phi>=cutoff if phase=='scalar' else predicted_phi>cutoff):continue
                value=fast(move['a'],move['b'],move['cycle'],cutoff);evaluations+=1
                if value>=cutoff:continue
                if phase=='scalar':
                    changed=exchange(cover,move['a'],move['b'],move['cycle'])
                    candidate=max(proxy_from_work(changed,work),value)
                    if candidate<best_objective-1e-9:
                        best_objective,best,best_cover=candidate,move,changed
                    continue
                if score_key(max(0.,predicted_phi),value)>=best_key:
                    near=abs(predicted_phi/QUANTUM_US-round(predicted_phi/QUANTUM_US)-.5)
                    near=min(near,abs(predicted_phi/QUANTUM_US-round(predicted_phi/QUANTUM_US)+.5))
                    if near>1e-4:continue
                changed=exchange(cover,move['a'],move['b'],move['cycle'])
                key=score_key(proxy_from_work(changed,work),value)
                if key<best_key:best_key,best,best_cover=key,move,changed
            record=dict(iteration=len(history),proxy_us=phi,
                        endpoint_estimate_us=dependency,
                        timing_model='isolated' if costs_override is None else 'trace-calibrated',
                        joint_us=max(phi,dependency),score_key=current,endpoint_slots=slots,
                        objective_us=objective,phase=phase,dependency_evaluations=evaluations,move=best)
            if costs_override is None:record['isolated_multislot_us']=dependency
            if history:
                decreased=(objective<history[-1]['objective_us']-1e-9 if phase=='scalar'
                           else current<tuple(history[-1]['score_key']))
                if not decreased:raise ArithmeticError('accepted exchange failed to decrease multi-slot score')
            history.append(record)
            if on_step:on_step(cover,record)
            if best is None:return cover,history
            cover=best_cover
            affected={(min(a,b),max(a,b)) for a in (best['a'],best['b']) for b in range(len(cover)) if a!=b}
        finally:
            fast.close()
