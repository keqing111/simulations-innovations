"""Summarize paired retained timings and endpoint readiness for iteration two."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'revision_20261122')]
from run_study import read_plan,save
from revision_20261123.tail_comparison import load_events,account


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True)
    args=parser.parse_args();root=args.run.resolve()
    manifest=json.loads((root/'manifest.json').read_text())
    if not manifest['status'].startswith('completed'):raise ValueError('run not complete')
    out=root/'analysis.json'
    if out.exists():raise FileExistsError(out)
    output=dict(cases={},failed_rows=[r for r in manifest['rows'] if r['status']!='success'])
    for row in manifest['rows']:
        if row['status']!='success':continue
        case=row['case'];source=Path(row['source']);method=row['method']
        old=json.loads((source/'manifest.json').read_text())
        baseline={r['method']:r for r in old['rows'] if r['status']=='success'}
        base_plan=read_plan(source/'large-first-plan')
        old_events,_,_=load_events(source/'large-first')
        plan=read_plan(root/case/(method+'-plan'))
        if plan.messages!=base_plan.messages:raise ValueError('input changed')
        fs,_,end=load_events(root/case/method)
        tail=min(k for k,f in fs.items() if f['data_ready']==end)
        if case not in output['cases']:
            initial=[]
            for k,r in baseline.items():
                e,_,_=load_events(source/k)
                initial.append(dict(method=k,delivery_ms=r['delivery_ns']/1e6,
                    senders_started_by_10us=len({f['src'] for f in e.values() if f['data_release']<=10000})))
            output['cases'][case]=dict(source=str(source),baseline=initial,candidates=[])
        output['cases'][case]['candidates'].append(dict(method=method,delivery_ms=end/1e6,
            reduction_vs_lpt_percent=100*(1-end/baseline['large-first']['delivery_ns']),
            reduction_vs_spreadout_percent=100*(1-end/baseline['spreadout']['delivery_ns']),
            order_generation_s=row['order_generation_s'],
            senders_started_by_10us=len({f['src'] for f in fs.values() if f['data_release']<=10000}),
            changed_send_predecessors=sum(plan.send_after[i]!=base_plan.send_after[i] for i in plan.order),
            changed_receive_predecessors=sum(plan.receive_after[i]!=base_plan.receive_after[i] for i in plan.order),
            tail=fs[tail],tail_accounting_ns=account(old_events,fs,tail)))
    save(out,output)
    for case,details in output['cases'].items():
        for r in details['candidates']:
            print(case,r['method'],round(r['delivery_ms'],4),
                  round(r['reduction_vs_lpt_percent'],2),round(r['reduction_vs_spreadout_percent'],2),
                  round(r['order_generation_s'],2),r['senders_started_by_10us'])


if __name__=='__main__':main()
