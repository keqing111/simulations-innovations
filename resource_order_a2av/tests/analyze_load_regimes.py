"""Input-only workload diagnostics, independent of algorithm or ns-3 outcomes."""
import argparse
from collections import defaultdict
from dataclasses import asdict
from fractions import Fraction
import hashlib
import json
from pathlib import Path

from resource_order.benchmark import network_for
from resource_order.diagnostics import demand_bounds
from resource_order.experiments import demand
from resource_order.model import Message
from resource_order.supplement import shared_destinations
from resource_order.cover import cover_plan
from resource_order.cover_diagnostics import capacity_certificate


def exact_dependency_certificate(messages,cover,network):
    """Exact rational replay of the ISOLATED dependency proxy, not network time.

    E is a demand-only bound for this receive-credit/ACK contract. Equality
    certifies optimal D in this proxy, not optimal physical communication.
    """
    messages=tuple(messages);cover=tuple(tuple(r) for r in cover)
    cover_plan(messages,cover,range(network.gpu_count))  # validates real-message coverage
    costs={};send_work=defaultdict(Fraction);recv_work=defaultdict(Fraction)
    max_reverse=defaultdict(Fraction)
    for f in messages:
        forward=sum((Fraction(str(network.links[e].delay_us)) for e in network.path(f.src,f.dst)),Fraction())
        reverse=sum((Fraction(str(network.links[e].delay_us)) for e in network.path(f.dst,f.src)),Fraction())
        rate=min(Fraction(str(network.links[e].gbps)) for e in network.path(f.src,f.dst))
        serial=Fraction(f.bytes,125)/rate
        costs[f.src,f.dst]=(forward,reverse,serial)
        send_work[f.src]+=forward+reverse+serial
        recv_work[f.dst]+=forward+reverse+serial
        max_reverse[f.src]=max(max_reverse[f.src],reverse)
    sender=max((w-max_reverse[s] for s,w in send_work.items()),default=Fraction())
    receiver=max(recv_work.values(),default=Fraction());lower=max(sender,receiver)
    send=defaultdict(Fraction);recv=defaultdict(Fraction)
    for row in cover:
        for src,dst in enumerate(row):
            if (src,dst) not in costs:continue
            forward,reverse,serial=costs[src,dst]
            finish=max(send[src],recv[dst]+reverse)+forward+serial
            recv[dst]=finish;send[src]=finish+reverse
    dependency=max(recv.values(),default=Fraction())
    if dependency<lower:raise ArithmeticError('dependency proxy violates endpoint lower bound')
    return dict(dependency_us=float(dependency),endpoint_lower_us=float(lower),
                exact_dependency=str(dependency),exact_endpoint_lower=str(lower),
                exact_gap=str(dependency-lower),proxy_optimal=dependency==lower)


def describe(messages,network):
    send=defaultdict(int);receive=defaultdict(int)
    local=0;intra_rack=0;cross_rack=0
    for f in messages:
        send[f.src]+=f.bytes;receive[f.dst]+=f.bytes
        if f.src//8==f.dst//8:local+=f.bytes
        elif f.src//32==f.dst//32:intra_rack+=f.bytes
        else:cross_rack+=f.bytes
    bounds=demand_bounds(messages,network)
    load=network.work_us(messages);peak=max(load.values(),default=0)
    endpoint=max(bounds['sender_us'],bounds['receiver_us'])
    ratio=max(receive.values())/(sum(receive.values())/network.gpu_count)
    return dict(messages=len(messages),bytes=sum(send.values()),
        min_send_bytes=min(send.values()),max_send_bytes=max(send.values()),
        max_receive_over_mean=ratio,within_server_bytes=local,within_rack_interserver_bytes=intra_rack,
        cross_rack_bytes=cross_rack,bounds=bounds,
        endpoint_over_capacity=endpoint/peak if peak else None,
        peak_resources=[list(e) for e,w in load.items() if abs(w-peak)<=1e-9])


def node_name(n):
    if n<128:return f'GPU{n}'
    if n<144:return f'服务器{n-128}机内交换节点'
    if n<148:return f'机架{n-144}交换机'
    if n<150:return f'汇聚{n-148}'
    return '核心交换机'


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--certify-plans',action='store_true',help='also inspect stationary before/after proxy checkpoints')
    parser.add_argument('--supplement-summary',type=Path,
                        help='use the named audited snapshot attempt paths, including authorized retries')
    args=parser.parse_args()
    if args.output.exists():parser.error('choose a fresh output directory')
    roots={}
    if args.supplement_summary:
        snapshot=json.loads(args.supplement_summary.read_text())
        for cell in snapshot['cells']:
            key=(cell['case'],cell['seed'])
            if key in roots:raise ValueError('duplicate snapshot condition')
            roots[key]=Path(cell['path'])
    def condition_root(case,seed):
        if args.supplement_summary:
            return roots[case,seed]  # No silent substitution of an earlier attempt.
        suffix='02' if case=='balanced' else '01'
        return Path(f'results/supplement-{case}-s{seed}-{suffix}')
    net=network_for('tree','128','heterogeneous');rows=[];certificates=[]
    for seed in (83,97,109,131,149):
        source=Path(f'results/tree-heldout{seed}-4m-base-01/tree-zipf-s{seed}-4096k-spreadout/plan.json')
        original=tuple(Message(**f) for f in json.loads(source.read_text())['messages'])
        cases=[('independent4m',original)]
        if seed in (83,97,109):
            cases += [('shared',shared_destinations(original,128,seed)),('small',tuple(demand(128,2**20,'zipf',seed)))]
        if seed==83:cases += [('balanced',tuple(demand(128,4*2**20,'balanced',seed)))]
        for name,messages in cases:
            serialized=[asdict(f) for f in messages]
            candidate=(condition_root(name,seed)/'input.json' if name!='independent4m'
                       else source)
            if candidate.exists() and json.loads(candidate.read_text())['messages']!=serialized:
                raise ValueError('actual study input differs: '+str(candidate))
            row=dict(case=name,seed=seed,source_plan=str(source),
                source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                generated_messages_sha256=hashlib.sha256(json.dumps(serialized,sort_keys=True).encode()).hexdigest(),
                **describe(messages,net))
            rows.append(row)
            if args.certify_plans:
                if name=='independent4m':
                    checkpoints=[('joint',source.parent.parent/f'tree-zipf-s{seed}-4096k-cover-joint/cover-planning.json'),
                                 ('leximax',Path(f'results/tree-heldout{seed}-4m-leximax-01/planning.json'))]
                else:
                    root=condition_root(name,seed)
                    checkpoints=[(method,root/(method+'-planning.json')) for method in ('cover-joint','leximax')]
                for method,path in checkpoints:
                    certificate=dict(case=name,seed=seed,method=method,path=str(path),status='not_available')
                    certificates.append(certificate)
                    if not path.exists():continue
                    checkpoint_bytes=path.read_bytes()
                    state=json.loads(checkpoint_bytes)
                    if not state.get('history') or state['history'][-1]['move'] is not None:
                        certificate['status']='not_stationary';continue
                    capacity=capacity_certificate(messages,state['cover'],net)
                    capacity.pop('group_slack_us')
                    endpoint=exact_dependency_certificate(messages,state['cover'],net)
                    certificate.update(status='proxy_verified',checkpoint_sha256=hashlib.sha256(checkpoint_bytes).hexdigest(),
                                       capacity=capacity,endpoint=endpoint)
    args.output.mkdir(parents=True)
    if args.supplement_summary:
        (args.output/'snapshot-source.json').write_text(json.dumps(dict(
            path=str(args.supplement_summary),
            sha256=hashlib.sha256(args.supplement_summary.read_bytes()).hexdigest(),
            scope='Attempt selection from named snapshot; only stationary proxy checkpoints are certified'),indent=2)+'\n')
    (args.output/'inputs.json').write_text(json.dumps(rows,indent=2)+'\n')
    if args.certify_plans:
        (args.output/'certificates.json').write_text(json.dumps(certificates,indent=2)+'\n')
    lines=['# 负载机制诊断：不使用算法结果的输入特征','',
        '这些数字只由真实需求、路径、容量和当前信用/ACK执行规则计算；不是仿真完成时间，也不是收益预测。',
        '尚未完成的实验同样列出输入特征，不能据此填补其性能结果。',
        '128 GPU，4机架×4服务器×8卡；所有输入密集且每个发送者总字节相同。','',
        '```text','                       核心交换机',
        '                 400G /         \\ 800G',
        '                   汇聚0        汇聚1',
        '               800G/  \\400G  800G/  \\400G',
        '                 机架0  机架1   机架2  机架3',
        '                   各机架下接4台服务器，每台400G NIC',
        '                   各服务器8卡，卡至机内节点约3478G',
        '```','',
        '机间物理链路单向传播0.7μs；GPU至机内节点单向0.1μs。固定路径、双向容量独立。','',
        '容量下界 L：对每条有向链路计算必传真实字节÷容量，取最大值。',
        '接收端下界：每个接收者逐消息累加信用反向传播、数据正向传播和独占序列化，再对接收者取最大。',
        '发送端下界类似，但减去该发送者消息中的最大反向传播，避免把最后ACK算入数据交付时间。',
        '端点下界 E：发送端与接收端下界的最大值。所有下界取最大，不相加。',
        'E/L只用于描述约束强弱，不用于改算法、不从完成时间拟合阈值；不能预测实际收益。','',
        '| 条件 | 种子 | 每卡MiB | 最大接收/平均 | 容量L/μs | 端点E/μs | E/L | 最重有向资源 |',
        '|---|---:|---:|---:|---:|---:|---:|---|']
    for r in rows:
        b=r['bounds'];e=max(b['sender_us'],b['receiver_us'])
        names='；'.join(node_name(a)+'→'+node_name(c) for a,c in r['peak_resources'])
        lines.append(f"| {r['case']} | {r['seed']} | {r['min_send_bytes']/2**20:.0f} | {r['max_receive_over_mean']:.3f} | {b['resource_us']:.3f} | {e:.3f} | {r['endpoint_over_capacity']:.3f} | {names} |")
    lines+=['','## 解释范围','',
        '- independent4m：各发送者独立打乱目的排名；shared：同一大小序列按共同目的热度排列；small：原独立排名但总量缩为1MiB；balanced：均衡消息大小。',
        '- shared三个种子表示热点在物理拓扑上的不同位置。它是受控强热点边界，不是真实MoE拟合。',
        '- 每行同样大不代表每列同样大；这些输入没有发送总量偏斜，不应混称所有形式的负载不均衡。',
        '- 缩小字节量不改变密集全互换的消息数及逐次信用传播次数，因此端点开销相对容量工作量会更突出。',
        '- L仅计有效载荷，不计包头/控制序列化；E也省略共享和排队。实际时间须满足这些必要条件，但不等于其最大值。',
        '- 同一路径上的相近重资源不一定能独立并行；不能用“前两大工作量接近”直接证明多独立瓶颈。',
        '- 不用本表的高低剔除登记实验。实际正负结果统一由supplement汇总报告。']
    if args.certify_plans:
        lines+=['','## 已收敛计划的双目标精确核查','',
            '以配置十进制值作有理数运算，重算容量代理Phi和孤立端点依赖代理D。',
            'Phi−L或D−E精确为0，分别证明该代理达到对应需求下界；不证明真实网络最优。',
            '仅核查初末终点，不把1ps量化搜索中所有状态当成精确实数最优。','',
            '| 条件 | 种子 | 方法 | 核查 | Phi−L/μs | D−E/μs |',
            '|---|---:|---|---|---:|---:|']
        for c in certificates:
            if c['status']=='proxy_verified':
                cg=c['capacity']['exact_gap'];eg=c['endpoint']['exact_gap']
                values=[('0（精确）' if x=='0' else f'{float(Fraction(x)):.6f}') for x in (cg,eg)]
            else:values=['—','—']
            lines.append('| '+' | '.join([c['case'],str(c['seed']),c['method'],c['status'],*values])+' |')
        lines+=['','### 为什么这是同一个目标函数问题','',
            '记容量代理为 Phi，孤立端点依赖代理为 D；旧目标 J=max(Phi,D)。',
            '对任意可行整消息计划，Phi≥L：每组的最大资源工作量不小于任一指定资源的该组工作量，逐组求和即可。',
            'D≥E：同一接收者必须依次发信用、等待传播并接收整条消息；发送者的相邻消息必须等ACK，最后数据交付不必等最后ACK。因此逐端点必要服务之和给出E。',
            '这两个不等式只依赖给定的固定路径、带宽和信用/ACK规则。E不是所有通信库均适用的通用下界。','',
            '- 若 Phi=L 且 D≤L，则 J=L 已达这个联合代理的全局下界；继续降低D不会严格降低J。',
            '- 若 D=E 且 Phi≤E，则 J=E 同样达到联合代理下界；继续降低Phi不会严格降低J。',
            '- 新目标按(max(Phi,D), min(Phi,D))作字典序比较，因此在较大项不变时仍可改善较小项。实现采用1ps网格，精确证书另用有理数核查终点。','',
            '已完成的独立4MiB输入属于第一种。shared83旧联合终点属于第二种：D−E精确为0，而Phi−L约94.053μs。',
            '第二种的存在支持对称地处理两个代理，而不只在容量达到下界时启动特例。它尚不证明新计划在该输入上更快。',
            '证书不保证可行交换必然改善较小项，也不保证代理改善会减少ns-3完成时间；后两点分别由搜索轨迹和真实事件验证。']
    (args.output/'REPORT.md').write_text('\n'.join(lines)+'\n')
    print(json.dumps([dict(case=r['case'],seed=r['seed'],endpoint_over_capacity=r['endpoint_over_capacity']) for r in rows],indent=2))


if __name__=='__main__':main()
