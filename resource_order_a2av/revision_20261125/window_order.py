"""Long-service-first, resource-interleaved whole-message queue construction.

Windows are OFFLINE admission approximations, not barriers or transmitted
chunks. Endpoint capacities can exceed one. No complete matching is required.
Dyadic isolated-service classes prevent short messages from postponing all
large ones; all decisions use only the demand, topology and slot configuration.
"""
from collections import defaultdict
import math

from resource_order.model import Plan


def construct(messages,network,*,remote_slots=4,local_slots=2,shared=True):
    messages=tuple(messages)
    Plan.from_order(messages,[f.id for f in messages])
    for capacity in (remote_slots,local_slots):
        if type(capacity) is not int or capacity<1:raise ValueError('positive integer slots required')
    if not messages:return Plan.from_order([],[]),dict(windows=[],classes=0)
    by_id={f.id:f for f in messages}
    paths={f.id:network.path(f.src,f.dst) for f in messages}
    service={f.id:network.delay_us(f.src,f.dst)+
             f.bytes*.008/min(network.links[e].gbps for e in paths[f.id]) for f in messages}
    work={f.id:tuple((e,f.bytes*.008/network.links[e].gbps) for e in paths[f.id]) for f in messages}
    top=max(service.values());classes=defaultdict(list)
    for f in messages:
        level=max(0,math.floor(math.log2(top/service[f.id])))
        classes[level].append(f.id)
    pools={f.id:('local' if f.src//network.gpus_per_server==f.dst//network.gpus_per_server
                else 'remote') for f in messages}
    capacities=dict(local=local_slots,remote=remote_slots)
    order=[];windows=[]
    for level in sorted(classes):
        pending=set(classes[level])
        while pending:
            send=defaultdict(int);receive=defaultdict(int);loads=defaultdict(float)
            selected=[];peak=0.
            while True:
                eligible=[i for i in pending if
                    send[by_id[i].src,pools[i]]<capacities[pools[i]] and
                    receive[by_id[i].dst,pools[i]]<capacities[pools[i]]]
                if not eligible:break
                if not selected or not shared:
                    chosen=min(eligible,key=lambda i:(-service[i],by_id[i].src,by_id[i].dst,i))
                else:
                    def key(i):
                        # Time-valued max resource work, followed by marginal
                        # squared work to distinguish equal-peak alternatives.
                        largest=max(peak,max(loads[e]+w for e,w in work[i]))
                        increment=sum(2*loads[e]*w+w*w for e,w in work[i])
                        return (round(largest,9),round(increment,9),-service[i],
                                by_id[i].src,by_id[i].dst,i)
                    chosen=min(eligible,key=key)
                f=by_id[chosen];pool=pools[chosen]
                send[f.src,pool]+=1;receive[f.dst,pool]+=1
                for edge,value in work[chosen]:loads[edge]+=value
                peak=max(loads.values());pending.remove(chosen)
                selected.append(chosen);order.append(chosen)
            if not selected:raise ArithmeticError('construction failed to progress')
            windows.append(dict(service_class=level,messages=selected,peak_work_us=peak,
                                peak_send=max(send.values()),peak_receive=max(receive.values())))
    plan=Plan.from_order(messages,order)
    return plan,dict(windows=windows,classes=len(classes),shared=shared,
                     remote_slots=remote_slots,local_slots=local_slots,
                     execution='FIFO whole messages; no window barrier')
