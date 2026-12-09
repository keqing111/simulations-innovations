"""Experimental multi-slot reordering of frozen Resource-Order groups.

Minimize the maximum resource waiting-work area, not packet completion time.
Whole groups are reordered only: group membership, message sizes, total bytes,
and the first-phase synchronous resource proxy Phi remain unchanged. Runtime
still follows endpoint FIFOs without global barriers. No ns-3 result is used.
This is a candidate refinement, NOT the submitted or validated final method.
"""
from itertools import chain

from .concurrent_predict import prepare_isolated_profile
from .cover import cover_plan
from .refinement import resource_proxy


def minimize_exposure(messages, cover, network, *, slots, rank_order=None, on_step=None, native_library=None):
    """Best admissible adjacent-group swap until local stationarity.

    E_C = max_e sum_f (bytes_f/B_e)*start_f(C), in microseconds squared.
    At equal E_C, prefer smaller isolated multi-slot completion D_C. Quantize
    each in its own units to 1e-6 to avoid floating noise; do not add the units.
    Guard D_C by max(Phi_initial,D_C_initial). Phi itself is invariant because
    only complete groups change position. This is a proxy guard, not a promise
    that ns-3 cannot regress. Equal candidate scores choose the earliest index.

    F messages, total routed incidences H, K groups and C slots: preprocessing
    O(H); each candidate O(F log C + H); each full scan O(K*(F log C + H)).
    No fixed scan count; strict lexicographic descent on finitely many group
    orders terminates. Only the adjacent-swap neighborhood is certified.
    """
    messages = tuple(messages)
    cover = tuple(tuple(row) for row in cover)
    ranks = tuple(range(network.gpu_count)) if rank_order is None else tuple(rank_order)
    if sorted(ranks) != list(range(network.gpu_count)):
        raise ValueError('invalid rank order')
    # Existing encoder checks that all messages occur exactly once.
    original = cover_plan(messages, cover, ranks)
    lookup = {(f.src, f.dst): f.id for f in messages}
    groups = [tuple(lookup[s, row[s]] for s in ranks if (s, row[s]) in lookup) for row in cover]
    profile = prepare_isolated_profile(messages, network, slots=slots, keep_events=False,
                                       native_library=native_library)
    phi = resource_proxy(messages, cover, network)
    initial = profile(original.order)
    guard = round(max(phi, initial['predicted_ns'] / 1000), 6)
    positions = list(range(len(groups)))
    history = []

    def score(p):
        return round(p['exposure_us2'], 6), round(p['predicted_ns'] / 1000, 6)

    def evaluate(order):
        return profile(chain.from_iterable(groups[g] for g in order))

    current_profile = initial
    while True:
        current = best_key = score(current_profile)
        best = None
        best_profile = None
        for i in range(len(positions) - 1):
            candidate = positions.copy()
            candidate[i], candidate[i+1] = candidate[i+1], candidate[i]
            p = evaluate(candidate)
            key = score(p)
            if key[1] <= guard and key < best_key:
                best, best_key, best_profile = i, key, p
        record = dict(iteration=len(history), exposure_us2=current[0], dependency_us=current[1],
                      dependency_guard_us=guard, invariant_phi_us=phi,
                      candidate_evaluations=max(0, len(positions)-1), adjacent_swap=best)
        if history:
            previous = history[-1]
            if not current < (previous['exposure_us2'], previous['dependency_us']):
                raise ArithmeticError('nondecreasing accepted refinement')
        history.append(record)
        result = tuple(cover[g] for g in positions)
        if on_step:
            on_step(result, record)
        if best is None:
            return result, history
        positions[best], positions[best+1] = positions[best+1], positions[best]
        current_profile = best_profile
