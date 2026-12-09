"""Collect ALL completed readiness development cases, including regressions."""
import argparse
import csv
import json
from pathlib import Path

from .benchmark import network_for
from .diagnostics import demand_bounds
from .model import Message,Plan
from .search import read_events


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    base=Path(__file__).parents[1]/'results';rows=[];bounds=[]
    names=['readiness-01','readiness-tail-01','readiness-finish-01','readiness-32-01',
           'readiness-128-01','readiness-128-4m-01','trace-qwen-prefill12-01',
           'cyclic-map-128-01','cyclic-map-trace-01','shared-popularity-32-01']
    for name in names:
        source=base/name/'summary.csv'
        if not source.exists():raise ValueError(f'missing summary {source}')
        for r in csv.DictReader(source.open()):
            r['batch']=name;rows.append(r)
            if r['status']!='success':continue
            directory=Path(__file__).parents[1]/r['path']
            raw=json.loads((directory/'plan.json').read_text())
            plan=Plan.from_order([Message(**f) for f in raw['messages']],raw['order'])
            scale='pilot' if int(r['gpus'])==16 else r['gpus']
            net=network_for(r['topology'],scale,'heterogeneous');b=demand_bounds(plan.messages,net)
            observed=float(r['delivery_us'])
            if b['lower_bound_us']>observed+1e-3:raise ValueError('derived bound exceeds observed completion')
            events=read_events(directory)
            begin=min(events[i,'credit_send'] for i in plan.order)
            extra=[events[i,'data_release']-max(events.get((plan.send_after[i],'ack_done'),begin),events[i,'credit_arrive']) for i in plan.order]
            bounds.append(dict(path=r['path'],messages=len(plan.messages),network_bytes=sum(f.bytes for f in plan.messages),
                density=len(plan.messages)/(net.gpu_count*(net.gpu_count-1)),
                max_extra_release_wait_ns=max(extra,default=0),**b))
    keys=list(dict.fromkeys(k for r in rows for k in r))
    for name,data,fields in [('all-cases.csv',rows,keys),('bounds-and-gates.csv',bounds,list(bounds[0]))]:
        with (args.output/name).open('w') as f:
            w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(data)
    # Experimental searches are a separate table: evaluations != new workloads.
    searches=[]
    for name in ('duplex-32-tree-01','duplex-32-leaf-spine-01','promotion-leaf-seed7-01','promotion-leaf-seed11-01',
                 'resource-promotion-seed7-01','resource-promotion-seed11-01','promotion-trace128-01','send-gap-mechanism-01'):
        d=json.loads((base/name/'search.json').read_text())
        if d['status']!='completed':raise ValueError(f'unfinished search {name}')
        searches.append(dict(batch=name,initial_us=d['initial_delivery_ns']/1000,best_us=d['best_delivery_ns']/1000,
            accepted=len(d['accepted']),evaluations=len(d['evaluations']),stop=d['stop_reason'],wall_s=d['wall_s']))
    with (args.output/'searches.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(searches[0]));w.writeheader();w.writerows(searches)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(1,2,figsize=(10,3.8),layout='constrained')
    methods=['spreadout','no-resource','ready','ready-isolated','ready-no-align']
    labels=['Cyclic','Old isolated grouping','Readiness + sharing','Readiness isolated','No alignment']
    colors=['#999999','#aa4499','#4477aa','#228833','#ccbb44']
    for ax,topology in zip(axes,['tree','leaf-spine']):
        for m,(method,label,color) in enumerate(zip(methods,labels,colors)):
            ys=[float(next(r['delivery_us'] for r in rows if r['batch']=='readiness-32-01' and r['topology']==topology and r['load']==load and r['seed']==seed and r['method']==method))
                for load,seed in [('balanced','17'),('zipf','17'),('zipf','23')]]
            ax.bar([i+(m-2)*.15 for i in range(3)],ys,width=.14,label=label,color=color)
        ax.set_xticks(range(3),['Balanced','Zipf 17','Zipf 23']);ax.set_ylabel('SimAI completion (us)')
        ax.set_title(topology+'; 32 GPUs, 8 GPUs/server');ax.set_ylim(bottom=0);ax.grid(axis='y',alpha=.2)
    handles,legend_labels=axes[0].get_legend_handles_labels()
    fig.legend(handles,legend_labels,loc='upper center',bbox_to_anchor=(.5,1.09),ncol=5,fontsize=8)
    fig.savefig(args.output/'32gpu-comparison.png',dpi=180,bbox_inches='tight');fig.savefig(args.output/'32gpu-comparison.svg',bbox_inches='tight');plt.close(fig)
    fig,ax=plt.subplots(figsize=(8.5,3.8),layout='constrained')
    cases=[('Zipf 1 MiB','zipf','1024'),('Zipf 4 MiB','zipf','4096'),('Trace-derived','trace','0')]
    for m,(method,label) in enumerate([('spreadout','Cyclic'),('ready','Readiness + sharing'),('spreadout-rack','Rack-interleaved cyclic'),('spreadout-server','Server-interleaved cyclic')]):
        xs=[];ys=[]
        for i,(_,load,kib) in enumerate(cases):
            match=[r for r in rows if r['gpus']=='128' and r['load']==load and r['kib_per_rank']==kib and r['method']==method]
            if match:xs.append(i+(m-1.5)*.18);ys.append(float(match[0]['delivery_us'])/1000)
        ax.bar(xs,ys,width=.17,label=label)
    ax.set_xticks(range(3),[c[0] for c in cases]);ax.set_ylabel('SimAI completion (ms)');ax.set_ylim(bottom=0)
    ax.set_title('128 GPUs: target-scale checks, including negative results')
    ax.legend(fontsize=8);ax.grid(axis='y',alpha=.2)
    fig.savefig(args.output/'128gpu-comparison.png',dpi=180);fig.savefig(args.output/'128gpu-comparison.svg');plt.close(fig)
    print(json.dumps(dict(completed_cases=len(rows),searches=searches,max_extra_release_wait_ns=max(b['max_extra_release_wait_ns'] for b in bounds)),indent=2))


if __name__=='__main__':main()
