"""Collect frozen-backend paired evidence, without rerunning any experiment."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from revision_20261124.summarize_fast_comparison import checked_row, summarize, EXECUTOR_FIELDS


def read_manifest(folder):
    data = json.loads((folder/'manifest.json').read_text())
    if data['status'] not in ('completed','completed-with-failures'):
        raise ValueError('experiment is not terminal: '+str(folder))
    return data


def reduction(base, candidate):
    return 100*(1-candidate/base)


def same_transport(a, b):
    for key in (*EXECUTOR_FIELDS, 'remote_slots'):
        if key not in a or key not in b or a[key] != b[key]:
            raise ValueError('incompatible transport: '+key)


def payload(folder):
    graph = json.loads((folder/'graph.json').read_text())
    pairs = [(f['src'],f['dst'],f['bytes']) for f in graph['flows']]
    if len(set((s,d) for s,d,_ in pairs)) != len(pairs):
        raise ValueError('expected unsplit unique GPU pairs')
    return sorted(pairs)


def collect(fast_folder, pilot_folders):
    fast = read_manifest(fast_folder)
    rows = [checked_row(r) for r in fast['rows']]
    paired, aggregates = summarize(rows)
    baselines = {r['method']:r for r in rows if r['seed']==83 and r['slots']==4}
    records = []
    for folder in pilot_folders:
        pilot = read_manifest(folder)
        if (pilot['topology'],pilot['seed'],pilot['remote_slots'],pilot['local_slots']) != ('tree',83,4,2):
            raise ValueError('this report only pairs the declared tree83 pilot')
        for row in pilot['rows']:
            current = checked_row(dict(row,path=str(folder/row['method'])))
            record = dict(method=current['method'],status=current['status'],
                          planning_wall_s=current.get('planning_wall_s'), path=current['path'])
            if current['status']=='success':
                record['delivery_ms'] = current['delivery_ns']/1e6
                for name, ref in baselines.items():
                    if ref['status']!='success':
                        continue
                    same_transport(ref,current)
                    if name!='fast' and payload(Path(ref['path'])) != payload(Path(current['path'])):
                        raise ValueError('pilot payload does not match reference')
                    record['reduction_vs_'+name] = reduction(ref['delivery_ns'],current['delivery_ns'])
            else:
                record['error'] = current.get('error')
            records.append(record)
    return rows, paired, aggregates, records


def write_csv(path, records):
    fields = list(dict.fromkeys(k for r in records for k in r))
    with path.open('x',newline='') as stream:
        writer = csv.DictWriter(stream,fieldnames=fields)
        writer.writeheader()
        writer.writerows(records)


def compare_previous(current, folders):
    indexed={(r['seed'],r['slots'],r['method']):r for r in current}
    previous={}
    for folder in folders:
        data=json.loads((folder/'manifest.json').read_text())
        if data['status'] not in ('completed','completed-with-failures','acceptance-failed'):
            raise ValueError('previous run is not terminal')
        for raw in data['rows']:
            row=checked_row(raw)
            key=(row['seed'],row['slots'],row['method'])
            if key in previous:
                raise ValueError('duplicate previous attempt')
            previous[key]=row
    result=[]
    for key,old in sorted(previous.items()):
        new=indexed[key]
        record=dict(seed=key[0],slots=key[1],method=key[2],
                    previous_status=old['status'],current_status=new['status'])
        if old['status']=='success' and new['status']=='success':
            record.update(previous_ns=old['delivery_ns'],current_ns=new['delivery_ns'],
                          same_delivery=old['delivery_ns']==new['delivery_ns'])
        result.append(record)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fast',type=Path,required=True)
    parser.add_argument('--pilot',type=Path,action='append',required=True)
    parser.add_argument('--previous',type=Path,action='append',default=[])
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    rows, paired, aggregates, pilots = collect(args.fast,args.pilot)
    previous=compare_previous(rows,args.previous)
    args.output.mkdir(parents=True,exist_ok=False)
    for name,table in [('fast-cells',rows),('fast-paired',paired),('fast-summary',aggregates),('pilots',pilots)]:
        write_csv(args.output/(name+'.csv'),table)
    if previous:write_csv(args.output/'backend-control.csv',previous)
    sources = {str((folder/'manifest.json').resolve()):hashlib.sha256((folder/'manifest.json').read_bytes()).hexdigest()
               for folder in [args.fast,*args.pilot,*args.previous]}
    (args.output/'manifest.json').write_text(json.dumps(dict(status='analyzed',sources=sources,
        code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        fast_cells=len(rows),fast_successes=sum(r['status']=='success' for r in rows),
        pilot_cells=len(pilots),rerun=False,matching_contracts_checked=True),indent=2)+'\n')
    report = ['# 返修对照与新构造开发验证（2026-11-25）','',
              '## Material Passport','',
              '- academic-research-suite / experiment-agent：已完成结果的本地核验。',
              '- 状态：ANALYZED；未改论文，未重新运行实验。',
              '- 目的：研究基线与算法去留判断，不是新增正式实验矩阵。','',
              '## 1. 共同配置与研究基线','',
              '原树拓扑、128 GPU、4机架×4服务器×8 GPU；每GPU 4 MiB；Zipf 1.2；',
              '五份原始需求83/97/109/131/149。远端1/4槽、本地2槽，分离槽池；',
              '统一路由、网络容量、时延、信用和ACK机制。队列库仅修复未初始化计数器，',
              '原失败记录保留。本报告不把新分离槽池与旧共享槽池结果混合求均值。','',
              'FAST保留原机内balance、机间分解与流水线、目的端dispatch以及额外机内搬运；',
              '所有方法使用同一网络后端。FAST自身的逻辑依赖不会因为配置更多槽而自动消失。','',
              '| 远端槽 | 方法 | 相对FAST时间缩短 | 胜/平/负 | 有效配对 |',
              '|---:|---|---:|---:|---:|']
    for r in aggregates:
        report.append(f"| {r['slots']} | {r['method']} | {r['time_reduction_percent']:.2f}% | "
                      f"{r['wins']}/{r['ties']}/{r['losses']} | {r['pairs']} |")
    report += ['', '时间缩短=100×(1−1/几何平均加速比)，负数表示更慢；全部输入配对见fast-paired.csv。',
               '以下逐输入表单位ms；只有success结果有时间。','',
               '| 输入 | 槽 | Spreadout | FAST | 原Resource-Order | 大流优先 |',
               '|---:|---:|---:|---:|---:|---:|']
    indexed={(r['seed'],r['slots'],r['method']):r for r in rows}
    for seed in (83,97,109,131,149):
        for slots in (1,4):
            values=[]
            for method in ('spreadout','fast','leximax','large-first'):
                row=indexed.get((seed,slots,method),{})
                values.append(f"{row['delivery_ns']/1e6:.2f}" if row.get('status')=='success' else '未获有效结果')
            report.append(f'| {seed} | {slots} | '+' | '.join(values)+' |')
    if previous:
        comparable=[r for r in previous if 'same_delivery' in r]
        recovered=sum(r['previous_status']!='success' and r['current_status']=='success' for r in previous)
        report += ['', f"修复前后均成功的{len(comparable)}项中，{sum(r['same_delivery'] for r in comparable)}项完成时间逐纳秒相同；",
                   f'原失败项本轮有{recovered}项成功。详见backend-control.csv，不用修复本身的变化充当算法收益。']
    report += ['', '## 2. 两项小规模开发试验','',
               '下表均为树83、远端4槽/本地2槽同一需求。phase1是原第一阶段；',
               'window是按服务时间等级分窗；event按规划释放事件连续填槽。resource使用路径',
               '工作量选择，isolated/volume去掉选择中的共享资源项。它们均不拆消息、无执行barrier。','',
               '| 方法 | 通信时间（ms） | 相对原两阶段时间缩短 | 相对大流优先时间缩短 | 规划wall（s） |',
               '|---|---:|---:|---:|---:|']
    for r in pilots:
        if r['status']=='success':
            report.append(f"| {r['method']} | {r['delivery_ms']:.2f} | {r.get('reduction_vs_leximax',float('nan')):.2f}% | "
                          f"{r.get('reduction_vs_large-first',float('nan')):.2f}% | {r['planning_wall_s']:.2f} |")
        else:
            report.append(f"| {r['method']} | 失败 | — | — | — |")
    report += ['', 'phase1规划wall仅为读取已存计划后的导出/依赖图构造，不能当原第一阶段搜索时间。',
               '其它规划wall包含构造、导出与图构造；不是CPU内核计时。原规划成本另见',
               '`results/revision-planner-accounting-20261124/`。这些开发结果不足以证明跨输入收益。',
               '', '## 3. 返修材料衔接','',
               '- 研究对照：本报告的FAST配对结果；同网络不等于将不同算法执行依赖强行改成相同。',
               '- 算法细节：`revision_20261121/ALGORITHM_DETAILS_ZH.md`；规划成本：20阶段checkpoint及现有RSS。',
               '- 样本与离散程度：`results/revision-paired-final-20261124/`保留5输入、种子、逐输入结果。',
               '- 拓扑与并发：原360条件357成功，2失败和1中断不计时间，均保留；不是只有一个树拓扑。',
               '- 如收窄到单活动发送/接收模型，多槽优化可作未来工作，但已完成的敏感性结果应简要报告。',
               '- 这些是本地工作文件，不是另附投稿补充材料；论文及审稿回复尚未改写。']
    (args.output/'REPORT_ZH.md').write_text('\n'.join(report)+'\n')
    print(json.dumps(dict(fast=len(rows),pilots=len(pilots),output=str(args.output)),ensure_ascii=False))


if __name__=='__main__':
    main()
