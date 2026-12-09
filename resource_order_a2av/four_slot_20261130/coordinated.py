"""Maximum-volume whole-message matchings; asynchronous execution stays intact.

Only regular positive demand support is supported here. This is NOT byte BvN:
there is no padding, common quota, splitting, or network-time barrier. Each
chosen pair sends its entire message once. Four runtime slots overlap pairs
from successive matching positions according to the unchanged endpoint DAG.
"""
import numpy as np
from scipy.optimize import linear_sum_assignment

from resource_order.model import Plan


def dependency_depth(plan):
    depth={}
    for i in plan.order:
        depth[i]=1+max(depth.get(plan.send_after[i],0),depth.get(plan.receive_after[i],0))
    return max(depth.values(),default=0)


def construct(messages, *, ranks):
    messages=tuple(messages)
    Plan.from_order(messages,[f.id for f in messages])
    if type(ranks) is not int or ranks<1:raise ValueError('positive integer rank count required')
    if not messages:return Plan.from_order([],[]),dict(matchings=0,dependency_depth=0)
    if any(max(f.src,f.dst)>=ranks for f in messages):raise ValueError('endpoint outside rank count')
    by_pair={(f.src,f.dst):f for f in messages}
    cost=np.full((ranks,ranks),np.inf)
    for f in messages:cost[f.src,f.dst]=-f.bytes
    row_degree=np.isfinite(cost).sum(axis=1);col_degree=np.isfinite(cost).sum(axis=0)
    degree=int(row_degree[0])
    if not (np.all(row_degree==degree) and np.all(col_degree==degree)):
        raise ValueError('regular support required; no implicit padding or partial decomposition')
    order=[];volumes=[]
    for _ in range(degree):
        rows,cols=linear_sum_assignment(cost)
        if len(rows)!=ranks or not np.isfinite(cost[rows,cols]).all():raise ArithmeticError('matching not complete')
        chosen=[by_pair[int(i),int(j)] for i,j in zip(rows,cols)]
        order.extend(f.id for f in chosen)
        volumes.append(sum(f.bytes for f in chosen))
        cost[rows,cols]=np.inf
    if np.isfinite(cost).any():raise ArithmeticError('uncovered message')
    plan=Plan.from_order(messages,order)
    if dependency_depth(plan)!=degree:raise ArithmeticError('unexpected FIFO depth')
    return plan,dict(matchings=degree,dependency_depth=degree,matching_bytes=volumes,
                    execution='whole messages, unchanged pooled-slot event DAG, no global barrier')
