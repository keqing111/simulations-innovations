"""Compile existing iteration results; no simulations and no best-case filtering."""
import argparse
import csv
import json
from pathlib import Path

from .diagnostics import analyze


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    base=Path(__file__).parents[1]/'results'
    specs=[('search-01-leaf-balanced','leaf-spine','balanced',7,'resource'),
           ('search-01-tree-zipf','tree','zipf',7,'resource'),
           ('search-01-leaf-zipf','leaf-spine','zipf',7,'resource'),
           ('search-02-leaf-balanced','leaf-spine','balanced',7,'no-resource'),
           ('search-02-tree-balanced','tree','balanced',7,'no-resource'),
           ('search-02-tree-zipf','tree','zipf',7,'no-resource'),
           ('search-02-leaf-zipf','leaf-spine','zipf',7,'no-resource'),
           ('gap-01-leaf-balanced','leaf-spine','balanced',7,'resource'),
           ('gap-01-tree-zipf','tree','zipf',7,'resource'),
           ('new-input-tree-seed11','tree','zipf',11,'no-resource'),
           ('new-input-leaf-seed11','leaf-spine','zipf',11,'no-resource')]
    pilot=list(csv.DictReader((base/'pilot-01/summary.csv').open()))
    new=json.loads((base/'new-input-baselines-seed11/summary.json').read_text());rows=[]
    for directory,topology,load,seed,initial in specs:
        root=base/directory;d=json.loads((root/'search.json').read_text())
        if d['status']!='completed':raise ValueError(f'unfinished search: {root}')
        baseline=(next(float(r['delivery_us'])*1000 for r in pilot if r['topology']==topology and r['load']==load and r['method']=='spreadout')
                  if seed==7 else next(r['delivery_ns'] for r in new if r['topology']==topology and r['method']=='spreadout'))
        row=dict(directory=directory,topology=topology,load=load,seed=seed,initial=initial,
                 neighborhood=d['neighborhood'],initial_us=d['initial_delivery_ns']/1000,
                 best_us=d['best_delivery_ns']/1000,spreadout_us=baseline/1000,
                 speedup_vs_spreadout=baseline/d['best_delivery_ns'],
                 reduction_vs_initial=1-d['best_delivery_ns']/d['initial_delivery_ns'],
                 evaluations=len(d['evaluations']),accepted=len(d['accepted']),stop=d['stop_reason'],
                 wall_s=d['wall_s'])
        rows.append(row)
    with (args.output/'search-summary.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    # All four cells of the orthogonal experiment, not just positive ones.
    orth=list(csv.DictReader((base/'orthogonal-01/summary.csv').open()));table=[]
    for topology in ('tree','leaf-spine'):
        for load in ('balanced','zipf'):
            cell=dict(topology=topology,load=load)
            for method in ('no-resource','anchor-only','fill-only','resource'):
                r=next(r for r in pilot+orth if r['topology']==topology and r['load']==load and r['method']==method)
                cell[method]=r['delivery_us']
            table.append(cell)
    with (args.output/'orthogonal-summary.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(table[0]));w.writeheader();w.writerows(table)
    # Event-backed tiny mechanism, not a general performance workload.
    mechanism=base/'mechanism-01/gap';state=json.loads((mechanism/'search.json').read_text())
    cases=[('Original receiver order',mechanism/'eval-0000'),
           ('Gap insertion (automatic)',mechanism/state['best_path'])]
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(2,1,figsize=(8,4.8),sharex=True,layout='constrained')
    colors=['#4477aa','#ee7733','#228833'];records=[]
    for ax,(label,root) in zip(axes,cases):
        summary,messages,resources=analyze(root)
        for row in messages:
            i=row['id'];records.append(dict(variant=label,**row))
            ax.barh(i,(row['data_ns']-row['start_ns'])/1000,left=row['start_ns']/1000,
                    color=colors[i],height=.45)
            if row['wait_for_sender_ns']>0:
                ax.plot([row['credit_arrive_ns']/1000,row['start_ns']/1000],[i,i],color='#999999',lw=2,ls=':')
        t=summary['delivery_ns']/1000;ax.axvline(t,color='black',lw=.8,ls='--')
        ax.set_title(f'{label}: {t:.3f} us',fontsize=10,loc='left')
        ax.set_yticks([0,1,2],['0 -> 2 (2 MiB)','0 -> 4 (128 KiB)','6 -> 4 (128 KiB)'])
        ax.invert_yaxis();ax.grid(axis='x',alpha=.2);ax.set_xlim(left=0)
    axes[-1].set_xlabel('Time since runtime begin (us)')
    fig.suptitle('Whole-message execution intervals; dotted: waiting for sender ACK',fontsize=11)
    fig.savefig(args.output/'mechanism-events.png',dpi=180);fig.savefig(args.output/'mechanism-events.svg');plt.close(fig)
    with (args.output/'mechanism-messages.csv').open('w') as f:
        w=csv.DictWriter(f,fieldnames=list(records[0]));w.writeheader();w.writerows(records)
    for directory in ('pilot-01/tree-zipf-resource','pilot-01/tree-zipf-no-resource',
                      'pilot-01/leaf-spine-balanced-resource','pilot-01/leaf-spine-balanced-no-resource',
                      'search-01-leaf-balanced/eval-0000','search-01-leaf-balanced/eval-0015'):
        summary,messages,resources=analyze(base/directory)
        tag=directory.replace('/','--')
        (args.output/f'{tag}-diagnosis.json').write_text(json.dumps(dict(summary=summary,messages=messages,resources=resources),indent=2)+'\n')
    print(json.dumps(rows,indent=2))


if __name__=='__main__':main()
