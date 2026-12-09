"""Audit the prespecified seed31 objective ablation and its size boundary."""
import argparse
import json
from pathlib import Path

from resource_order.benchmark import network_for
from resource_order.cover import dependency_bound, isolated_costs
from resource_order.cover_diagnostics import capacity_certificate
from resource_order.diagnostics import analyze
from resource_order.model import Message
from tests.summarize_refinement import fingerprint


def read(p):return json.loads(Path(p).read_text())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():parser.error('choose a new directory')
    root=Path('results');rows=[];conditions={};net=network_for('tree','128','heterogeneous')
    for mib in (1,4):
        lex=root/f'tree-leximax128-{mib}m-01'
        manifest=read(lex/'manifest.json')
        capacity=(root/'joint-128-tree-1m-capacity-ablation-01/tree-zipf-s31-1024k-cover-capacity'
                  if mib==1 else root/'tree-capacity128-4m-01/tree-zipf-s31-4096k-cover-capacity')
        dep=root/f'tree-dependency128-{mib}m-01'/f'tree-zipf-s31-{mib*1024}k-cover-dependency'
        cases=[('Capacity only',capacity,capacity/'cover-planning.json'),
               ('Dependency only',dep,dep/'cover-planning.json'),
               ('Original joint',Path(manifest['arguments']['base_run']),Path(manifest['arguments']['checkpoint'])),
               ('Lexicographic refinement',lex/'final',lex/'planning.json')]
        for label,path,checkpoint in cases:
            row=dict(mib=mib,method=label,path=str(path),checkpoint=str(checkpoint),status='not_available')
            rows.append(row)
            if not (path/'result.json').exists():continue
            result=read(path/'result.json');row['status']=result['status']
            if result['status']!='success':continue
            fp=fingerprint(path,result)
            if mib in conditions and fp!=conditions[mib]:raise ValueError('ablation inputs differ')
            conditions[mib]=fp
            state=read(checkpoint)
            if state['history'][-1]['move'] is not None:raise ValueError('nonstationary plan')
            observed,_,_=analyze(path)
            if observed['delivery_ns']!=result['delivery_ns']:raise ValueError('event timing mismatch')
            flows=[Message(**f) for f in read(path/'plan.json')['messages']]
            cert=capacity_certificate(flows,state['cover'],net)
            row.update(delivery_us=result['delivery_ns']/1000,phi_us=cert['phi_us'],
                       dependency_us=dependency_bound(state['cover'],isolated_costs(flows,net)),
                       checkpoint_wall_s=state.get('planning_s',state.get('base_planning_s',0)+state.get('refinement_s',0)))
            if mib==1 and label=='Dependency only':
                audit=read(root/'tree-dependency128-1m-01/driver-audit.json')
                repeated=read(Path(audit['independent_replay'])/'result.json')
                if repeated['status']!='success' or repeated['returncode']!=0 or any(
                        repeated[k]!=result[k] for k in ('delivery_ns','ack_drain_ns','backend_sha256')):
                    raise ValueError('interrupted/resumed run not independently verified')
                if fingerprint(Path(audit['independent_replay']),repeated)!=fp:raise ValueError('replay inputs differ')
                row['driver_audit']='Interrupted and resumed; final parent status 143, backend 0, exact independent replay passed.'
                row['planning_caveat']='Checkpoint accumulation excludes downtime and unrecorded work lost before recovery; not exact total CPU.'
            print(mib,label,row['delivery_us'],flush=True)
    args.output.mkdir(parents=True)
    (args.output/'ablation.json').write_text(json.dumps(rows,indent=2)+'\n')
    lines=['# 共享资源与端点依赖：完整目标消融','',
           '固定多级树128GPU、Zipf1.2、开发种子31。1/4MiB均保留；不是独立验证集或参数扫描。',
           '所有方法从同一交错循环覆盖出发；新方法继续优化旧联合终点。完整消息不拆分，无运行时全局barrier。',
           '相同消息、拓扑、路由、传输参数及后端指纹逐项核查，实际完成时间来自ns-3完成事件。','',
           '| MiB/卡 | 方法 | Phi/μs | D/μs | 实际完成/μs | 检查点累计规划/s |',
           '|---|---|---:|---:|---:|---:|']
    for r in rows:
        values=([f"{r[k]:.3f}" for k in ('phi_us','dependency_us','delivery_us','checkpoint_wall_s')]
                if r['status']=='success' else [r['status']]*4)
        lines.append('| '+' | '.join([str(r['mib']),r['method']]+values)+' |')
    lines += ['', 'Capacity only仅最小化Phi；Dependency only仅最小化D；Original joint最小化max(Phi,D)；',
              '新方法在原联合终点继续按降序排列后的(Phi,D)严格字典序下降。所有评分均不使用ns-3实测结果。',
              'Phi是逻辑组容量代理，不是异步网络完成时间；D省略争用，仅估计端点依赖。',
              '1MiB仅依赖任务曾中断并续跑，完整最终计划独立重放通过；驱动异常及计时缺口保留在ablation.json。',
              '因此规划时间是保存的优化器墙钟累计，不是完整CPU成本。新方法列计入原规划与追加优化。',
              '![目标消融](ablation.png)']
    (args.output/'REPORT.md').write_text('\n'.join(lines)+'\n')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(1,2,figsize=(8,3.5))
    for ax,mib in zip(axes,(1,4)):
        rr=[r for r in rows if r['mib']==mib]
        for i,r in enumerate(rr):
            if r['status']=='success':ax.bar(i,r['delivery_us']/1000,color=['#999999','#984ea3','#377eb8','#e66101'][i])
            else:ax.text(i,.1,'pending',rotation=90,ha='center')
        ax.set_xticks(range(4),['Capacity\nonly','Dependency\nonly','Original\njoint','Refinement'])
        ax.set_title(f'{mib} MiB per GPU');ax.set_ylabel('Completion (ms)');ax.set_ylim(bottom=0)
        ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
    fig.tight_layout();fig.savefig(args.output/'ablation.png',dpi=180);plt.close(fig)


if __name__=='__main__':main()
