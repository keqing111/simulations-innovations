"""Isolated whole-message four-slot planning API; no simulator mutations."""
import time

from .coordinated import construct
from .window_order import improve


def plan(messages, network, *, slots=4):
    """Build complete matchings and refine their C-position resource overlap.

    Currently requires regular nonzero demand support, as documented by
    coordinated.construct. The caller must use the same slot count in replay.
    Returns a normal resource_order.model.Plan and separate planner diagnostics.
    """
    if type(slots) is not int or slots<1:raise ValueError('positive integer slots required')
    start=time.perf_counter()
    initial,matching=construct(messages,ranks=network.gpu_count)
    matched=time.perf_counter()
    result,reordering=improve(initial,network,slots=slots)
    finished=time.perf_counter()
    return result,dict(slots=slots,matching=matching,reordering=reordering,
        matching_s=matched-start,reordering_s=finished-matched,total_s=finished-start,
        execution='whole messages; pooled send/receive slots; no global barrier')
