"""Length-preserving queue-band construction; no simulation feedback.

Bands approximate concurrency using queue ordinals, not predicted timestamps.
They never become barriers or additional runtime admission constraints.
"""
from collections import defaultdict

from resource_order.model import Plan


def construct(messages, network, *, slots=4, resource_aware=True):
    if type(slots) is not int or slots < 1:
        raise ValueError('positive integer slots required')
    messages = tuple(messages)
    Plan.from_order(messages, [f.id for f in messages])
    tiers = defaultdict(list)
    work = {}
    for f in messages:
        tiers[f.bytes].append(f)
        work[f.id] = tuple((e, f.bytes*.008/network.links[e].gbps)
                           for e in network.path(f.src, f.dst))
    send, receive = defaultdict(int), defaultdict(int)
    loads, peaks = {}, {}
    order, bands = [], {}
    for size in sorted(tiers, reverse=True):
        pending = {f.id: f for f in tiers[size]}
        while pending:
            def key(f):
                band = max(send[f.src]//slots, receive[f.dst]//slots)
                row = loads.get(band, {})
                if resource_aware:
                    peak = max(peaks.get(band, 0.),
                               max((row.get(e, 0.)+w for e,w in work[f.id]), default=0.))
                    increment = sum(2*row.get(e, 0.)*w+w*w for e,w in work[f.id])
                    score = (round(peak, 9), round(increment, 9))
                else:
                    score = ()
                return (band, *score, f.src, f.dst, f.id)
            chosen = min(pending.values(), key=key)
            band = max(send[chosen.src]//slots, receive[chosen.dst]//slots)
            row = loads.setdefault(band, {})
            for e,w in work[chosen.id]:
                row[e] = row.get(e, 0.)+w
                peaks[band] = max(peaks.get(band, 0.), row[e])
            send[chosen.src] += 1
            receive[chosen.dst] += 1
            bands[chosen.id] = band
            order.append(chosen.id)
            del pending[chosen.id]
    return Plan.from_order(messages, order), dict(
        slots=slots, resource_aware=resource_aware, bands=bands,
        band_peak_us=peaks, message_size_tiers=len(tiers),
        interpretation='queue ordinal proxy only; runtime is asynchronous FIFO')
