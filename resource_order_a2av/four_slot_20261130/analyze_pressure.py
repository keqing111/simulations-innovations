"""Validate the frozen six-condition matrix and summarize paired timings."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'revision_20261122')]
from run_study import read_plan,save
from four_slot_20261130.coordinated import dependency_depth
from revision_20261123.fast_reference.build_backend import digest
from revision_20261123.tail_comparison import load_events


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',type=Path,required=True)
    args=p.parse_args();root=args.run.resolve();out=root/'analysis.json'
    if out.exists():raise FileExistsError(out)
    manifest=json.loads((root/'manifest.json').read_text())
    if not manifest['status'].startswith('completed'):raise ValueError('matrix incomplete')
    expected={(c['seed'],c['mib'],c['shared_percent'],m) for c in manifest['cells'] for m in manifest['methods']}
    actual={(r['seed'],r['mib'],r['shared_percent'],r['method']) for r in manifest['rows']}
    if expected!=actual or len(actual)!=len(manifest['rows']):raise ValueError('condition coverage differs')
    for name,sha in manifest['code_sha256'].items():
        if digest(root/'source'/Path(name).name)!=sha:raise ValueError('source snapshot mismatch')
    grouped=defaultdict(dict)
    for row in manifest['rows']:grouped[row['case']][row['method']]=row
    output=dict(status=manifest['status'],conditions=len(grouped),rows=[],failed=[])
    for case,methods in grouped.items():
        stats=json.loads((root/case/'input_stats.json').read_text())
        if any(r['status']!='success' for r in methods.values()):
            output['failed'].append(dict(case=case,methods=methods));continue
        signatures={tuple(r[k] for k in ('backend_sha256','topology_sha256','routes_sha256',
            'simulation_config_sha256','physical_messages','physical_bytes','pool_mode','demand_sha256'))
            for r in methods.values()}
        if len(signatures)!=1:raise ValueError('unpaired matrix/configuration')
        raw=json.loads((root/case/'demand.json').read_text());expected_messages={(f['src'],f['dst']):f['bytes'] for f in raw}
        for method,row in methods.items():
            events,_,delivery=load_events(root/case/method)
            if {k:f['bytes'] for k,f in events.items()}!=expected_messages:raise ValueError('unpaired event payload')
            if delivery!=row['delivery_ns']:raise ValueError('event time differs from summary')
            if row['remote_slots']!=4 or row['pool_mode']!='shared' or max(row['peak_slots'].values())>4:
                raise ValueError('wrong slot model')
            plan=read_plan(root/case/(method+'-plan'))
            output['rows'].append(dict(case=case,method=method,mib=row['mib'],shared_percent=row['shared_percent'],
                delivery_ms=delivery/1e6,order_generation_s=row['order_generation_s'],
                dependency_depth=dependency_depth(plan),senders_started_by_10us=row['senders_started_by_10us'],
                reduction_vs_spreadout_percent=100*(1-delivery/methods['spreadout']['delivery_ns']),
                reduction_vs_lpt_percent=100*(1-delivery/methods['large-first']['delivery_ns']),**stats))
    save(out,output)
    for r in output['rows']:
        print(r['case'],r['method'],round(r['delivery_ms'],4),r['dependency_depth'],r['senders_started_by_10us'],
              round(r['reduction_vs_spreadout_percent'],2),round(r['reduction_vs_lpt_percent'],2))


if __name__=='__main__':main()
