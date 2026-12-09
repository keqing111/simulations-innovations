"""Demand-only perturbations: preserve endpoints, positivity and row totals."""
from collections import defaultdict
from fractions import Fraction
import random

from resource_order.model import Message


def perturb_sizes(messages, *, seed, amplitude_ppm=10000):
    """Independent +/-1% multiplicative jitter by default, then exact row balance.

    This intentionally tests dependence on exact ties in synthetic demands.
    It is not a claim about measured MoE traffic. Integer rational arithmetic
    and largest remainders make normalization deterministic and byte-exact.
    """
    if type(amplitude_ppm) is not int or not 0 <= amplitude_ppm < 1000000:
        raise ValueError('amplitude_ppm must be in [0,1000000)')
    messages=tuple(messages)
    if amplitude_ppm == 0:return messages
    rng=random.Random(seed)
    rows=defaultdict(list)
    for f in messages:rows[f.src].append(f)
    sizes={}
    for src,items in sorted(rows.items()):
        items=sorted(items,key=lambda f:(f.dst,f.id))
        total=sum(f.bytes for f in items)
        weights=[f.bytes*(1000000+rng.randint(-amplitude_ppm,amplitude_ppm)) for f in items]
        mass=sum(weights)
        raw=[Fraction((total-len(items))*w,mass) for w in weights]
        values=[1+int(v) for v in raw]
        indices=sorted(range(len(items)),key=lambda i:(-(raw[i]-int(raw[i])),items[i].id))
        for i in indices[:total-sum(values)]:values[i]+=1
        for f,value in zip(items,values):sizes[f.id]=value
    return tuple(Message(f.id,f.src,f.dst,sizes[f.id]) for f in messages)
