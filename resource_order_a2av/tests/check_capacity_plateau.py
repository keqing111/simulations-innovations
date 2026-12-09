"""Exact capacity-proxy certificates for all registered, completed refinements.

This does not certify asynchronous makespan or global dependency optimality.
Missing outcomes remain listed; no algorithm or network run is invoked.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from resource_order.benchmark import network_for
from resource_order.cover import dependency_bound, isolated_costs
from resource_order.cover_diagnostics import capacity_certificate
from resource_order.model import Message


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    root=Path('results');net=network_for('tree','128','heterogeneous')
    protocol=json.loads((root/'tree-leximax-heldout-protocol-01.json').read_text())
    sources=[('development',s,root/('tree-leximax128-4m-01' if s==31 else f'tree-leximax128-s{s}-4m-01'))
             for s in (31,47,59)]
    sources += [('held-out',s,root/f'tree-heldout{s}-4m-leximax-01') for s in protocol['held_out_seeds']]
    records=[]
    for cohort,seed,path in sources:
        row=dict(cohort=cohort,seed=seed,path=str(path),status='not_available');records.append(row)
        if not (path/'final/result.json').exists():continue
        state=json.loads((path/'planning.json').read_text())
        if state['status']!='stationary' or state['history'][-1]['move'] is not None:continue
        manifest=json.loads((path/'manifest.json').read_text());base=Path(manifest['arguments']['checkpoint'])
        if hashlib.sha256(base.read_bytes()).hexdigest()!=manifest['checkpoint_sha256']:
            raise ValueError('original checkpoint changed')
        before=json.loads(base.read_text())
        data=json.loads((path/'final/plan.json').read_text())
        original=json.loads((Path(manifest['arguments']['base_run'])/'plan.json').read_text())
        if data['messages']!=original['messages']:raise ValueError('demands changed')
        flows=[Message(**f) for f in data['messages']];costs=isolated_costs(flows,net)
        row.update(status='proxy_verified',final_checkpoint_sha256=hashlib.sha256((path/'planning.json').read_bytes()).hexdigest())
        for label,c in [('before',before['cover']),('after',state['cover'])]:
            cert=capacity_certificate(flows,c,net)
            cert.pop('group_slack_us')
            cert['dependency_us']=dependency_bound(c,costs)
            cert['capacity_dominant']=cert['capacity_lower_us']>cert['dependency_us']
            row[label]=cert
        print(cohort,seed,row['before']['exact_gap'],row['after']['exact_gap'],flush=True)
    args.output.mkdir(parents=True,exist_ok=False)
    (args.output/'certificates.json').write_text(json.dumps(records,indent=2))
    lines=['# 容量代理平台：精确分数核查', '',
           'Phi为每组最大链路工作量之和，L为固定路由下最大链路总工作量。恒有Phi≥L。',
           '这里对完整真实消息逐条使用有理数累加，验证初始/最终完整匹配覆盖合法、每条消息恰好一次。',
           '0差额证明容量代理达到全局下界；不证明异步网络实际完成时间最优。', '',
           '| 输入组 | 种子 | 初始Phi−L/μs | 最终Phi−L/μs | 初始D/μs | 最终D/μs |',
           '|---|---:|---:|---:|---:|---:|']
    for r in records:
        values=[r['cohort'],str(r['seed'])]
        if r['status']=='proxy_verified':
            values += [r['before']['exact_gap'],r['after']['exact_gap'],
                       f"{r['before']['dependency_us']:.3f}",f"{r['after']['dependency_us']:.3f}"]
        else:values += ['未完成']*4
        lines.append('| '+' | '.join(values)+' |')
    lines += ['', '若Phi=L且D<L，则在精确算术下，继续最小化(max(Phi,D),min(Phi,D))',
              '等价于在保持Phi=L的候选中降低D。实际实现采用1ps比较网格；本表对端点状态重新核对，而不把浮点近似相等当证书。',
              '证书不推断所有中间状态，也不证明最终D全局最优；算法仍是合法单环邻域内的局部搜索。',
              '该报告不负责判定运行器异常或仿真有效性；实际结果采用独立事件/重放审计。']
    (args.output/'REPORT.md').write_text('\n'.join(lines)+'\n')


if __name__=='__main__':main()
