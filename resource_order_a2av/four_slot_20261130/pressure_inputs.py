"""Mix independent and common destination popularity, preserving row bytes."""
from resource_order.experiments import demand
from resource_order.model import Message


def mixed_popularity(n, bytes_per_rank, *, seed, shared_percent):
    if type(shared_percent) is not int or not 0 <= shared_percent <= 100:
        raise ValueError('shared_percent must be an integer in [0,100]')
    independent={(f.src,f.dst):f.bytes for f in demand(n,bytes_per_rank,'zipf',seed)}
    shared={(f.src,f.dst):f.bytes for f in demand(n,bytes_per_rank,'zipf-shared',seed)}
    flows=[]
    for src in range(n):
        dsts=[j for j in range(n) if j!=src]
        numerators=[(100-shared_percent)*independent[src,j]+shared_percent*shared[src,j] for j in dsts]
        sizes=[v//100 for v in numerators]
        for i in sorted(range(len(dsts)),key=lambda i:(-(numerators[i]%100),dsts[i]))[:bytes_per_rank-sum(sizes)]:
            sizes[i]+=1
        for dst,size in zip(dsts,sizes):flows.append(Message(src*n+dst,src,dst,size))
    return tuple(flows)
