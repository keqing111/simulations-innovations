"""Read-only planner accounting; snapshots do not run planning or replay.

Checkpoint wall time, worker elapsed time, process CPU time and peak RSS
have different scopes. Missing historical measurements remain missing.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import time

ROOT = Path(__file__).resolve().parents[1]
SEEDS = (83, 97, 109, 131, 149)


def extract(checkpoint, usage=None):
    history = checkpoint['history']
    if not history or [r['iteration'] for r in history] != list(range(len(history))):
        raise ValueError('missing or discontinuous scan history')
    stationary = checkpoint['status'] in ('stationary', 'proxy_stationary')
    if stationary and (history[-1]['move'] is not None or
                       any(r['move'] is None for r in history[:-1])):
        raise ValueError('stationary history must end with exactly one no-move scan')
    seconds = checkpoint.get('planning_s', checkpoint.get('refinement_s'))
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        raise ValueError('invalid checkpoint wall time')
    result = dict(status=checkpoint['status'], scans_recorded=len(history),
                  # A live checkpoint is written BEFORE its recorded move.
                  # Do not count that proposed move as a committed exchange.
                  accepted_exchanges=len(history)-1 if stationary else None,
                  checkpoint_wall_s=seconds,
                  dependency_evaluations=sum(r['dependency_evaluations'] for r in history),
                  process_user_cpu_s=None, process_system_cpu_s=None,
                  process_peak_rss_mib=None, worker_elapsed_s=None)
    if usage:
        for key, dest, divisor in (
                ('user_cpu_s', 'process_user_cpu_s', 1),
                ('system_cpu_s', 'process_system_cpu_s', 1),
                ('peak_rss_kib', 'process_peak_rss_mib', 1024),
                ('elapsed_s', 'worker_elapsed_s', 1)):
            value = usage[key]
            if not math.isfinite(value) or value < 0:
                raise ValueError('invalid usage measurement: '+key)
            result[dest] = value/divisor
        result['usage_status'] = usage['status']
    else:
        result['usage_status'] = 'not-recorded'
    return result


def locations(root, topology, seed, phase):
    if topology == 'tree':
        path = (root/f'results/tree-heldout{seed}-4m-base-01'/
                f'tree-zipf-s{seed}-4096k-cover-joint/cover-planning.json') if phase == 1 else (
                root/f'results/tree-heldout{seed}-4m-leximax-01/planning.json')
        return path, None, 'historical checkpoint; CPU/RSS not recorded'
    if seed == 83:
        base = root/'results/revision-leaf-spine83-20261121'
        path = (base/'base/leaf-spine-zipf-s83-4096k-cover-joint/cover-planning.json'
                if phase == 1 else base/'refine/planning.json')
        usage = base/('base-process-usage.json' if phase == 1 else 'refine-process-usage.json')
        return path, usage, 'driver process includes replay I/O/wait; ns-3 child RSS excluded'
    base = root/f'results/revision-concurrency-continue-20261123/plans/leaf-spine-s{seed}'
    recovered = root/f'results/revision-concurrency-recover-20261123/plans/leaf-spine-s{seed}'
    if not (base/f'phase{phase}.json').exists() and (recovered/f'phase{phase}.json').exists():
        base = recovered
    return (base/f'phase{phase}.json', base/f'phase{phase}-usage.json',
            'phase worker; wall starts after imports/input preparation; CPU/RSS are process-wide')


def collect(root):
    rows, evidence = [], {}
    def read(path):
        raw = path.read_bytes()
        evidence[str(path)] = hashlib.sha256(raw).hexdigest()
        return json.loads(raw)
    for topology in ('tree', 'leaf-spine'):
        for seed in SEEDS:
            for phase in (1, 2):
                path, usage_path, scope = locations(root, topology, seed, phase)
                record = dict(topology=topology, seed=seed, phase=phase,
                              checkpoint=str(path), usage_path=str(usage_path) if usage_path else '',
                              process_scope=scope)
                if path.exists():
                    usage = read(usage_path) if usage_path and usage_path.exists() else None
                    record.update(extract(read(path), usage))
                else:
                    record['status'] = 'not-recorded'
                rows.append(record)
    return rows, evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('choose a new snapshot path')
    rows, evidence = collect(args.root)
    args.output.mkdir(parents=True, exist_ok=False)
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with (args.output/'planner.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader(); writer.writerows(rows)
    completed = [r for r in rows if r['status'] in ('stationary', 'proxy_stationary')]
    manifest = dict(status='analyzed', created_unix=time.time(), planned_phases=20,
                    stationary_phases=len(completed), source_sha256=evidence,
                    script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                    rerun=False, historical_missing_values_imputed=False)
    (args.output/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
    report = ['# 冻结算法的规划成本记录', '', '## Material Passport',
              '- Origin Skill: academic-research-suite / experiment-agent',
              '- Origin Mode: validate（已有记录的描述性核验）',
              '- Verification Status: ANALYZED；未重跑规划。', '',
              '| 拓扑 | 输入标识 | 阶段 | 扫描 / 接受交换 | checkpoint wall（s） | 进程峰值 RSS（MiB） |',
              '|---|---:|---:|---:|---:|---:|']
    for r in completed:
        rss = r['process_peak_rss_mib']
        report.append(f"| {r['topology']} | {r['seed']} | {r['phase']} | "
                      f"{r['scans_recorded']} / {r['accepted_exchanges']} | "
                      f"{r['checkpoint_wall_s']:.2f} | {rss:.2f} |" if rss is not None else
                      f"| {r['topology']} | {r['seed']} | {r['phase']} | "
                      f"{r['scans_recorded']} / {r['accepted_exchanges']} | "
                      f"{r['checkpoint_wall_s']:.2f} | 未记录 |")
    report += ['', f'预定 20 个阶段，已记录 {len(completed)} 个局部停点。其余状态见 CSV；没有将未完成计为零成本。',
               '', '## 口径',
               '- 扫描包含最终无交换的一次扫描；接受交换数不是分组数，也不是网络启动次数。',
               '- 表中 wall 是最后一次 checkpoint 的时间戳，包含此前 checkpoint 写出；不含网络回放，',
               '  也不含最后一次 checkpoint 写出及其后的计划序列化。不是纯 CPU 计算时间。',
               '- 新 worker 的 elapsed_s 覆盖优化调用、checkpoint 及计划导出，但从导入/输入准备之后计时；',
               '  原始 usage.scope 中笼统的 including imports 不适用于 elapsed_s。原文件保持原样。',
               '- CPU 时间和 RSS 是整个 Python 进程的 getrusage 记录，覆盖更宽的生命周期。',
               '- Leaf–Spine 83 的 process usage 来自包含回放驱动的进程，worker_elapsed_s 含回放等待；',
               '  不能把它当成规划耗时。RSS 不包含 ns-3 子进程，但可能包含驱动的回放解析占用。',
               '- 不把两阶段峰值内存相加，也不拿新环境测量回填旧树实验缺失的内存。',
               '- 这里没有性能显著性检验；输入相同的两个阶段不是独立样本。',
               '- 本地证据汇总，不是另附投稿补充材料。正文应挑选必要字段统一标明测量范围。']
    (args.output/'REPORT_ZH.md').write_text('\n'.join(report)+'\n')
    print(json.dumps({k:v for k,v in manifest.items() if k!='source_sha256'}))


if __name__ == '__main__':
    main()
