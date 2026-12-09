"""Report all completed cover checks, including regressions, from saved ns-3 events."""
import argparse
import csv
import json
import re
import hashlib
import math
from collections import defaultdict
from pathlib import Path

from .diagnostics import analyze,merge_intervals
from .cover import initial_cover,dependency_bound,isolated_costs
from .benchmark import network_for
from .model import Message,Plan


def study_table(base,output):
    """Normalize completed main/ablation cases; verify demands and network parity.

    Repeated runs and certified identical plans are NOT independent samples.
    Failed/incomplete runs never supply a communication time.
    """
    methods={'spreadout','spreadout-server','no-resource','small-first','large-first',
             'cover-capacity','cover-joint','cover-dependency','cover-template',
             'partial-joint-greedy','partial-joint-cyclic','partial-replay-greedy',
             'seed-unaligned','seed-resource-fill','partial-joint-unaligned','partial-joint-resource-fill'}
    rows={};conditions={};audited={}
    def digest(value):return hashlib.sha256(value.encode()).hexdigest()
    def add(n,top,load,seed,kib,profile,method,path,planning_ms,evidence='direct_run'):
        path=Path(path)
        if not (path/'result.json').exists():return
        result=json.loads((path/'result.json').read_text())
        if result['status']!='success':return
        p=json.loads((path/'plan.json').read_text());key=(n,top,load,seed,kib,profile)
        payload=digest(json.dumps(p['messages'],sort_keys=True,separators=(',',':')))
        conf='\n'.join(line for line in (path/'ns3.conf').read_text().splitlines() if '/' not in line)
        fingerprint=(payload,digest((path/'topology.txt').read_text()),
            digest('\n'.join(sorted((path/'routes.csv').read_text().splitlines()))),digest(conf),
            tuple(sorted(result['backend_sha256'].items())))
        if key in conditions and conditions[key]!=fingerprint:raise ValueError(f'comparison inputs differ: {key}, {path}')
        conditions[key]=fingerprint
        plan=Plan.from_order([Message(**f) for f in p['messages']],p['order'])
        queues=digest(repr(plan.dependency_key()))
        record=dict(gpus=n,topology=top,load=load,seed=seed,kib_per_rank=kib,profile=profile,method=method,
            delivery_us=result['delivery_ns']/1000,planning_ms=planning_ms,messages=len(p['messages']),
            payload_bytes=sum(f['bytes'] for f in p['messages']),evidence=evidence,path=str(path),
            demands_sha256=payload,queues_sha256=queues)
        identity=key+(method,)
        if identity in rows:
            old=rows[identity]
            if old['delivery_us']!=record['delivery_us'] or old['queues_sha256']!=queues:
                raise ValueError(f'duplicate method differs: {identity}, {old["path"]}, {path}')
            return
        if str(path) not in audited:
            summary,_,_=analyze(path)
            if summary['delivery_ns']!=result['delivery_ns']:raise ValueError('saved completion disagrees with events')
            audited[str(path)]=summary
        rows[identity]=record
    directories={base/name for name in ('readiness-32-01','readiness-128-4m-01','cover-heldout-input32-01',
        'cover-input32-4m-01','cover-input128-tree-4m-01','cover-input128-fastgreedy-01')}
    directories.update(p for p in base.glob('joint-128-*') if p.is_dir())
    directories.update(p for p in base.glob('joint-32-shared-boundary-*') if p.is_dir())
    directories.update(p for p in base.glob('cover-transfer128-*') if p.is_dir())
    directories.update(p for p in base.glob('dependency-ablation-32-*') if p.is_dir())
    directories.update(p for p in base.glob('partial32-*') if p.is_dir())
    directories.update(p for p in base.glob('partial128-*') if p.is_dir())
    for directory in sorted(directories):
        if not (directory/'summary.csv').exists():continue
        with (directory/'summary.csv').open() as f:entries=list(csv.DictReader(f))
        for r in entries:
            if r['method'] in methods and r['status']=='success':
                add(int(r['gpus']),r['topology'],r['load'],int(r['seed']),int(r['kib_per_rank']),
                    r['profile'],r['method'],r['path'],float(r['planning_ms']))
    for root in sorted(list(base.glob('cover-32-*'))+list(base.glob('cover-128-*'))):
        if not root.is_dir() or not (root/'planning.json').exists():continue
        m=json.loads((root/'manifest.json').read_text())
        c=re.search(r'-(balanced|zipf)-s(\d+)-(\d+)k-',Path(m['input_plan']).parent.name)
        if not c:continue
        load,seed,kib=c.groups();args=(int(m['scale']),m['topology'],load,int(seed),int(kib),m['profile'])
        if m['rank_order']!='server':raise ValueError('study assumes server-interleaved initialization')
        d=json.loads((root/'planning.json').read_text())
        add(*args,'spreadout-server',root/'initial',None)
        add(*args,'cover-'+m.get('objective','capacity'),root/'final',d['planning_s']*1000)
        certificate=root/'joint-equivalence.json'
        if certificate.exists():
            proof=json.loads(certificate.read_text())
            if not proof['all_states_capacity_dominant'] or not proof['final_cover_matches']:raise ValueError('invalid equivalence certificate')
            add(*args,'cover-joint',root/'final',d['planning_s']*1000,'equivalent_plan_not_new_run')
    values=list(rows.values())
    if values:
        with (output/'study-completed.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=list(values[0]));w.writeheader();w.writerows(values)
    (output/'study-event-audit.json').write_text(json.dumps(list(audited.values()),indent=2)+'\n')
    for name,stats in comparison_tables(rows).items():
        if stats:
            with (output/(name+'.csv')).open('w') as f:
                w=csv.DictWriter(f,fieldnames=list(stats[0]));w.writeheader();w.writerows(stats)
    (output/'main-matrix.md').write_text(main_matrix_report(values),encoding='utf-8')
    (output/'partial-matrix.md').write_text(partial_matrix_report(values),encoding='utf-8')
    return len(values),len(audited)


def partial_matrix_report(rows):
    """Per-condition comparison, never replace the frozen full-cover method."""
    def key(r):return (int(r['gpus']),r['topology'],r['profile'],r['load'],int(r['seed']),int(r['kib_per_rank']))
    selected=sorted({key(r) for r in rows if r['method'].startswith('partial-')})
    methods=('spreadout','spreadout-server','no-resource','cover-joint',
             'partial-replay-greedy','partial-joint-greedy','partial-joint-cyclic')
    lines=['# 部分匹配开发与验证', '',
        '通信时间单位μs。贪心指独占时间贪心；重放只转换表示，不做优化。',
        '未运行/未完成不补零；各初始化是独立方法，不挑选仿真最快者作为一个算法。',
        '32GPU种子17及128GPU的31/47为开发输入；32GPU种子71为本轮实现后固定的首次留出验证。', '',
        '| GPU | 拓扑 | profile | 负载 | 种子 | KiB/卡 | 循环 | 交错循环 | 贪心 | 原完整联合 | 贪心转换重放 | 部分联合/贪心初始 | 部分联合/循环初始 |',
        '|---:|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    lookup={}
    for r in rows:
        k=key(r)+(r['method'],)
        if k in lookup:raise ValueError('duplicate partial comparison row')
        lookup[k]=r
    for condition in selected:
        values=[f"{float(lookup[condition+(m,)]['delivery_us']):.3f}" if condition+(m,) in lookup else '—' for m in methods]
        lines.append('| '+' | '.join([*(str(x) for x in condition),*values])+' |')
    seeds=('seed-unaligned','partial-joint-unaligned','seed-resource-fill','partial-joint-resource-fill')
    seed_conditions=sorted({key(r) for r in rows if r['method'] in seeds})
    if seed_conditions:
        lines+=['', '## 初始化消融', '',
                '关闭大小对齐：仍按独占时间选最长锚点，填充不再偏好相近大小。资源填充进一步按共享路径计价；不修改联合目标。', '',
                '| GPU | 拓扑 | profile | 负载 | 种子 | KiB/卡 | 关闭对齐/种子 | 关闭对齐/优化后 | 资源填充/种子 | 资源填充/优化后 |',
                '|---:|---|---|---|---:|---:|---:|---:|---:|---:|']
        for condition in seed_conditions:
            values=[f"{float(lookup[condition+(m,)]['delivery_us']):.3f}" if condition+(m,) in lookup else '—' for m in seeds]
            lines.append('| '+' | '.join([*(str(x) for x in condition),*values])+' |')
    lines+=['', '完整来源、规划时间与消息/队列指纹见[study-completed.csv](study-completed.csv)。',
            '主矩阵仍使用原完整覆盖联合方法，本表不覆盖或混入其结果。','']
    return '\n'.join(lines)


def comparison_tables(rows):
    """Never pool distinct physical capacity profiles into a traffic-seed mean."""
    groups={};transfer={}
    for identity,row in rows.items():
        if row['method'] not in ('cover-joint','cover-template'):continue
        key=identity[:-1]
        for method in ('spreadout','spreadout-server','no-resource','small-first','large-first','cover-capacity','cover-dependency','cover-template'):
            if method==row['method']:continue
            other=rows.get(key+(method,))
            if other is None:continue
            group=(row['gpus'],row['topology'],row['profile'],row['load'],row['kib_per_rank'],method)
            target=groups if row['method']=='cover-joint' else transfer
            target.setdefault(group,[]).append(other['delivery_us']/row['delivery_us'])
    tables={}
    for name,comparisons in (('study-comparisons',groups),('study-transfer-comparisons',transfer)):
        stats=[]
        for (n,top,profile,load,kib,reference),ratios in sorted(comparisons.items()):
            stats.append(dict(gpus=n,topology=top,profile=profile,load=load,kib_per_rank=kib,reference=reference,conditions=len(ratios),
                geometric_speedup=math.exp(sum(math.log(x) for x in ratios)/len(ratios)),
                wins=sum(x>1.001 for x in ratios),ties=sum(abs(x-1)<=.001 for x in ratios),losses=sum(x<.999 for x in ratios)))
        tables[name]=stats
    return tables


def main_matrix_report(study):
    """Render the frozen 12-condition matrix without partial-seed averages.

    Input must be the parity-checked, deduplicated output of study_table.
    A completed method is not an independent workload. Planning is separate.
    """
    methods=('spreadout','spreadout-server','no-resource','small-first','large-first','cover-joint')
    lookup={}
    for row in study:
        if (int(row['gpus'])!=128 or row['profile']!='heterogeneous' or row['load']!='zipf'
            or row['method'] not in methods):continue
        key=(row['topology'],int(row['kib_per_rank']),int(row['seed']),row['method'])
        if key in lookup:raise ValueError('matrix input must be deduplicated: '+str(key))
        lookup[key]=row
    lines=['# 固定主实验矩阵', '',
        '128 GPU（4机架×4服务器×8卡），Zipf 1.2；每行复用相同需求、固定路由和传输配置。',
        '下列通信时间单位为μs，越小越好。每卡规模是该卡全部目的端的总发送字节，不是每条流的大小。',
        '“待完成”不是零值。联合规划墙钟单列为秒，含检查点累计，不计入通信时间，也不是独占CPU基准。', '',
        '通信计时为最后data_ready减begin，含后端每消息8字节完成标记；ACK排空另计。', '',
        '| 拓扑 | MiB/卡 | 种子 | Spreadout | 服务器交错 | 独占时间贪心 | 短优先 | 长优先 | 联合 | 联合规划/s | 完成方法 |',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    complete=0;groups=[]
    for top in ('tree','leaf-spine'):
        for kib in (1024,4096):
            cases=[]
            for seed in (31,47,59):
                entries=[lookup.get((top,kib,seed,m)) for m in methods]
                count=sum(r is not None for r in entries);complete+=count==len(methods)
                times=[f"{float(r['delivery_us']):.3f}" if r else '待完成' for r in entries]
                joint=entries[-1];wall=joint.get('planning_ms') if joint else None
                seconds=f'{float(wall)/1000:.3f}' if wall not in (None,'') else '待完成'
                lines.append('| '+' | '.join([top,str(kib//1024),str(seed),*times,seconds,f'{count}/6'])+' |')
                if count==len(methods):cases.append(entries)
            groups.append((top,kib,cases))
    lines+=['',f'完整条件：{complete}/12。一个条件要求六种方法全部完成。', '',
        '## 三种子汇总', '',
        '加速比=对照时间÷联合时间，三种子取几何平均；只在该组3/3条件全部完成后计算。',
        '胜/平/负以0.1%为报告容差，不代表统计显著性。五种对照分别比较，不拼接事后最快方法。', '',
        '| 拓扑 | MiB/卡 | 完整条件 | 对照 | 几何平均加速比 | 胜/平/负 |',
        '|---|---:|---:|---|---:|---|']
    for top,kib,cases in groups:
        for index,method in enumerate(methods[:-1]):
            if len(cases)!=3:ratio=wins='待完成'
            else:
                values=[float(c[index]['delivery_us'])/float(c[-1]['delivery_us']) for c in cases]
                ratio=f'{math.exp(sum(map(math.log,values))/3):.4f}×'
                wins='/'.join(str(sum(test(x) for x in values)) for test in
                              (lambda x:x>1.001,lambda x:abs(x-1)<=.001,lambda x:x<.999))
            lines.append(f'| {top} | {kib//1024} | {len(cases)}/3 | {method} | {ratio} | {wins} |')
    lines+=['', '## 数据与边界', '',
        '逐方法路径、需求和队列指纹见[study-completed.csv](study-completed.csv)，事件检查见[study-event-audit.json](study-event-audit.json)。',
        '等容量上层、均衡、热门接收端、真实trace、模板迁移与网络随机子流均为独立控制，不并入此主矩阵。',
        'Spreadout为共同执行器上的GPU循环伙伴顺序，不是完整NCCL实现。表中没有FAST对照，不能据此宣称优于FAST。',
        '通信加速不含离线规划开销；所有方法均保留整条消息，实际依赖由SimAI/ns-3事件推进，无逻辑组全局barrier。', '']
    return '\n'.join(lines)


def port_intervals(root,selected):
    ports={};counts=defaultdict(int)
    for line in (root/'topology.txt').read_text().splitlines()[2:]:
        u,v,*_=line.split();u=int(u);v=int(v)
        for a,b in ((u,v),(v,u)):
            counts[a]+=1;ports[a,counts[a]]=(a,b)
    with (root/'commands.csv.events.csv').open() as f:
        begin=next(int(r['time_ns']) for r in csv.DictReader(f) if r['event']=='begin')
    intervals=defaultdict(list)
    with (root/'native_wan.csv').open() as f:
        for row in csv.DictReader(f):
            edge=ports[int(row['node_id']),int(row['port_id'])]
            if edge in selected and int(row['kind'])==0 and int(row['payload_bytes'])>0:
                start=int(row['start_ns'])-begin
                intervals[edge].append((start,start+int(row['duration_ns'])))
    return {e:merge_intervals(v) for e,v in intervals.items()}


def overlap(a,b):
    i=j=total=0
    while i<len(a) and j<len(b):
        total+=max(0,min(a[i][1],b[j][1])-max(a[i][0],b[j][0]))
        if a[i][1]<b[j][1]:i+=1
        else:j+=1
    return total


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    args.output.mkdir(parents=True,exist_ok=False)
    base=Path(__file__).parents[1]/'results';records=[]
    study_counts=study_table(base,args.output)
    baselines=[]
    for directory in ('readiness-32-01','readiness-128-4m-01','cover-heldout-input32-01',
                      'cover-input32-4m-01','cover-input128-tree-4m-01','cover-input128-leaf-4m-01',
                      'cover-input128-tree-greedy-01','cover-input128-fastgreedy-01'):
        path=base/directory/'summary.csv'
        if path.exists():
            with path.open() as f:baselines.extend(csv.DictReader(f))
    for root in sorted(list(base.glob('cover-32-*'))+list(base.glob('cover-128-*'))):
        if not (root/'planning.json').exists():continue
        d=json.loads((root/'planning.json').read_text())
        manifest=json.loads((root/'manifest.json').read_text())
        row=dict(case=root.name,objective=manifest.get('objective','capacity'),status=d['status'],
            planning_s=d['planning_s'],exchanges=len(d['history'])-1,
            proxy_initial_us=d['history'][0]['proxy_us'],proxy_final_us=d['history'][-1]['proxy_us'])
        if (root/'stop.json').exists():row['status']=json.loads((root/'stop.json').read_text())['status']
        data=json.loads(Path(manifest['input_plan']).read_text())
        net=network_for(manifest['topology'],manifest['scale'],manifest['profile'])
        costs=isolated_costs([Message(**f) for f in data['messages']],net)
        row['dependency_initial_us']=dependency_bound(initial_cover(d['rank_order']),costs)
        row['dependency_final_us']=dependency_bound(d['cover'],costs)
        for variant in ('initial','final'):
            path=root/variant/'result.json'
            r=json.loads(path.read_text()) if path.exists() else {}
            row[variant+'_us']=r.get('delivery_ns',0)/1000 if r.get('status')=='success' else None
        row['speedup']=row['initial_us']/row['final_us'] if row['initial_us'] and row['final_us'] else None
        condition=re.search(r'-(balanced|zipf|trace)-s(\d+)-(\d+)k-',Path(manifest['input_plan']).parent.name)
        for method in ('spreadout','no-resource'):
            found=None
            if condition:
                load,seed,kib=condition.groups()
                for r in baselines:
                    if (r['method']==method and r['status']=='success' and r['gpus']==manifest['scale']
                        and r['topology']==manifest['topology'] and r['profile']==manifest['profile']
                        and r['load']==load and r['seed']==seed and r['kib_per_rank']==kib):
                        saved=json.loads((Path(r['path'])/'plan.json').read_text())
                        if saved['messages']!=data['messages']:raise ValueError('baseline demands differ')
                        found=float(r['delivery_us'])
            row[method+'_us']=found
            row['speedup_vs_'+method]=found/row['final_us'] if found and row['final_us'] else None
        records.append(row)
    if records:
        with (args.output/'cover-cases.csv').open('w') as f:
            w=csv.DictWriter(f,fieldnames=list(records[0]));w.writeheader();w.writerows(records)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    # Target-scale study: show every preregistered seed, including missing cases.
    # Missing runs are blank, never zero-time bars or silently discarded seeds.
    with (args.output/'study-completed.csv').open() as f:study=list(csv.DictReader(f))
    selected_methods=[('spreadout','Spreadout'),('spreadout-server','Server-interleaved'),
        ('no-resource','Isolated-time greedy'),('small-first','Small-first'),
        ('large-first','Large-first'),('cover-joint','Joint cover descent')]
    fig,axes=plt.subplots(2,2,figsize=(11,7),layout='constrained',squeeze=False)
    for ri,kib in enumerate((1024,4096)):
        for ci,fabric in enumerate(('tree','leaf-spine')):
            ax=axes[ri,ci];counts=[]
            for index,seed in enumerate((31,47,59)):
                entries={r['method']:r for r in study if r['gpus']=='128' and r['topology']==fabric
                    and r['load']=='zipf' and int(r['seed'])==seed and int(r['kib_per_rank'])==kib
                    and r['profile']=='heterogeneous'}
                counts.append(sum(method in entries for method,_ in selected_methods))
                for mi,(method,label) in enumerate(selected_methods):
                    if method in entries:
                        ax.bar(index+(mi-2.5)*.13,float(entries[method]['delivery_us'])/1000,
                            width=.13,color=f'C{mi}',label=label if index==0 else None)
            ax.set_xticks(range(3),[f'Seed {s}\n{c}/6 complete' for s,c in zip((31,47,59),counts)])
            ax.set_title(f'128 GPUs, {fabric}, {kib//1024} MiB/rank',loc='left',fontsize=10)
            ax.set_ylabel('Collective completion (ms)');ax.set_ylim(bottom=0);ax.grid(axis='y',alpha=.15)
    from matplotlib.patches import Patch
    fig.legend(handles=[Patch(color=f'C{i}',label=label) for i,(_,label) in enumerate(selected_methods)],
        ncol=3,loc='outside upper center',fontsize=9)
    for ext in ('png','svg'):fig.savefig(args.output/f'joint-128-comparison.{ext}',dpi=180)
    plt.close(fig)
    # Objective ablation uses the SAME initialization, not ordinary GPU cyclic.
    # 128GPU dependency-only was not scheduled; it must not become a zero bar.
    ablation_methods=[('spreadout-server','Same initialization'),('cover-capacity','Capacity only'),
                      ('cover-dependency','Dependency only'),('cover-joint','Joint')]
    fig,axes=plt.subplots(3,1,figsize=(8.5,8.5),layout='constrained')
    for ax,(n,fabric,seeds) in zip(axes,[(32,'tree',(17,23,29,37,53)),
                                      (32,'leaf-spine',(17,23,29,37,53)),
                                      (128,'tree',(31,47,59))]):
        methods=[(m,label,i) for i,(m,label) in enumerate(ablation_methods)
                 if n==32 or m!='cover-dependency']
        labels=[]
        for index,seed in enumerate(seeds):
            entries={r['method']:r for r in study if int(r['gpus'])==n and r['topology']==fabric
                and r['profile']=='heterogeneous' and r['load']=='zipf'
                and int(r['seed'])==seed and int(r['kib_per_rank'])==1024}
            count=sum(m in entries for m,_,_ in methods)
            labels.append(f'Seed {seed}\n{count}/{len(methods)} complete')
            for mi,(method,label,color) in enumerate(methods):
                if method in entries:
                    ax.bar(index+(mi-(len(methods)-1)/2)*.18,
                        float(entries[method]['delivery_us'])/1000,width=.18,color=f'C{color}')
        ax.set_xticks(range(len(seeds)),labels)
        suffix='; dependency-only not scheduled' if n==128 else ''
        ax.set_title(f'{n} GPUs, {fabric}, 1 MiB/rank{suffix}',loc='left',fontsize=10)
        ax.set_ylabel('Collective time (ms)');ax.set_ylim(bottom=0);ax.grid(axis='y',alpha=.15)
    fig.legend(handles=[Patch(color=f'C{i}',label=label) for i,(_,label) in enumerate(ablation_methods)],
        loc='outside upper center',ncol=4,fontsize=9)
    for ext in ('png','svg'):fig.savefig(args.output/f'ablation-comparison.{ext}',dpi=180)
    plt.close(fig)
    edges=[(12,16),(13,16)];mechanism=[]
    fig,axes=plt.subplots(2,1,figsize=(8,4.6),sharex=True,layout='constrained')
    for ax,variant in zip(axes,['initial','exchanged']):
        root=base/'cover-mechanism-01'/variant
        summary,messages,resources=analyze(root);iv=port_intervals(root,edges)
        mechanism.append(dict(variant=variant,summary=summary,messages=messages,
            resources=resources,selected_links=edges,simultaneous_payload_service_ns=overlap(iv[edges[0]],iv[edges[1]])))
        for index,edge in enumerate(edges):
            ax.broken_barh([(s/1000,(e-s)/1000) for s,e in iv[edge]],
                          (index-.18,.36),facecolors=['#4477aa','#ee7733'][index])
        t=summary['delivery_ns']/1000;ax.axvline(t,color='black',ls='--',lw=.8)
        ax.set_yticks(range(2),['Rack 0 uplink (100G)','Rack 1 uplink (100G)'])
        ax.set_title(f'{variant}: collective delivery {t:.3f} us',loc='left',fontsize=10)
        ax.grid(axis='x',alpha=.2);ax.set_xlim(left=0)
    axes[-1].set_xlabel('Time from collective start (us)')
    fig.suptitle('Actual egress service of payload-bearing packets; no group barrier',fontsize=11)
    for ext in ('png','svg'):fig.savefig(args.output/f'cover-mechanism.{ext}',dpi=180)
    plt.close(fig)
    (args.output/'mechanism.json').write_text(json.dumps(mechanism,indent=2)+'\n')
    completed=[r for r in records if r['speedup'] is not None]
    if completed:
        fig,ax=plt.subplots(figsize=(max(9,len(completed)*.65),4.5),layout='constrained')
        positions=list(range(len(completed)))
        ax.bar([i-.18 for i in positions],[r['initial_us'] for r in completed],width=.36,label='Server-interleaved cyclic')
        ax.bar([i+.18 for i in positions],[r['final_us'] for r in completed],width=.36,label='Cover descent (objective labeled by case)')
        ax.set_xticks(positions,[r['case'].removeprefix('cover-').removesuffix('-01') for r in completed],rotation=25,ha='right',fontsize=8)
        ax.set_ylabel('SimAI collective completion (us)');ax.legend(fontsize=8);ax.set_ylim(bottom=0)
        for ext in ('png','svg'):fig.savefig(args.output/f'cover-cases.{ext}',dpi=180)
        plt.close(fig)
    # Fixed 1MiB/rank, 32GPU Zipf comparison: every declared seed, no filtering
    # by speedup. The legacy greedy method remains visible where it wins.
    fig,axes=plt.subplots(2,1,figsize=(8.2,6.2),layout='constrained')
    for ax,fabric in zip(axes,['tree','leaf-spine']):
        chosen=[]
        for seed in (17,23,29,37,53):
            match=[r for r in completed if r['case']==f'cover-32-{fabric}-zipf-s{seed}-joint-01']
            if match:chosen.append((seed,match[0]))
        for offset,(key,label) in enumerate([('spreadout_us','Spreadout'),('initial_us','Server-interleaved cyclic'),
                                           ('no-resource_us','Isolated-time greedy'),('final_us','Joint cover descent')]):
            points=[(i,row[key]) for i,(_,row) in enumerate(chosen) if row[key] is not None]
            ax.bar([i+(offset-1.5)*.2 for i,v in points],[v for i,v in points],width=.2,label=label)
        ax.set_xticks(range(len(chosen)),[f'Seed {s}' for s,r in chosen])
        ax.set_title(f'{fabric}: 32 GPUs, Zipf 1.2, 1 MiB/rank',loc='left',fontsize=10)
        ax.set_ylabel('Collective time (us)');ax.set_ylim(bottom=0);ax.grid(axis='y',alpha=.15)
    axes[0].legend(fontsize=8,ncol=2,loc='upper left',bbox_to_anchor=(0,1.29))
    for ext in ('png','svg'):fig.savefig(args.output/f'joint-32-comparison.{ext}',dpi=180)
    plt.close(fig)
    print(json.dumps(dict(cover_cases=len(records),study_rows=study_counts[0],audited_runs=study_counts[1],output=str(args.output))))


if __name__=='__main__':main()
