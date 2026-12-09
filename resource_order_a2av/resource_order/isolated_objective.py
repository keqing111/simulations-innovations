"""Classical sum-of-group-maxima objective on the same whole-cycle neighborhood.

This is an objective control, NOT the biplanar AMECP approximation algorithm.
Each edge's weight is isolated credit propagation + payload propagation +
serialization, quantized to 1 ps. No sharing or cross-group endpoint recurrence.
Groups are a planning representation only: the common runtime remains async.
"""
from .cover import alternating_cycles, exchange, isolated_costs
from .refinement import QUANTUM_US


def weights_for(messages, network):
    return {edge: round(sum(cost)/QUANTUM_US)
            for edge, cost in isolated_costs(messages, network).items()}


def objective(cover, weights):
    return sum(max((weights.get((s,d),0) for s,d in enumerate(row)),default=0)
               for row in cover)


def pair_best(cover, weights, a, b):
    first,second=cover[a],cover[b]
    wa=[weights.get((s,d),0) for s,d in enumerate(first)]
    wb=[weights.get((s,d),0) for s,d in enumerate(second)]
    old=max(wa,default=0)+max(wb,default=0)
    best=None
    for cycle in alternating_cycles(first,second):
        if len(cycle)<2:continue
        chosen=set(cycle)
        new=(max((wb[s] if s in chosen else wa[s] for s in range(len(first))),default=0)
             +max((wa[s] if s in chosen else wb[s] for s in range(len(first))),default=0))
        gain=old-new
        candidate=(-gain,a,b,cycle)
        if gain>0 and (best is None or candidate<best):best=candidate
    return best


def minimize_isolated(messages, cover, network, *, on_step=None, cache_pairs=True):
    """Exact steepest descent of the integer objective to one-cycle stationarity.

    Cached pair gains are invalidated whenever either of their two groups changes.
    No iteration budget and no network simulation are used in candidate choice.
    """
    weights=weights_for(messages,network)
    cover=tuple(tuple(r) for r in cover)
    pairs={(a,b) for a in range(len(cover)) for b in range(a+1,len(cover))}
    affected=pairs; cache={}; history=[]
    while True:
        for a,b in sorted(affected if cache_pairs else pairs):
            cache[a,b]=pair_best(cover,weights,a,b)
        best=min((x for x in cache.values() if x is not None),default=None)
        score=objective(cover,weights)
        move=None if best is None else dict(a=best[1],b=best[2],cycle=best[3],gain_ps=-best[0])
        record=dict(iteration=len(history),objective_ps=score,objective_us=score*QUANTUM_US,move=move)
        if history and score!=history[-1]['objective_ps']-history[-1]['move']['gain_ps']:
            raise ArithmeticError('cached move differs from recomputed objective')
        history.append(record)
        if on_step is not None:on_step(cover,record)
        if best is None:return cover,history
        _,a,b,cycle=best
        cover=exchange(cover,a,b,cycle)
        affected={(min(i,j),max(i,j)) for i in (a,b) for j in range(len(cover)) if i!=j}
