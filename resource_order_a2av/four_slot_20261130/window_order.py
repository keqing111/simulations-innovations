"""Reorder complete whole-message matchings using a C-position resource proxy.

No times, barriers, quotas or additional flow fragments are exported. Zero
padding is only used in the score's windows, not in the traffic matrix.
"""
import numpy as np
from resource_order.model import Plan


def windows(loads, width):
    loads=np.asarray(loads,dtype=float)
    if type(width) is not int or width<1:raise ValueError('positive integer width required')
    if loads.ndim!=2 or not np.isfinite(loads).all() or (loads<0).any():
        raise ValueError('nonnegative finite K by E loads required')
    k,e=loads.shape
    if not k:return np.zeros((0,e))
    sums=np.zeros((k+width-1,e))
    for i,row in enumerate(loads):sums[i:i+width]+=row
    return sums


def cost(loads,width):
    sums=windows(loads,width)
    return float(sums.max(axis=1).sum()/width) if sums.size else 0.


def optimize_loads(loads,width):
    """Strict first-improvement adjacent swaps, until a full pass accepts none.

    Swapping positions i and i+1 changes exactly window rows i and i+width.
    All other windows contain either both matching positions or neither.
    """
    loads=np.asarray(loads,dtype=float)
    sums=windows(loads,width);k=len(loads);order=list(range(k))
    initial=cost(loads,width);accepted=[];passes=0
    if k<2 or not sums.shape[1]:return order,dict(initial_cost_us=initial,final_cost_us=initial,passes=0,swaps=[])
    while True:
        changed=False
        indices=range(k-1) if passes%2==0 else range(k-2,-1,-1)
        for i in indices:
            left,right=i,i+width
            delta=loads[order[i+1]]-loads[order[i]]
            a,b=sums[left]+delta,sums[right]-delta
            old=float(max(sums[left])+max(sums[right]));new=float(max(a)+max(b))
            tolerance=1e-9+1e-12*max(1.,abs(old),abs(new))
            if new<old-tolerance:
                sums[left]=a;sums[right]=b
                order[i],order[i+1]=order[i+1],order[i]
                accepted.append(dict(position=i,decrease_us=(old-new)/width))
                changed=True
        passes+=1
        if not changed:break
    final=cost(loads[order],width)
    incremental=float(sums.max(axis=1).sum()/width)
    if abs(final-incremental)>1e-7*max(1.,abs(final)):raise ArithmeticError('incremental score drift')
    if final>initial+1e-8:raise ArithmeticError('score worsened')
    return order,dict(initial_cost_us=initial,final_cost_us=final,passes=passes,swaps=accepted)


def improve(plan,network,*,slots=4):
    plan=Plan.from_order(plan.messages,plan.order)
    n=network.gpu_count
    if len(plan.order)%n:raise ValueError('complete matchings required')
    by_id={f.id:f for f in plan.messages}
    groups=[plan.order[i:i+n] for i in range(0,len(plan.order),n)]
    edges=sorted(network.links);columns={e:i for i,e in enumerate(edges)}
    loads=np.zeros((len(groups),len(edges)))
    for k,group in enumerate(groups):
        fs=[by_id[i] for i in group]
        if {f.src for f in fs}!=set(range(n)) or {f.dst for f in fs}!=set(range(n)):
            raise ValueError('not a sequence of complete matchings')
        for f in fs:
            for e in network.path(f.src,f.dst):loads[k,columns[e]]+=f.bytes*.008/network.links[e].gbps
    order,info=optimize_loads(loads,slots)
    result=Plan.from_order(plan.messages,[i for k in order for i in groups[k]])
    info.update(slots=slots,matching_order=order,matchings=len(groups),resources=len(edges),
                capacity_bound_us=float(loads.sum(axis=0).max()) if loads.size else 0.,
                interpretation='resource overlap score only; not predicted ns-3 completion time',
                export='unchanged whole messages and matching groups; FIFO order only')
    return result,info
