"""Audit and summarize the frozen refinement study, including missing outcomes.

Run from the project root. No plans are generated or selected by this script.
Development seeds and the preregistered held-out seeds remain separate.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from resource_order.diagnostics import analyze

METHODS = ('spreadout', 'spreadout-server', 'no-resource', 'small-first', 'large-first',
           'cover-joint', 'leximax')


def read(path):
    return json.loads(Path(path).read_text())


def fingerprint(path, result):
    plan = read(path / 'plan.json')
    messages = sorted((f['id'], f['src'], f['dst'], f['bytes']) for f in plan['messages'])
    if len(messages) != len({(f[1], f[2]) for f in messages}):
        raise ValueError('not whole-message pair coverage: ' + str(path))
    if result['messages'] != len(messages) or result['payload_bytes'] != sum(f[3] for f in messages):
        raise ValueError('payload accounting mismatch: ' + str(path))
    settings = [line for line in (path / 'ns3.conf').read_text().splitlines()
                if line.strip() and not line.split()[0].endswith('_FILE')]
    return (messages, (path / 'topology.txt').read_bytes(),
            sorted((path / 'routes.csv').read_text().splitlines()), settings,
            result['backend_sha256'])


def aggregate(rows, seeds):
    """Never present the successful subset as the registered full validation."""
    comparisons = []
    for seed in seeds:
        values = {r['method']: r for r in rows if r['cohort'] == 'held-out' and r['seed'] == seed}
        if not all(m in values and values[m]['status'] == 'success' for m in METHODS):
            continue
        old = values['cover-joint']['delivery_ns']; new = values['leximax']['delivery_ns']
        best = min(values[m]['delivery_ns'] for m in METHODS[:5])
        comparisons.append((old / new, best / new, old - new, best - new))
    out = dict(registered=len(seeds), complete=len(comparisons), aggregate_released=False)
    if len(comparisons) == len(seeds) and seeds:
        out.update(aggregate_released=True,
                   vs_old_geomean=math.exp(sum(math.log(c[0]) for c in comparisons) / len(seeds)),
                   vs_best_geomean=math.exp(sum(math.log(c[1]) for c in comparisons) / len(seeds)),
                   vs_old_range=[min(c[0] for c in comparisons), max(c[0] for c in comparisons)],
                   vs_best_range=[min(c[1] for c in comparisons), max(c[1] for c in comparisons)])
        for label, index in [('old', 2), ('best', 3)]:
            out[label + '_win_tie_loss'] = [sum(c[index] > 1 for c in comparisons),
                                           sum(abs(c[index]) <= 1 for c in comparisons),
                                           sum(c[index] < -1 for c in comparisons)]
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    root = Path('results')
    protocol = read(root / 'tree-leximax-heldout-protocol-01.json')
    seeds = protocol['held_out_seeds']
    archive = Path(protocol['frozen_source_archive'])
    if hashlib.sha256(archive.read_bytes()).hexdigest() != protocol['frozen_source_sha256']:
        raise ValueError('frozen source archive changed')
    prior = list(csv.DictReader((root / 'cover-summary-15/study-completed.csv').open()))
    rows, conditions, event_cache = [], {}, {}

    def add(cohort, seed, method, path, planning_s=None, refinement_s=None):
        row = dict(cohort=cohort, seed=seed, method=method, path=str(path), status='not_available',
                   delivery_ns=None, ack_drain_ns=None, planning_s=planning_s, refinement_s=refinement_s,
                   driver_exit_code=None, driver_audit='')
        result_path = path / 'result.json'
        if result_path.exists():
            result = read(result_path); row['status'] = result['status']
            if result['status'] == 'success':
                key = cohort, seed
                fp = fingerprint(path, result)
                if key in conditions and fp != conditions[key]:
                    raise ValueError('comparison inputs or backend differ: ' + str(path))
                conditions[key] = fp
                if path not in event_cache:
                    observed, _, _ = analyze(path)
                    event_cache[path] = observed
                if event_cache[path]['delivery_ns'] != result['delivery_ns']:
                    raise ValueError('event completion disagrees: ' + str(path))
                row.update(delivery_ns=result['delivery_ns'], ack_drain_ns=result['ack_drain_ns'])
        rows.append(row)
        return row

    for cohort, selected in [('development', [31, 47, 59]), ('held-out', seeds)]:
        for seed in selected:
            for method in METHODS[:-1]:
                if cohort == 'development':
                    found = [r for r in prior if r['gpus'] == '128' and r['topology'] == 'tree'
                             and r['load'] == 'zipf' and r['profile'] == 'heterogeneous'
                             and int(r['seed']) == seed and r['kib_per_rank'] == '4096'
                             and r['method'] == method]
                    if len(found) != 1:
                        raise ValueError('ambiguous frozen comparison: ' + str((seed, method)))
                    r = found[0]; path = Path(r['path'])
                    planning = float(r['planning_ms']) / 1000 if r['planning_ms'] else None
                else:
                    base = root / f'tree-heldout{seed}-4m-base-01'
                    path = base / f'tree-zipf-s{seed}-4096k-{method}'; planning = None
                    if (base / 'summary.csv').exists():
                        matching = [r for r in csv.DictReader((base / 'summary.csv').open()) if r['method'] == method]
                        if matching: planning = float(matching[0]['planning_ms']) / 1000
                add(cohort, seed, method, path, planning)
            if cohort == 'development':
                run = root / ('tree-leximax128-4m-01' if seed == 31 else f'tree-leximax128-s{seed}-4m-01')
            else:
                run = root / f'tree-heldout{seed}-4m-leximax-01'
            state = read(run / 'planning.json') if (run / 'planning.json').exists() else {}
            row = add(cohort, seed, 'leximax', run / 'final', state.get('base_planning_s'),
                      state.get('refinement_s') if state.get('status') == 'stationary' else None)
            if row['status'] == 'success':
                if state.get('status') != 'stationary' or state['history'][-1]['move'] is not None:
                    raise ValueError('finished network run from unfinished optimization')
                manifest = read(run / 'manifest.json'); base = Path(manifest['arguments']['base_run'])
                for p, expected in [(base / 'plan.json', manifest['input_sha256']),
                                    (Path(manifest['arguments']['checkpoint']), manifest['checkpoint_sha256'])]:
                    if hashlib.sha256(p.read_bytes()).hexdigest() != expected:
                        raise ValueError('refinement input changed: ' + str(p))
                original = read(base / 'result.json'); replay = read(run / 'initial/result.json')
                if replay['status'] != 'success' or any(original[k] != replay[k] for k in
                        ('delivery_ns', 'ack_drain_ns', 'backend_sha256')):
                    raise ValueError('old plan failed exact replay')
                if (run/'driver-audit.json').exists():
                    audit=read(run/'driver-audit.json')
                    row['driver_exit_code']=audit['observed_driver_exit_code']
                    independent=Path(audit['independent_replay'])/'result.json'
                    if not independent.exists():
                        row.update(status='driver_anomaly_pending_audit',driver_audit='independent replay pending')
                    else:
                        repeated=read(independent); final=read(run/'final/result.json')
                        if repeated.get('source')!=str((run/'final').resolve()) or repeated['status']!='success' or repeated.get('returncode')!=0 or any(
                                repeated[k]!=final[k] for k in ('delivery_ns','ack_drain_ns','backend_sha256')):
                            raise ValueError('nonzero driver result could not be independently verified')
                        if fingerprint(independent.parent,repeated)!=fingerprint(run/'final',final):
                            raise ValueError('independent replay inputs differ')
                        driver_state = ('driver status unavailable' if row['driver_exit_code'] is None
                                        else 'nonzero driver retained')
                        row['driver_audit']=driver_state+'; completed network result independently replayed'

    summary = aggregate(rows, seeds)
    args.output.mkdir(parents=True, exist_ok=True)
    with (args.output / 'all-conditions.csv').open('w') as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0])); writer.writeheader(); writer.writerows(rows)
    (args.output / 'validation.json').write_text(json.dumps(summary, indent=2))
    lines = ['# 固定多级树：停滞修正验证', '',
             '128 GPU，4机架×4服务器×8卡；每卡4 MiB；Zipf 1.2，目的端热度逐sender独立置乱。',
             '整消息、固定路径、真实信用/数据/ACK事件推进。所有时间单位为μs，不含规划。',
             '旧方法最小化 max(Phi,D)；新方法从其终点继续按 (max(Phi,D),min(Phi,D)) 字典序下降。',
             '未完成结果不填0、不视为平局，不发布成功子集的总体收益。开发与新输入验证分开。', '',
             '| 输入组 | 种子 | 循环 | 交错循环 | 独占时间贪心 | 短流先 | 长流先 | 旧联合 | 新方案 |',
             '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for cohort, selected in [('development', [31,47,59]), ('held-out', seeds)]:
        for seed in selected:
            entries = {r['method']: r for r in rows if r['cohort'] == cohort and r['seed'] == seed}
            values = [f"{entries[m]['delivery_ns']/1000:.3f}" if entries[m]['status'] == 'success'
                      else entries[m]['status'] for m in METHODS]
            lines.append('| ' + ' | '.join([cohort, str(seed)] + values) + ' |')
    lines += ['', '## 未参与调优的新输入验证', '',
              f"完整比较 {summary['complete']}/{summary['registered']} 个种子。", '',
              '```json', json.dumps(summary, indent=2), '```', '',
              '## 规划成本', '', '| 输入组 | 种子 | 原规划/s | 增量修正/s |', '|---|---:|---:|---:|']
    for r in rows:
        if r['method'] == 'leximax':
            values = ['—' if r[k] is None else f'{r[k]:.3f}' for k in ('planning_s','refinement_s')]
            lines.append('| ' + ' | '.join([r['cohort'], str(r['seed'])] + values) + ' |')
    lines += ['', '规划为共享主机墙钟，基准规划与增量均须计入；不是在线端到端加速。',
              '逐条运行目录见 all-conditions.csv；成功结果核对原始事件、消息需求、拓扑、路由、传输参数及后端指纹。',
              '固定场景与输入选择协议：../tree-leximax-heldout-protocol-01.json。',
              '此表只回答选定场景的新需求种子是否保持收益，不证明其他拓扑、消息规模或真实MoE负载。',
              '', '![完整结果对比](completion.png)']
    for r in rows:
        if r['driver_audit']:
            exit_label = 'unavailable' if r['driver_exit_code'] is None else str(r['driver_exit_code'])
            lines += ['', f"运行器异常记录：{r['cohort']} seed{r['seed']} {r['method']} "
                      f"driver exit={exit_label}; {r['driver_audit']}。"
                      '保留异常，不把独立重放计为新的性能样本。']
    (args.output / 'REPORT.md').write_text('\n'.join(lines) + '\n')

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.5), sharey=True)
    for ax, cohort, selected in zip(axes, ['development', 'held-out'], [[31,47,59], seeds]):
        for index, seed in enumerate(selected):
            entries = {r['method']:r for r in rows if r['cohort'] == cohort and r['seed'] == seed}
            if all(entries[m]['status'] == 'success' for m in METHODS[:5]):
                best = min(entries[m]['delivery_ns'] for m in METHODS[:5]) / 1e6
                ax.bar(index-.23,best,.23,color='#999999',label='Best of five baselines' if index==0 else None)
            for offset, method, color, label in [(0,'cover-joint','#377eb8','Original joint'),
                                                  (.23,'leximax','#e66101','Lexicographic refinement')]:
                r=entries[method]
                if r['status']=='success':ax.bar(index+offset,r['delivery_ns']/1e6,.23,color=color,label=label if index==0 else None)
                else:ax.text(index+offset,.15,'pending',rotation=90,ha='center',fontsize=7)
        ax.set_xticks(range(len(selected)),selected);ax.set_xlabel('Demand seed');ax.set_title(cohort)
        ax.set_xlim(-.6,len(selected)-.4)
        ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
    axes[0].set_ylabel('All-to-Allv completion (ms)')
    handles, labels=axes[0].get_legend_handles_labels()
    fig.legend(handles,labels,loc='upper center',ncol=3,fontsize=8)
    fig.tight_layout(rect=(0,0,1,.9));fig.savefig(args.output/'completion.png',dpi=180);plt.close(fig)
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
