"""Validate paired runs and retain queue/tail evidence; never runs simulations."""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'revision_20261122')]
from run_study import read_plan,save
from revision_20261123.tail_comparison import load_events,account


def analyze(folder):
    manifest=json.loads((folder/'manifest.json').read_text())
    if not manifest['status'].startswith('completed'):raise ValueError('run still incomplete')
    rows={r['method']:r for r in manifest['rows']}
    good={k:r for k,r in rows.items() if r['status']=='success'}
    signatures={tuple(r[k] for k in ('backend_sha256','topology_sha256','routes_sha256',
                                    'simulation_config_sha256','physical_messages','physical_bytes'))
                for r in good.values()}
    if len(signatures)!=1:raise ValueError('network, backend, or payload differs across methods')
    plans={k:read_plan(folder/(k+'-plan')) for k in good}
    base=plans['large-first']
    events={}
    answer=dict(source=str(folder.resolve()),seed=manifest['seed'],load=manifest.get('load','zipf'),
                failed_methods={k:r for k,r in rows.items() if r['status']!='success'},rows=[])
    for k,r in good.items():
        if plans[k].messages!=base.messages:raise ValueError('unpaired matrix')
        if r['pool_mode']!='shared' or r['remote_slots']!=4:raise ValueError('different endpoint model')
        if max(r['peak_slots'].values())>4:raise ValueError('slot limit violated')
        events[k],_,_=load_events(folder/k)
    largest=max(f.bytes for f in base.messages)
    base_tail=min(k for k,f in events['large-first'].items() if f['data_ready']==good['large-first']['delivery_ns'])
    for k,r in good.items():
        fs=events[k];big=[f for f in fs.values() if f['bytes']==largest]
        tail=min(pair for pair,f in fs.items() if f['data_ready']==r['delivery_ns'])
        answer['rows'].append(dict(method=k,delivery_ms=r['delivery_ns']/1e6,
            reduction_vs_lpt_percent=100*(1-r['delivery_ns']/good['large-first']['delivery_ns']),
            reduction_vs_spreadout_percent=100*(1-r['delivery_ns']/good['spreadout']['delivery_ns'])
                 if 'spreadout' in good else None,
            preparation_s=r.get('preparation_s'),order_generation_s=r.get('order_generation_s'),
            changed_send_predecessors=sum(plans[k].send_after[i]!=base.send_after[i] for i in base.order),
            changed_receive_predecessors=sum(plans[k].receive_after[i]!=base.receive_after[i] for i in base.order),
            largest_message_bytes=largest,largest_message_count=len(big),
            largest_message_last_start_ms=max(f['data_release'] for f in big)/1e6,
            largest_message_last_delivery_ms=max(f['data_ready'] for f in big)/1e6,
            tail=fs[tail],original_lpt_tail=fs[base_tail],
            tail_accounting_ns=account(events['large-first'],fs,tail)))
    return answer


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--run',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.output.exists():raise FileExistsError(args.output)
    result=analyze(args.run);save(args.output,result)
    for r in result['rows']:
        print(r['method'],round(r['delivery_ms'],4),round(r['reduction_vs_lpt_percent'],2),
              r['changed_send_predecessors'],r['changed_receive_predecessors'])


if __name__=='__main__':main()
