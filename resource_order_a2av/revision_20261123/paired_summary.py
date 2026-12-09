"""Descriptive paired analysis of the approved frozen matrix, never replays it.

Retains every planned cell, fails on duplicate conditions, distinguishes
unattempted/failed/interrupted/unavailable plans, and never counts a derived policy as a
new experimental input. Output is an immutable snapshot, not the running CSV.
"""
import argparse
from collections import Counter
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import statistics
import time

from refinement_gate import source_method

ROOT = Path(__file__).resolve().parents[1]
SEEDS = (83,97,109,131,149)
TOPOLOGIES = ('tree','leaf-spine')
SLOTS = (1,2,4,8)
METHODS = ('spreadout','spreadout-server','pairwise-xor','pairwise-xor-server',
           'small-first','large-first','no-resource','cover-joint','leximax')
POLICY = 'slot-aware-refinement-gate'


def normalize(records):
    indexed = {}
    for record in records:
        r = dict(record)
        key = r['topology'],int(r['seed']),int(r['slots']),r['method']
        topology,seed,slots,method = key
        if topology not in TOPOLOGIES or seed not in SEEDS or slots not in SLOTS or method not in METHODS:
            raise ValueError('condition outside the approved matrix')
        if key in indexed:
            raise ValueError('duplicate condition; do not count reruns as inputs')
        if r['status'] not in ('success','failed','interrupted','unavailable-plan'):
            raise ValueError('unknown recorded terminal status')
        value = r.get('delivery_ns')
        if r['status'] == 'success':
            if value in (None,'') or int(value) <= 0:
                raise ValueError('successful run has no positive delivery time')
            value = int(value)
        else:
            if value not in (None,''):
                raise ValueError('failed run must not carry a completion time')
            value = None
        r.update(seed=seed,slots=slots,delivery_ns=value)
        indexed[key] = r
    return indexed


def analyze(records):
    indexed = normalize(records)
    cells, wide, means, paired, comparisons = [], [], [], [], []
    all_methods = (*METHODS,POLICY)
    def cell(topology,seed,slots,method):
        selected = source_method(slots) if method == POLICY else method
        row = indexed.get((topology,seed,slots,selected))
        return dict(topology=topology,seed=seed,slots=slots,method=method,source_method=selected,
                    derived=method==POLICY,status=row['status'] if row else 'not-recorded',
                    delivery_ns=row['delivery_ns'] if row else None,
                    source_path=row.get('path','') if row else '')

    for topology in TOPOLOGIES:
        for slots in SLOTS:
            for seed in SEEDS:
                group = {method:cell(topology,seed,slots,method) for method in all_methods}
                cells.extend(group.values())
                row = dict(topology=topology,slots=slots,seed=seed)
                for method,r in group.items():
                    row[method+'_status'] = r['status']
                    row[method+'_ms'] = r['delivery_ns']/1e6 if r['status']=='success' else None
                row['gate_source_method'] = source_method(slots)
                simple = [group[m] for m in METHODS[:7]]
                if all(r['status']=='success' for r in simple):
                    best = min(simple,key=lambda r:(r['delivery_ns'],METHODS.index(r['method'])))
                    row.update(best7_method=best['method'],best7_ms=best['delivery_ns']/1e6)
                else:
                    row.update(best7_method='unavailable-incomplete-seven',best7_ms=None)
                wide.append(row)
            for method in all_methods:
                data = [cell(topology,seed,slots,method) for seed in SEEDS]
                good = [r for r in data if r['status']=='success']
                sample = [r['delivery_ns']/1e6 for r in good]
                means.append(dict(topology=topology,slots=slots,method=method,n=len(sample),
                    seeds=';'.join(str(r['seed']) for r in good),
                    mean_ms=statistics.mean(sample) if sample else None,
                    sample_sd_ms=statistics.stdev(sample) if len(sample)>1 else None,
                    min_ms=min(sample) if sample else None,max_ms=max(sample) if sample else None,
                    failed=sum(r['status']=='failed' for r in data),
                    interrupted=sum(r['status']=='interrupted' for r in data),
                    unavailable_plan=sum(r['status']=='unavailable-plan' for r in data),
                    not_recorded=sum(r['status']=='not-recorded' for r in data)))
            for candidate in ('cover-joint','leximax',POLICY):
                for baseline in METHODS:
                    if candidate==baseline:
                        continue
                    ratios, reductions, good_seeds, wins, ties = [],[],[],0,0
                    missing_baseline, missing_candidate = [],[]
                    for seed in SEEDS:
                        a,b = cell(topology,seed,slots,candidate),cell(topology,seed,slots,baseline)
                        good = a['status']=='success' and b['status']=='success'
                        row = dict(topology=topology,slots=slots,seed=seed,candidate=candidate,
                                   candidate_source=a['source_method'],baseline=baseline,
                                   candidate_status=a['status'],baseline_status=b['status'],
                                   candidate_ms=a['delivery_ns']/1e6 if a['status']=='success' else None,
                                   baseline_ms=b['delivery_ns']/1e6 if b['status']=='success' else None,
                                   speedup=None,time_reduction_pct=None)
                        if a['status']!='success':missing_candidate.append(seed)
                        if b['status']!='success':missing_baseline.append(seed)
                        if good:
                            ratio=b['delivery_ns']/a['delivery_ns']
                            reduction=100*(1-a['delivery_ns']/b['delivery_ns'])
                            row.update(speedup=ratio,time_reduction_pct=reduction)
                            ratios.append(ratio);reductions.append(reduction);good_seeds.append(seed)
                            wins+=a['delivery_ns']<b['delivery_ns'];ties+=a['delivery_ns']==b['delivery_ns']
                        paired.append(row)
                    gm=math.exp(statistics.mean(math.log(v) for v in ratios)) if ratios else None
                    comparisons.append(dict(topology=topology,slots=slots,candidate=candidate,baseline=baseline,
                        n_pairs=len(ratios),paired_seeds=';'.join(map(str,good_seeds)),
                        gm_speedup=gm,gm_time_reduction_pct=100*(1-1/gm) if gm else None,
                        min_reduction_pct=min(reductions) if reductions else None,
                        max_reduction_pct=max(reductions) if reductions else None,
                        wins=wins,ties=ties,losses=len(ratios)-wins-ties,
                        missing_baseline_seeds=';'.join(map(str,missing_baseline)),
                        missing_candidate_seeds=';'.join(map(str,missing_candidate))))
    return dict(cells=cells,wide=wide,means=means,paired=paired,comparisons=comparisons)


def verify_results(records):
    for r in normalize(records).values():
        if r['status']=='unavailable-plan':
            continue
        if r['status']=='interrupted':
            if not Path(r['path']).is_dir():
                raise ValueError('missing interrupted run directory: '+r['path'])
            continue  # No successful completion is inferred from partial artifacts.
        result_path=Path(r['path'])/'result.json'
        result=json.loads(result_path.read_text())
        if result['status']!=r['status'] or (r['status']=='success' and result.get('delivery_ns')!=r['delivery_ns']):
            raise ValueError('summary disagrees with result.json: '+str(result_path))
        if r['status']=='success' and (result['messages']!=16256 or result['payload_bytes']!=512*2**20):
            raise ValueError('unexpected payload cardinality or volume')


def write_csv(path, rows):
    with path.open('x') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,default=ROOT/'results/revision-concurrency-continue-20261123/summary.csv')
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():
        raise ValueError('choose a new analysis snapshot directory')
    raw=args.source.read_bytes()
    records=list(csv.DictReader(io.StringIO(raw.decode())))
    verify_results(records)
    results=analyze(records)
    args.output.mkdir(parents=True,exist_ok=False)
    for name,rows in results.items():write_csv(args.output/(name+'.csv'),rows)
    (args.output/'source-summary.csv').write_bytes(raw)
    state=dict(status='analyzed',snapshot_unix=time.time(),recorded_cells=len(records),planned_cells=360,
               statuses=dict(Counter(r['status'] for r in records)),source=str(args.source.resolve()),
               source_sha256=hashlib.sha256(raw).hexdigest(),
               script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
               gate_sha256=hashlib.sha256((Path(__file__).parent/'refinement_gate.py').read_bytes()).hexdigest(),
               planned_input_seeds=SEEDS,statistics='descriptive, paired; no p-values or confidence intervals',
               gate_is_derived_not_new_run=True,result_json_fields_verified=True,
               interrupted_policy='Excluded from timings; existing directory verified only.')
    (args.output/'manifest.json').write_text(json.dumps(state,indent=2)+'\n')
    report=['# 并发/拓扑补测：配对结果快照','', '## Material Passport',
            '- Origin Skill: academic-research-suite / experiment-agent',
            '- Origin Mode: validate（描述统计；未新增回放）',
            '- Verification Status: ANALYZED；成功/失败项已核对 result.json；中断项仅核对目录存在，不推断完成时间。',
            '',f"记录 {len(records)}/360 项：{state['statuses']}。未记录项不当作失败，也不当作成功。",
            '单位是同一需求输入，不是每条流或每次重复回放。跨拓扑/并发数不增加独立输入数。',
            '每个子组预定五份需求：83/97/109/131/149。当前不完整子组不得作为五份完整样本报告。',
            '', '## 文件',
            '- wide.csv：40 个拓扑×并发×需求条件的全部方法时间及状态，空缺显式保留。',
            '- paired.csv：逐输入的一对一方法比较，不拿不同种子互相配对。',
            '- comparisons.csv：只使用双方成功的同种子配对，同时列出缺失/失败种子。',
            '- means.csv：每方法均值、样本标准差、范围及有效 n；n=1 不伪造零标准差。',
            '- cells.csv：360 个预定单元与 40 个派生规则单元；派生单元不算新实验或新样本。',
            '- source-summary.csv/manifest.json：此次原始 CSV 快照与指纹。',
            '', '## 计量定义',
            '时间为最后真实字节交付，单位 ms；均值为算术均值，标准差用 n−1。',
            '逐输入 speedup=T_baseline/T_candidate；时间缩短=100×(1−T_candidate/T_baseline)。',
            '配对几何平均加速比与时间缩短由相同比值计算，不是两个未配对均值相除。',
            '胜/平/负按原始整数 ns 比较。best7 是事后诊断参照，不是可部署算法；任一简单对照失败则不计算该参照。',
            'slot-aware-refinement-gate 是事先固定的简化候选；来源计划失败时不替换。',
            '', '## 已配对的第二阶段增量（负数表示变慢）',
            '| 拓扑 | 槽数 | 配对数 | 原两阶段相对第一阶段时间缩短 | 最小 / 最大 | 胜 / 平 / 负 |',
            '|---|---:|---:|---:|---:|---:|']
    for r in results['comparisons']:
        if r['candidate']=='leximax' and r['baseline']=='cover-joint' and r['n_pairs']:
            report.append(f"| {r['topology']} | {r['slots']} | {r['n_pairs']} | {r['gm_time_reduction_pct']:.2f}% | "
                          f"{r['min_reduction_pct']:.2f}% / {r['max_reduction_pct']:.2f}% | {r['wins']}/{r['ties']}/{r['losses']} |")
    report+=['','## 解释核查（11/11）',
        '| 项目 | 处理与边界 |','|---|---|',
        '| Simpson 聚合反转 | 不跨拓扑/槽数混合结论，逐子组及逐输入保留。 |',
        '| 生态谬误 | 输入级完成时间不外推单流改善或真实集群部署。 |',
        '| 选择偏差 | 预定矩阵完整列出；best7 只作事后参照；当前到达顺序不代表随机抽样。 |',
        '| 碰撞变量偏差 | 不进行以完成与否为控制变量的回归；配对缺失另列，成功子集可能有偏差。 |',
        '| 基率忽略 | 无诊断分类指标，不适用。 |',
        '| 均值回归 | 没有挑最差输入重新测量后作前后因果推断；83 是开发输入。 |',
        '| 幸存者偏差 | 失败/未生成/未记录分开；比值仅对成功配对有定义，不能补造失败耗时。 |',
        '| 多重探索 | 全方法、全槽数保留，不只输出正收益；没有显著性检验。 |',
        '| 分析路径自由度 | 派生规则在开发输入后固定，待其余多槽输入验证；不是注册研究。 |',
        '| 相关与因果 | 控制条件内可比较计划干预；不能据此单独归因于某条队列或推广实机。 |',
        '| 反向因果 | 原计划先于回放；派生规则不读取时间选计划；仅评分关联不能证明机制。 |',
        '', '当前只给描述统计；不声称 n=5 已建立广泛统计稳健性。',
        '这些是本地证据文件，不是另设投稿补充材料；正文应提炼必要生成说明、样本数、离散程度及配对表。']
    (args.output/'REPORT_ZH.md').write_text('\n'.join(report)+'\n')
    print(json.dumps(state,ensure_ascii=False),flush=True)


if __name__=='__main__':main()
