"""Audit all ten XOR controls and compare with the frozen five-input cohort."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from collections import defaultdict

from resource_order.diagnostics import analyze
from resource_order.pairwise_control import normalized_config, pairwise_xor
from resource_order.benchmark import network_for
from resource_order.model import Message
from resource_order.scheduler import interleaved_ranks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('choose a fresh output directory')
    read = lambda p: json.loads(Path(p).read_text())
    manifest = read(args.runs/'manifest.json')
    source = Path(manifest['source_table'])
    if hashlib.sha256(source.read_bytes()).hexdigest() != manifest['source_table_sha256']:
        raise ValueError('source table changed')
    with source.open() as f:
        old = [r for r in csv.DictReader(f) if r['cohort']=='held-out']
    runs = read(args.runs/'results.json')
    expected = {(s,m) for s in manifest['seeds'] for m in manifest['methods']}
    if len(runs)!=len(expected) or {(r['seed'],r['method']) for r in runs}!=expected:
        raise ValueError('ten-cell experiment is not complete')
    net = network_for('tree','128','heterogeneous')
    for r in runs:
        path, ref = Path(r['path']), Path(r['reference'])
        result, reference = read(path/'result.json'), read(ref/'result.json')
        if r['status']!='success' or result['status']!='success' or result['returncode']!=0:
            raise ValueError('failed run must be reported separately: '+str(path))
        if result['backend_sha256']!=reference['backend_sha256']:
            raise ValueError('backend mismatch')
        for name in ('topology.txt','routes.csv','workload.txt'):
            if (path/name).read_bytes()!=(ref/name).read_bytes():
                raise ValueError('input mismatch: '+name)
        if normalized_config(path/'ns3.conf')!=normalized_config(ref/'ns3.conf'):
            raise ValueError('transport mismatch')
        plan = read(path/'plan.json')
        if plan['messages']!=read(ref/'plan.json')['messages']:
            raise ValueError('payload mismatch')
        messages = tuple(Message(**f) for f in plan['messages'])
        order = interleaved_ranks(net,across_racks=False) if r['method'].endswith('server') else None
        rebuilt = pairwise_xor(messages,128,order)
        if list(rebuilt.order)!=plan['order']:
            raise ValueError('partner order mismatch')
        observed,_,_ = analyze(path)
        if observed['delivery_ns']!=result['delivery_ns'] or r['delivery_ns']!=result['delivery_ns']:
            raise ValueError('event timing mismatch')
    rows=[]; characteristics=[]
    for seed in manifest['seeds']:
        values={r['method']:int(r['delivery_ns']) for r in old if int(r['seed'])==seed}
        xor={r['method']:r['delivery_ns'] for r in runs if r['seed']==seed}
        simple=('spreadout','spreadout-server','no-resource','small-first','large-first')
        best5=min(values[m] for m in simple)
        best7=min(best5,*xor.values())
        rows.append(dict(seed=seed,new_ns=values['leximax'],old_ns=values['cover-joint'],
                         best5_ns=best5,best7_ns=best7,**xor))
        ref=Path(next(r['reference'] for r in runs if r['seed']==seed))
        messages=[Message(**f) for f in read(ref/'plan.json')['messages']]
        send=defaultdict(int); receive=defaultdict(int)
        for f in messages:
            send[f.src]+=f.bytes;receive[f.dst]+=f.bytes
        work=sorted(net.work_us(messages).values(),reverse=True)
        characteristics.append(dict(seed=seed,total_MiB=sum(send.values())/2**20,
            min_send_MiB=min(send.values())/2**20,max_send_MiB=max(send.values())/2**20,
            max_receive_over_mean=max(receive.values())/(sum(receive.values())/128),
            second_resource_over_first=work[1]/work[0]))
    gm=lambda values:math.exp(sum(math.log(v) for v in values)/len(values))
    stats={key:gm([r[key]/r['new_ns'] for r in rows])
           for key in ('old_ns','best5_ns','best7_ns',*manifest['methods'])}
    args.output.mkdir(parents=True)
    (args.output/'summary.json').write_text(json.dumps(dict(rows=rows,speedup_geomean=stats,
        workload_characteristics=characteristics,
        audit='Ten exact paired inputs, configs, backend fingerprints, XOR orders, and event completions checked.',
        scope='Same five frozen algorithm-validation inputs; not new independent seeds.'),indent=2)+'\n')
    lines=['# XOR 配对顺序补充对照（2026-11-18）','',
           '固定算法；同一五份输入：128 GPU（4机架×4服务器×8卡），异构多级树，',
           '每卡4 MiB、Zipf 1.2，各发送端独立打乱目的端排名。完整消息不拆分，固定路由，',
           '共同的接收信用/ACK执行器，无全局barrier。所有数字为最后真实数据交付时间。','',
           '| 种子 | 新算法/ms | 旧联合/ms | 原五基线最快/ms | XOR/ms | 服务器交错XOR/ms | 七基线最快/新算法 |',
           '|---|---:|---:|---:|---:|---:|---:|']
    for r in rows:
        vals=[f"{r[k]/1e6:.6f}" for k in ('new_ns','old_ns','best5_ns',*manifest['methods'])]
        lines.append('| '+ ' | '.join([str(r['seed']),*vals,f"{r['best7_ns']/r['new_ns']:.4f}×"] )+' |')
    lines += ['',f"新算法相对七基线逐输入最快者的几何平均加速比（基线时间/新算法时间）：{stats['best7_ns']:.6f}×。",
              f"新算法相对新增XOR/交错XOR分别为：{stats['pairwise-xor']:.6f}× / {stats['pairwise-xor-server']:.6f}×。",'',
              '七基线取最小值仅为保守的比较包络，不是另一个可部署调度器。',
              'XOR是已发表的伙伴次序规则，不代表完整STAR-MPI库的性能。服务器交错编号在运行前固定，非结果择优。',
              '十次均成功；消息、拓扑、路由、传输参数、后端指纹、顺序及事件时间逐项核查。',
              '这是给已有输入补对照，不增加独立输入数量，也不替代现代综合器的比较。',
              '规划时间与通信时间分开；本轮不重测主算法规划时间，不据此声称在线收益。','',
              '负载边界：各发送端总量严格相同，倾斜发生在通信对大小和接收总量，不能称为发送端负载倾斜。',
              '以下最重/次重资源可能处于同一路径；接近不证明它们相互独立。','',
              '| 种子 | 总量/MiB | 最大接收总量/平均 | 次重资源工作量/最重 |',
              '|---|---:|---:|---:|']
    for c in characteristics:
        lines.append(f"| {c['seed']} | {c['total_MiB']:.0f} | {c['max_receive_over_mean']:.3f} | {c['second_resource_over_first']:.4f} |")
    lines += ['',
              '来源：STAR-MPI (ICS 2006), §3.1：https://www.cs.fsu.edu/~xyuan/paper/06ics.pdf','',
              '![补充对照](completion.png)']
    (args.output/'REPORT.md').write_text('\n'.join(lines)+'\n')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,ax=plt.subplots(figsize=(8,3.5))
    keys=('new_ns','best5_ns','pairwise-xor','pairwise-xor-server')
    labels=('Refinement','Best previous five','Pairwise-XOR','Interleaved XOR')
    for j,(key,label) in enumerate(zip(keys,labels)):
        ax.bar([i+(j-1.5)*.19 for i in range(5)],[r[key]/1e6 for r in rows],.19,label=label)
    ax.set_xticks(range(5),[str(r['seed']) for r in rows]);ax.set_xlabel('Frozen validation input seed')
    ax.set_ylabel('All-to-Allv completion (ms)');ax.set_ylim(0,6)
    ax.legend(ncol=2,fontsize=8);ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
    fig.tight_layout();fig.savefig(args.output/'completion.png',dpi=180);plt.close(fig)
    print(json.dumps(stats,indent=2))


if __name__=='__main__':
    main()
