"""Read-only snapshot of all registered cells, including unrun/failed conditions."""
import argparse
import csv
import hashlib
import json
import math
from collections import defaultdict
from pathlib import Path

from resource_order.benchmark import network_for
from resource_order.cover import initial_cover, isolated_costs, dependency_bound
from resource_order.isolated_objective import objective, weights_for
from resource_order.model import Message, Plan
from resource_order.pairwise_control import normalized_config
from resource_order.refinement import resource_proxy
from resource_order.simai import validate_events, validate_fct


def read(path):return json.loads(Path(path).read_text())


def apply_authorized_retries(roots, protocol, receipt):
    """Select named attempts by authorization, never by measured performance."""
    if receipt.get('authorization') != '按原配置重跑两项（推荐）':
        raise ValueError('retry receipt lacks the recorded author decision')
    updated=dict(roots);seen=set()
    for item in receipt['attempts']:
        key=f'{item["case"]}:{item["seed"]}'
        expected=roots.get(key,f'results/supplement-{item["case"]}-s{item["seed"]}-01')
        if ([item['case'],item['seed']] not in protocol['cells'] or key in seen
                or item['previous']!=expected or item['current']==expected
                or item['prior_exit_code']!=143):
            raise ValueError('invalid registered retry identity')
        seen.add(key);updated[key]=item['current']
    return updated


def apply_authorized_stop(roots, protocol, receipt):
    """One explicit post-protocol stop, never selected by network performance."""
    key = f"{receipt['case']}:{receipt['seed']}"
    if (receipt.get('authorization') != '那么这次的补测结果我建议到此结束如何？以当前的结果作为实际结果。'
            or [receipt['case'], receipt['seed']] not in protocol['cells']
            or (receipt['case'], receipt['seed']) != ('small', 83)
            or roots.get(key) != receipt['source']
            or receipt['output'] == receipt['source']
            or receipt['observed_exit_code'] != 143):
        raise ValueError('invalid authorized early-stop amendment')
    return dict(roots, **{key: receipt['output']})


def condition_status(root,interruptions):
    """Use driver outcomes or observed terminal receipts, not stale 'running'."""
    root=Path(root)
    if (root/'driver.json').exists():return read(root/'driver.json')['status']
    for item in interruptions:
        if Path(item['path']).resolve()!=root.resolve():continue
        manifest=read(root/'manifest.json')
        if item['pid']!=manifest['pid'] or item['observed_exit_code']!=143:
            raise ValueError('interruption receipt does not identify this terminated run')
        return 'interrupted'
    return 'unfinished' if root.exists() else 'not_started'


def aggregate_comparisons(protocol, comparisons):
    """Paired descriptive statistics, only for completely observed families.

    A win means strictly smaller integer-nanosecond payload completion, not
    statistical significance. An authorized retry remains the same input.
    """
    registered = [tuple(cell) for cell in protocol['cells']]
    if len(set(registered)) != len(registered):
        raise ValueError('duplicate registered input')
    observed = {}
    for row in comparisons:
        key = row['case'], row['seed']
        if key not in registered or key in observed:
            raise ValueError('unregistered or duplicate completed input')
        baseline = row['classic_ns'] if row['case'] == 'classical' else row['best_simple_ns']
        for value in (baseline, row['old_ns'], row['new_ns']):
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ValueError('completion must be positive integer nanoseconds')
        observed[key] = row
    aggregate = {}
    for case in dict.fromkeys(case for case, seed in registered):
        keys = [key for key in registered if key[0] == case]
        rows = [observed[key] for key in keys if key in observed]
        item = dict(registered=len(keys), complete=len(rows))
        early = sum(row.get('stopping') == 'author_stopped' for row in rows)
        if early:
            item['early_stopped'] = early
        aggregate[case] = item
        if len(rows) != len(keys):
            continue
        baseline_key = 'classic_ns' if case == 'classical' else 'best_simple_ns'
        for name, field in [('control', baseline_key), ('scalar_joint', 'old_ns')]:
            ratios = [row[field] / row['new_ns'] for row in rows]
            item[name] = dict(
                speedup_geomean=math.exp(sum(math.log(x) for x in ratios) / len(rows)),
                speedup_min=min(ratios), speedup_max=max(ratios),
                wins=sum(row['new_ns'] < row[field] for row in rows),
                ties=sum(row['new_ns'] == row[field] for row in rows),
                losses=sum(row['new_ns'] > row[field] for row in rows))
        item['speedup_geomean'] = item['control']['speedup_geomean']
    return aggregate


def validate_workload(actual,reference,input_messages):
    """Only per-sender payload may change across registered load-size cases.

    Topology/execution fields remain bound to the original frozen workload.
    The payload is derived from this condition's actual messages, not trusted
    from either workload text or the simulator's summary.
    """
    lines=reference.splitlines(keepends=True)
    if len(lines)!=3:raise ValueError('unsupported reference workload')
    fields=lines[2].split()
    if len(fields)!=12 or fields[9]!='ALLTOALL':raise ValueError('unsupported workload operation')
    sends=defaultdict(int)
    for f in input_messages:sends[f['src']]+=f['bytes']
    fields[10]=str(max(sends.values(),default=0))
    lines[2]=' '.join(fields)+'\n'
    if actual!=''.join(lines):raise ValueError('workload does not match condition messages and execution fields')


def audit_run(path, input_messages, reference):
    path=Path(path); ref=Path(reference)
    result=read(path/'result.json'); raw=read(path/'plan.json')
    if result['status']!='success' or result['returncode']!=0:raise ValueError('failed run: '+str(path))
    if raw['messages']!=input_messages:raise ValueError('messages differ')
    for name in ('topology.txt','routes.csv'):
        if (path/name).read_bytes()!=(ref/name).read_bytes():raise ValueError('input differs: '+str(path/name))
    validate_workload((path/'workload.txt').read_text(),(ref/'workload.txt').read_text(),input_messages)
    if normalized_config(path/'ns3.conf')!=normalized_config(ref/'ns3.conf'):raise ValueError('config differs')
    if result['backend_sha256']!=read(ref/'result.json')['backend_sha256']:raise ValueError('backend differs')
    plan=Plan.from_order([Message(**f) for f in raw['messages']],raw['order'])
    mapping={int(k):v for k,v in raw['wire_to_message'].items()}
    with (path/'commands.csv.events.csv').open() as f:events=list(csv.DictReader(f))
    actual=validate_events(plan,mapping,events)
    validate_fct(plan,mapping,(path/'fct.txt').read_text().splitlines())
    if actual['delivery_ns']!=result['delivery_ns']:raise ValueError('event timing differs')
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():parser.error('fresh snapshot directory required')
    protocol=read('results/supplement-protocol-20261118.json')
    with open(protocol['source_table']) as f:source=list(csv.DictReader(f))
    references={(int(r['seed']),r['method']):r for r in source if r['cohort']=='held-out'}
    net=network_for('tree','128','heterogeneous');cells=[];comparisons=[];scores=[]
    amendment=Path('results/supplement-amendment-01.json')
    roots=read(amendment)['corrected_roots'] if amendment.exists() else {}
    retry_file=Path('results/supplement-retry-20261118.json')
    retry=read(retry_file) if retry_file.exists() else None
    if retry:roots=apply_authorized_retries(roots,protocol,retry)
    stop_file=Path('results/supplement-stop-20261118.json')
    stop=read(stop_file) if stop_file.exists() else None
    if stop:roots=apply_authorized_stop(roots,protocol,stop)
    interruption_file=Path('results/supplement-interruption-20261118.json')
    interruptions=read(interruption_file)['conditions'] if interruption_file.exists() else []
    for case,seed in protocol['cells']:
        root=Path(roots.get(f'{case}:{seed}',f'results/supplement-{case}-s{seed}-01'))
        cell=dict(case=case,seed=seed,path=str(root),status=condition_status(root,interruptions),results=[])
        cells.append(cell)
        if not (root/'results.json').exists():continue
        input_messages=read(root/'input.json')['messages']
        for row in read(root/'results.json'):
            if row['status']=='success':
                result=audit_run(row['path'],input_messages,references[seed,'spreadout']['path'])
                if result['delivery_ns']!=row['delivery_ns']:raise ValueError('summary differs')
            cell['results'].append(row)
        if cell['status'] not in ('completed','evaluated_early_stop'):continue
        early=cell['status']=='evaluated_early_stop'
        if early:
            meta=read(root/'manifest.json')
            if (not stop or str(root)!=stop['output'] or (case,seed)!=(stop['case'],stop['seed'])
                    or meta['receipt_sha256']!=hashlib.sha256(stop_file.read_bytes()).hexdigest()
                    or meta['checkpoint_sha256']!=hashlib.sha256((root/'leximax-planning.json').read_bytes()).hexdigest()
                    or meta['stationary'] is not False):
                raise ValueError('early-stopped replay is not bound to the author amendment')
        values={r['method']:r['delivery_ns'] for r in cell['results'] if r['status']=='success'}
        if case=='classical':
            if set(values)!={'isolated-group'}:raise ValueError('incomplete classical run')
            old=references[seed,'cover-joint'];new=references[seed,'leximax']
            # The existing frozen algorithm records were audited previously;
            # recheck paired messages, backend and events here, not just the CSV.
            old_raw=audit_run(old['path'],input_messages,references[seed,'spreadout']['path'])
            new_raw=audit_run(new['path'],input_messages,references[seed,'spreadout']['path'])
            comparisons.append(dict(case=case,seed=seed,classic_ns=values['isolated-group'],
                old_ns=old_raw['delivery_ns'],new_ns=new_raw['delivery_ns'],
                prior_best_ns=min(int(references[seed,m]['delivery_ns']) for m in
                                  ('spreadout','spreadout-server','no-resource','small-first','large-first')),
                new_speedup=values['isolated-group']/new_raw['delivery_ns']))
            state=read(root/'isolated-group-planning.json')
            if state['status']!='stationary':raise ValueError('unfinished classical optimizer')
            plans={'initial':initial_cover(state['rank_order']),'classical':state['cover'],
                   'old_joint':read(Path(old['path'])/'cover-planning.json')['cover'],
                   'leximax':read(Path(new['path']).parent/'planning.json')['cover']}
            flows=[Message(**f) for f in input_messages];weights=weights_for(flows,net);costs=isolated_costs(flows,net)
            for name,c in plans.items():
                scores.append(dict(seed=seed,method=name,isolated_sum_us=objective(c,weights)*1e-6,
                    phi_us=resource_proxy(flows,c,net),dependency_us=dependency_bound(c,costs)))
        else:
            if set(values)!=set(protocol['simple_methods']+['cover-joint','leximax']):raise ValueError('incomplete boundary cell')
            for method in ('cover-joint','leximax'):
                state=read(root/(method+'-planning.json'))
                if early and method=='leximax':
                    if state['status']!='planning' or state['history'][-1]['move'] is None:
                        raise ValueError('early-stop record incorrectly claims stationarity')
                elif state['status']!='stationary':raise ValueError('unfinished optimizer')
            comparisons.append(dict(case=case,seed=seed,best_simple_ns=min(values[m] for m in protocol['simple_methods']),
                old_ns=values['cover-joint'],new_ns=values['leximax'],
                stopping='author_stopped' if early else 'stationary',
                new_speedup=min(values[m] for m in protocol['simple_methods'])/values['leximax']))
    aggregate=aggregate_comparisons(protocol,comparisons)
    args.output.mkdir(parents=True)
    (args.output/'summary.json').write_text(json.dumps(dict(cells=cells,comparisons=comparisons,
        scores=scores,aggregate=aggregate,retry_receipt=retry,stop_receipt=stop),indent=2)+'\n')
    lines=['# 固定算法的目标对照与负载边界','',
        '## Material Passport','', '- Origin Skill: experiment-agent','- Origin Mode: run',
        '- Origin Date: 2026-11-18','- Verification Status: UNVERIFIED',
        '- Version Label: supplement_snapshot_v1','',
        '本文件是执行快照，不是全部实验完成证明。下表保留未启动、未完成和失败条件。',
        '已成功项重新核查消息、路由、配置、后端、FCT和完成事件；没有将缺失结果填零。',
        '验证状态指整个登记矩阵，未替完整矩阵作独立重跑认证。',
        '均衡首轮入口误用了native库，优化前退出；失败记录保留，修复后仅复用已核查的七个基线。',
        '见results/supplement-amendment-01.json；不是按结果重跑或替换输入。','',
        'interrupted表示有具体会话退出证据而无正常完成记录；中间计划不计为最终方法结果。',
        '中断记录见results/supplement-interruption-20261118.json；未自动重跑，也不以其他种子替代。','',
        '| 条件 | 种子 | 状态 | 已成功方法数 |','|---|---:|---|---:|']
    for c in cells:lines.append(f"| {c['case']} | {c['seed']} | {c['status']} | {sum(r['status']=='success' for r in c['results'])} |")
    if retry:
        lines+=['','两项重跑已经作者明确批准，采用receipt指定的新目录，不按结果选更快尝试。',
                '旧中断记录不覆盖，前后两次尝试只算同一预定输入。',
                '授权及目录映射：results/supplement-retry-20261118.json。']
    if stop:
        lines+=['','作者随后明确要求结束搜索，small seed 83按当前保存计划进行一次网络回放。',
                '该项标为evaluated_early_stop，不是收敛结果；原中断目录和检查点不覆盖。',
                '因此完整数据覆盖不等于全部搜索收敛。small家族汇总混合两项收敛、一项作者停止结果，',
                '仅描述本次执行，不能称为统一停止规则的性能验证；停止决定没有参考该保存点的网络结果。',
                '授权变更：results/supplement-stop-20261118.json。']
    lines+=['','## 完整条件的实际网络时间','',
        'classical列的对照为独占时间分组目标；其余条件取七种简单基线中最快者。',
        '每卡总量：small=1 MiB，其余=4 MiB；128 GPU异构多级树。',
        '新方法的规划时间另见各条件results.json；leximax条目仅追加规划，完整成本需再加cover-joint。','',
        '| 条件 | 种子 | 对照/ms | 旧联合/ms | 新方法/ms | 对照时间/新方法时间 |',
        '|---|---:|---:|---:|---:|---:|']
    for r in comparisons:
        compare=r.get('classic_ns',r.get('best_simple_ns'))
        lines.append(f"| {r['case']} | {r['seed']} | {compare/1e6:.6f} | {r['old_ns']/1e6:.6f} | {r['new_ns']/1e6:.6f} | {r['new_speedup']:.4f}× |")
    lines+=['','## 完整家族的配对汇总','',
        '加速比为对照时间/新方法时间；几何平均按输入配对计算，不是平均时间之比。',
        '胜/平/负按整数纳秒严格比较，属于描述统计，不表示显著性检验。',
        '不完整家族不报告平均或胜率；classical的对照为经典目标，其余为逐输入最快简单对照。','',
        '| 家族 | 完整/预定 | 对照/新 GM | 新相对对照胜/平/负 | 旧联合/新 GM | 新相对旧联合胜/平/负 |',
        '|---|---:|---:|---|---:|---|']
    for case,item in aggregate.items():
        count=f"{item['complete']}/{item['registered']}"
        if item.get('early_stopped'):count+=f"（{item['early_stopped']}项提前停止）"
        if 'control' not in item:
            lines.append(f'| {case} | {count} | 待齐 | — | 待齐 | — |')
            continue
        control,old=item['control'],item['scalar_joint']
        outcome=lambda x:f"{x['wins']}/{x['ties']}/{x['losses']}"
        lines.append(f"| {case} | {count} | {control['speedup_geomean']:.6f}× | {outcome(control)} | {old['speedup_geomean']:.6f}× | {outcome(old)} |")
    lines+=['','## 代理目标诊断（均为μs，不是实测时间）','',
        '| 种子 | 计划 | 各组最大独占时间之和 | 共享容量Phi | 端点依赖D |',
        '|---|---|---:|---:|---:|']
    for r in scores:lines.append(f"| {r['seed']} | {r['method']} | {r['isolated_sum_us']:.3f} | {r['phi_us']:.3f} | {r['dependency_us']:.3f} |")
    lines+=['','经典目标对照使用相同初始覆盖和完整交替环邻域，不是AMECP二近似算法复现。',
        'shared保持每个发送者的消息大小多重集合，仅统一目的端热度排名；它是受控强热点边界，不是真实MoE测量。',
        '均衡只运行一个确定性输入；不同字节量不是背景流注入速率实验。',
        '不将经典目标对照等同于现代综合器比较。所有方法共享整消息、固定路径、异步信用/ACK执行语义。']
    if aggregate['classical']['complete']==aggregate['classical']['registered']:
        gm=aggregate['classical']['speedup_geomean']
        lines+=['',f'五个预定输入全部完成：新方法相对经典目标对照的几何平均加速比 {gm:.6f}×。',
                '该对照只改变优化目标，不声称穷尽经典目标所有局部最优解。',
                '![经典目标对照](classical-completion.png)']
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        rr=[r for r in comparisons if r['case']=='classical']
        fig,ax=plt.subplots(figsize=(8,3.6))
        for j,(key,label) in enumerate((('prior_best_ns','Best previous five'),('classic_ns','Isolated group objective'),('new_ns','Resource + dependency'))):
            ax.bar([i+(j-1)*.25 for i in range(len(rr))],[r[key]/1e6 for r in rr],.25,label=label)
        ax.set_xticks(range(len(rr)),[str(r['seed']) for r in rr]);ax.set_xlabel('Frozen input seed')
        ax.set_ylabel('All-to-Allv completion (ms)');ax.set_ylim(0,max(r['classic_ns'] for r in rr)/1e6*1.25)
        ax.legend(fontsize=8,ncol=3);ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
        fig.tight_layout();fig.savefig(args.output/'classical-completion.png',dpi=180);plt.close(fig)
    (args.output/'REPORT.md').write_text('\n'.join(lines)+'\n')
    print(json.dumps(aggregate,indent=2))


if __name__=='__main__':main()
