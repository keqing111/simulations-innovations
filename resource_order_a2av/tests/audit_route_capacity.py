"""Read-only route-diversity capacity audit, not a packet simulation or planner.

The uniform fractional allocation is a diagnostic relaxation: it may split a
message. Equality with a cut lower bound certifies only its capacity optimum.
No completion-time speedup or unsplittable routing guarantee follows.
"""
import argparse
from collections import Counter, defaultdict, deque
from fractions import Fraction
import hashlib
import json
from math import lcm
from pathlib import Path

from resource_order.benchmark import network_for
from resource_order.model import Message


def shortest_paths(net, src, dst, limit=16):
    """Enumerate all shortest-hop paths; fail instead of silently truncating."""
    distance={dst:0};queue=deque([dst])
    while queue:
        u=queue.popleft()
        for v in net.adjacency[u]:
            if v not in distance:distance[v]=distance[u]+1;queue.append(v)
    paths=[]
    def walk(u, prefix):
        if u==dst:
            paths.append(tuple(prefix))
            if len(paths)>limit:raise ValueError('path catalog exceeds explicit audit limit')
            return
        for v in sorted(net.adjacency[u]):
            if distance[v]==distance[u]-1:walk(v,prefix+[(u,v)])
    walk(src,[])
    return tuple(paths)


def audit(messages, net, cuts=()):
    """Exact byte/capacity arithmetic over paths and supplied directed cuts."""
    catalogs={(f.src,f.dst):shortest_paths(net,f.src,f.dst) for f in messages}
    denominator=lcm(*(len(p) for p in catalogs.values()))
    current=defaultdict(int);fractional=defaultdict(int);unavoidable=defaultdict(int)
    counts=Counter()
    for f in messages:
        paths=catalogs[f.src,f.dst];counts[len(paths)]+=1
        fixed=net.path(f.src,f.dst)
        if fixed not in paths:raise ValueError('current route not among shortest candidates')
        for e in fixed:current[e]+=f.bytes
        for e in set.intersection(*(set(p) for p in paths)):unavoidable[e]+=f.bytes
        for p in paths:
            for e in p:fractional[e]+=f.bytes*(denominator//len(paths))
    def service(amount, e, divisor=1):
        return Fraction(amount,divisor)/(125*Fraction(str(net.links[e].gbps)))
    def maximum(load,divisor=1):
        if not load:return Fraction(0),None
        e=max(load,key=lambda e:(service(load[e],e,divisor),e))
        return service(load[e],e,divisor),e
    fixed, fixed_edge=maximum(current)
    split, split_edge=maximum(fractional,denominator)
    lower, witness=maximum(unavoidable)
    witness={'kind':'unavoidable_edge','edge':witness}
    cut_records=[]
    for label, subset in cuts:
        for direction, nodes in [('out',set(subset)),('in',set(net.adjacency)-set(subset))]:
            capacity=sum((Fraction(str(link.gbps)) for (a,b),link in net.links.items()
                          if a in nodes and b not in nodes),Fraction(0))
            payload=sum(f.bytes for f in messages if f.src in nodes and f.dst not in nodes)
            value=Fraction(payload)/(125*capacity) if capacity else Fraction(0)
            if payload and not capacity:raise ValueError('positive demand across disconnected cut')
            cut_records.append(dict(label=label,direction=direction,bytes=payload,
                                    gbps=str(capacity),work_us=str(value)))
            if value>lower:
                lower=value;witness=dict(kind='cut',label=label,direction=direction)
    if lower>min(fixed,split):raise ValueError('feasible route loads below necessary capacity bound')
    return dict(messages=len(messages),payload_bytes=sum(f.bytes for f in messages),
                path_counts=dict(sorted(counts.items())),current_us=float(fixed),
                current_exact=str(fixed),current_critical_edge=fixed_edge,
                fractional_us=float(split),fractional_exact=str(split),
                fractional_critical_edge=split_edge,lower_us=float(lower),lower_exact=str(lower),
                lower_witness=witness,fractional_optimal=split==lower,
                possible_capacity_reduction_pct=float(100*(1-lower/fixed)) if fixed else 0,
                cuts=cut_records)


def hierarchy_cuts(n=128, gpus_per_server=8, servers_per_rack=4):
    servers=n//gpus_per_server;tor=n+servers
    cuts=[]
    for s in range(servers):
        cuts.append((f'server-{s}',set(range(s*gpus_per_server,(s+1)*gpus_per_server))|{n+s}))
    for r in range(servers//servers_per_rack):
        first=r*servers_per_rack;last=first+servers_per_rack
        nodes=set(range(first*gpus_per_server,last*gpus_per_server))|set(range(n+first,n+last))|{tor+r}
        cuts.append((f'rack-{r}',nodes))
    return cuts


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():parser.error('choose a new output directory')
    protocol=json.loads(Path('results/tree-leximax-heldout-protocol-01.json').read_text())
    seeds=[31,47,59]+protocol['held_out_seeds'];rows=[]
    for seed in seeds:
        run=(Path('results/tree-leximax128-4m-01') if seed==31 else
             Path(f'results/tree-leximax128-s{seed}-4m-01') if seed in (47,59) else
             Path(f'results/tree-heldout{seed}-4m-leximax-01'))
        source=run/'final/plan.json';data=json.loads(source.read_text())
        flows=[Message(**f) for f in data['messages']]
        for fabric in ('tree','leaf-spine'):
            result=audit(flows,network_for(fabric,'128','heterogeneous'),hierarchy_cuts())
            result.update(seed=seed,topology=fabric,source=str(source),
                          input_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            rows.append(result)
            print(seed,fabric,result['possible_capacity_reduction_pct'],flush=True)
    args.output.mkdir(parents=True)
    (args.output/'audit.json').write_text(json.dumps(rows,indent=2)+'\n')
    lines=['# 现有拓扑的多路径容量空间（不含网络仿真）','',
           '复用3个开发与5个冻结验证需求，128 GPU、4 MiB/卡、Zipf1.2；不根据结果挑选输入。',
           '两种拓扑均按原配置重建；这里只复用流量，不复用或预测另一个拓扑的完成时间。',
           '当前路由为项目固定最短跳选择，不等于按五元组散列的ECMP。候选为全部最短跳路径。',
           '下界取不可避链路及服务器/机架有向割容量；均分允许一条消息走多路径，是诊断松弛而非整流算法。','',
           '| 种子 | 拓扑 | 当前最重链路/μs | 容量下界/μs | 均分路径/μs | 均分达到下界 | 容量工作量最多可降 |',
           '|---|---|---:|---:|---:|---|---:|']
    for r in rows:
        lines.append(f"| {r['seed']} | {r['topology']} | {r['current_us']:.3f} | {r['lower_us']:.3f} | "
                     f"{r['fractional_us']:.3f} | {r['fractional_optimal']} | {r['possible_capacity_reduction_pct']:.3f}% |")
    lines += ['', '若均分工作量等于下界，则精确证明该候选路径集合的可分流容量目标最优；不证明整消息可达到。',
              '最后一列只是相对当前路由的容量工作量降幅上界，不是实际完成时间收益或其上界。',
              '即便容量工作量无法下降，路径仍可能改变瞬时争用、传播及端点等待；反过来，容量下降也不保证真实加速。',
              '本诊断未修改后端或运行多路径ns-3，不构成多路径算法的性能结果。']
    (args.output/'REPORT.md').write_text('\n'.join(lines)+'\n')


if __name__=='__main__':main()
