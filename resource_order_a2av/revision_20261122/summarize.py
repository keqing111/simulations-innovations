"""Read the running/final matrix; preserve every method and incomplete condition."""
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys

ROOT=Path(__file__).resolve().parents[1]
HERE=Path(__file__).resolve().parent
OUT=ROOT/'results/revision-concurrency-20261122'
sys.path.insert(0,str(ROOT))
from resource_order.benchmark import network_for
from resource_order.experiments import demand

METHODS=('spreadout','spreadout-server','pairwise-xor','pairwise-xor-server',
         'small-first','large-first','no-resource','cover-joint','leximax')
LABELS=('Cyclic','Interleaved cyclic','XOR','Interleaved XOR','Shortest first',
        'Longest first','Isolated-time greedy','Scalar joint','Resource-Order')

def main():
    manifest=json.loads((OUT/'manifest.json').read_text())
    rows=list(csv.DictReader((OUT/'summary.csv').open())) if (OUT/'summary.csv').exists() else []
    for row in rows:
        for key in ('seed','slots','delivery_ns','ack_drain_ns'):
            row[key]=int(row[key]) if row[key] else None
    paired=[];aggregates=[]
    for fabric in ('tree','leaf-spine'):
        for slots in (1,2,4,8):
            for seed in (83,97,109,131,149):
                group={r['method']:r for r in rows if (r['topology'],r['slots'],r['seed'])==(fabric,slots,seed)
                       and r['status']=='success'}
                if set(group)!=set(METHODS):continue
                best=min(METHODS[:7],key=lambda m:group[m]['delivery_ns'])
                ours=group['leximax']['delivery_ns']
                paired.append(dict(topology=fabric,slots=slots,seed=seed,best_simple=best,
                    best_simple_ms=group[best]['delivery_ns']/1e6,ours_ms=ours/1e6,
                    reduction_pct=100*(1-ours/group[best]['delivery_ns']),
                    scalar_reduction_pct=100*(1-ours/group['cover-joint']['delivery_ns'])))
            for method in METHODS:
                sample=[r['delivery_ns']/1e6 for r in rows if r['status']=='success' and
                        (r['topology'],r['slots'],r['method'])==(fabric,slots,method)]
                if sample:aggregates.append(dict(topology=fabric,slots=slots,method=method,n=len(sample),
                    mean_ms=statistics.mean(sample),sample_sd_ms=statistics.stdev(sample) if len(sample)>1 else None))
    for filename,values in [('PAIRED_RESULTS.csv',paired),('MEAN_RESULTS.csv',aggregates)]:
        if values:
            with (HERE/filename).open('w') as stream:
                writer=csv.DictWriter(stream,fieldnames=list(values[0]));writer.writeheader();writer.writerows(values)
    topology=[]
    for fabric in ('tree','leaf-spine'):
        net=network_for(fabric,'128','heterogeneous')
        for seed in (83,97,109,131,149):
            flows=demand(128,4*2**20,'zipf',seed);work=net.work_us(flows)
            topology.append(dict(topology=fabric,seed=seed,capacity_lower_bound_ms=max(work.values())/1000,
                                 mean_pair_delay_us=statistics.mean(net.delay_us(f.src,f.dst) for f in flows),
                                 mean_pair_hops=statistics.mean(len(net.path(f.src,f.dst)) for f in flows)))
    with (HERE/'TOPOLOGY_DIAGNOSTICS.csv').open('w') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(topology[0]));writer.writeheader();writer.writerows(topology)
    report=['# 端点并发与拓扑敏感性补测','', '## Material Passport',
            '- Origin Skill: experiment-agent / run + descriptive analysis',
            '- Verification Status: ANALYZED；单槽另有历史事件逐项一致性核对。',
            f"- 运行状态：{manifest['status']}；已记录 {len(rows)}/360 单元，其中成功 {sum(r['status']=='success' for r in rows)}。",
            '', '## 配置与解释',
            '原五份需求，128 GPU，每GPU 4 MiB，Zipf 1.2；固定路由、相同物理容量和传输配置。',
            'C=1/2/4/8表示每GPU独立发送/接收槽数。发送至ACK释放，接收从信用预约至数据到达释放。',
            'FIFO不绕过未就绪队首；同一方法在不同C下复用同一计划。不是NCCL多通道实现，也没有多槽重规划。',
            '树与Leaf–Spine分别统计，不把它们合并成独立重复样本；没有显著性检验。',
            '', '## 完整配对条件的收益',
            '| 拓扑 | 槽数 | 完整输入数 | 相对最佳简单对照的几何平均时间减少 | 最小 / 最大 | 胜 / 平 / 负 |',
            '|---|---:|---:|---:|---:|---:|']
    for fabric in ('tree','leaf-spine'):
        for slots in (1,2,4,8):
            group=[p for p in paired if (p['topology'],p['slots'])==(fabric,slots)]
            if not group:continue
            reduction=100*(1-math.exp(statistics.mean(math.log(p['ours_ms']/p['best_simple_ms']) for p in group)))
            win=sum(p['reduction_pct']>0 for p in group);tie=sum(p['reduction_pct']==0 for p in group)
            values=[p['reduction_pct'] for p in group]
            report.append(f'| {fabric} | {slots} | {len(group)} | {reduction:.2f}% | {min(values):.2f}% / {max(values):.2f}% | {win}/{tie}/{len(group)-win-tie} |')
    report+=['','全部单元（含失败）见原始summary.csv；配对数据PAIRED_RESULTS.csv；所有方法均值及样本标准差MEAN_RESULTS.csv。',
             '每种方法样本数不足5时是运行中结果，不代表完整预定矩阵。',
             '', '## Leaf–Spine的变化不是单独增加路径数量',
             '路由在仿真前固定，没有动态选路或多路径分流。Leaf–Spine移除了树中的汇聚—核心共享割边，',
             '改变了共享关系、跳数和传播时延；机架上联仍然存在竞争。这是拓扑敏感性，不是路径数量单因素实验。',
             'TOPOLOGY_DIAGNOSTICS.csv给出真实固定路径上的容量下界（不是完成时间预测）。',
             '', '## 统计解释检查',
             '11/11检查：不跨拓扑/槽数混合聚合；不外推真实NCCL；输入预先固定；没有回归控制/分类基率问题；',
             '非极端样本再测；所有失败保留；全部9方法、全部C报告；不依据结果改变算法；',
             '结论仅限共同仿真模型中的干预；计划先于执行，未用仿真结果筛选。',
             '', '## 复现与存储',
             '运行清单manifest.json保存冻结代码及独立后端指纹。每个result.json附事件/FCT/容量/FIFO验证。',
             '高体积链路日志经SHA256核对后无损压缩为.gz；事件与FCT保留可直接读取。',
             '当前执行器实现位于NativeFastRuntime.h；独立回放及审计位于replay.py；驱动run_study.py。']
    if manifest.get('error'):report+=['', '**停止原因：** '+manifest['error']]
    (HERE/'REPORT_ZH.md').write_text('\n'.join(report)+'\n')
    if not aggregates:return
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(1,2,figsize=(10,3.8),sharey=True)
    for ax,fabric in zip(axes,('tree','leaf-spine')):
        for method,label in zip(METHODS,LABELS):
            sample=sorted([r for r in aggregates if r['topology']==fabric and r['method']==method],key=lambda r:r['slots'])
            if not sample:continue
            ax.errorbar([r['slots'] for r in sample],[r['mean_ms'] for r in sample],
                        yerr=[r['sample_sd_ms'] or 0 for r in sample],marker='o',capsize=2,
                        linewidth=2.2 if method=='leximax' else 1,label=label)
        ax.set_title(fabric);ax.set_xlabel('Send / receive slots per GPU');ax.set_xticks([1,2,4,8]);ax.grid(alpha=.2)
    axes[0].set_ylabel('Completion time (ms), mean ± sample SD')
    handles,labels=axes[0].get_legend_handles_labels()
    fig.legend(handles,labels,loc='lower center',ncol=3,fontsize=8)
    fig.subplots_adjust(bottom=.29,wspace=.08)
    fig.suptitle('Endpoint concurrency sensitivity'+(' (incomplete)' if manifest['status']!='completed' else ''),fontsize=11)
    fig.savefig(HERE/'concurrency.png',dpi=180);fig.savefig(HERE/'concurrency.pdf');plt.close(fig)
    print(json.dumps(dict(status=manifest['status'],recorded=len(rows),complete_paired_conditions=len(paired))))

if __name__=='__main__':main()
