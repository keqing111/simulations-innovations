"""Queue-slot-aware LPT, with resource tie-breaking and no runtime barrier.

The key is monotone as queue counts and resource loads grow. Lazy heap
revalidation therefore implements the exact greedy minimum without rescanning
every pending message after every choice. This is not a timing simulator.
"""
from collections import defaultdict
import heapq

from resource_order.model import Plan


def construct(messages, network, *, slots=4, resource_aware=True, lazy=True):
    if type(slots) is not int or slots<1:raise ValueError('positive integer slots required')
    messages=tuple(messages)
    Plan.from_order(messages,[f.id for f in messages])
    work={f.id:tuple((e,f.bytes*.008/network.links[e].gbps)
                     for e in network.path(f.src,f.dst)) for f in messages}
    send,receive=defaultdict(int),defaultdict(int)
    loads,peaks={},{}
    pending={f.id:f for f in messages}
    evaluations=0
    def key(f):
        nonlocal evaluations
        evaluations+=1
        band=max(send[f.src]//slots,receive[f.dst]//slots)
        row=loads.get(band,{})
        if resource_aware:
            peak=max(peaks.get(band,0.),max((row.get(e,0.)+w for e,w in work[f.id]),default=0.))
            increment=sum(2*row.get(e,0.)*w+w*w for e,w in work[f.id])
            score=(round(peak,9),round(increment,9))
        else:score=()
        return (band,-f.bytes,*score,f.src,f.dst,f.id)
    heap=[(key(f),f.id) for f in messages] if lazy else []
    heapq.heapify(heap)
    order,bands=[],{}
    while pending:
        if lazy:
            while True:
                old,ident=heapq.heappop(heap)
                chosen=pending[ident];current=key(chosen)
                if current<old:raise AssertionError('key must be monotone')
                if current==old:break
                heapq.heappush(heap,(current,ident))
        else:chosen=min(pending.values(),key=key)
        band=max(send[chosen.src]//slots,receive[chosen.dst]//slots)
        row=loads.setdefault(band,{})
        for e,w in work[chosen.id]:
            row[e]=row.get(e,0.)+w
            peaks[band]=max(peaks.get(band,0.),row[e])
        send[chosen.src]+=1;receive[chosen.dst]+=1
        order.append(chosen.id);bands[chosen.id]=band
        del pending[chosen.id]
    return Plan.from_order(messages,order),dict(slots=slots,resource_aware=resource_aware,
        key_evaluations=evaluations,lazy_heap=lazy,bands=bands,band_peak_us=peaks,
        priority='queue band, descending bytes, resource peak, squared increment, endpoints, ID',
        interpretation='ordinal queue proxy; no additional runtime gating or barrier')
