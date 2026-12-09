"""Audit paired window-order experiments against exact retained base plans."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'revision_20261122')]
from run_study import read_plan,save
from four_slot_20261130.coordinated import dependency_depth
from revision_20261123.fast_reference.build_backend import digest
from revision_20261123.tail_comparison import load_events,account


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',type=Path,action='append',required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.output.exists():raise FileExistsError(args.output)
    base=ROOT/'results/four-slot-coordinated-20261130'
    previous=json.loads((base/'manifest.json').read_text())
    prior={r['case']:r for r in previous['rows']}
    rows=[];seen=set()
    for root in args.run:
        m=json.loads((root/'manifest.json').read_text())
        if not m['status'].startswith('completed'):raise ValueError('run incomplete')
        for name,sha in m['code_sha256'].items():
            if digest(root/name)!=sha:raise ValueError('source snapshot changed')
        for r in m['rows']:
            case=r['case']
            if case in seen:raise ValueError('duplicate condition')
            seen.add(case)
            if r['status'] not in ('success','reused'):
                rows.append(dict(case=case,status=r['status'],error=r.get('error')));continue
            old=read_plan(base/(case+'-plan'));new=read_plan(root/(case+'-plan'))
            if old.messages!=new.messages:raise ValueError('changed demand')
            n=128
            def groups(plan):return {tuple(plan.order[i:i+n]) for i in range(0,len(plan.order),n)}
            if groups(old)!=groups(new):raise ValueError('changed matching contents')
            if dependency_depth(old)!=dependency_depth(new):raise ValueError('changed order depth')
            for field in ('backend_sha256','topology_sha256','routes_sha256','simulation_config_sha256',
                          'physical_messages','physical_bytes','pool_mode'):
                if r[field]!=prior[case][field]:raise ValueError('unpaired '+field)
            if max(r['peak_slots'].values())>4:raise ValueError('slot limit violated')
            source=base/case if r['status']=='reused' else root/case
            ev,_,delivery=load_events(source);old_ev,_,_=load_events(base/case)
            if delivery!=r['delivery_ns']:raise ValueError('events disagree with result')
            tail=min(k for k,f in ev.items() if f['data_ready']==delivery)
            original_source=Path(prior[case]['source'])
            spread=json.loads((original_source/'spreadout/result.json').read_text())
            lpt=json.loads((original_source/'large-first/result.json').read_text())
            rows.append(dict(case=case,status=r['status'],result_path=str(source.resolve()),
                delivery_ms=delivery/1e6,coordinated_ms=prior[case]['delivery_ns']/1e6,
                spreadout_ms=spread['delivery_ns']/1e6,lpt_ms=lpt['delivery_ns']/1e6,
                reduction_vs_spreadout_percent=100*(1-delivery/spread['delivery_ns']),
                reduction_vs_lpt_percent=100*(1-delivery/lpt['delivery_ns']),
                reduction_vs_coordinated_percent=100*(1-delivery/prior[case]['delivery_ns']),
                proxy_before_us=r['proxy_before_us'],proxy_after_us=r['proxy_after_us'],
                swaps=r['swaps'],passes=r['passes'],tail=ev[tail],
                tail_accounting_ns=account(old_ev,ev,tail)))
    save(args.output,dict(conditions=len(rows),rows=rows))
    print('Audited',len(rows),'conditions')


if __name__=='__main__':main()
