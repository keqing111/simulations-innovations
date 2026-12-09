"""Paired successful common-executor results; failed cells never get timings."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from collections import defaultdict

EXECUTOR_FIELDS=('backend_sha256','libraries','pool_mode','local_slots',
                 'simulation_config_sha256','topology_sha256','routes_sha256')


def checked_row(row):
    """Preparation failures have no transport result; never invent one."""
    path=Path(row['path'])/'result.json'
    if not path.exists():
        if row['status'] not in ('failed','unavailable') or not row.get('error'):
            raise ValueError('missing raw result for non-failure')
        result=dict(row,record_origin='controller-only-failure')
        result.pop('delivery_ns',None);result.pop('ack_drain_ns',None)
        return result
    raw=json.loads(path.read_text())
    if raw['status']!='success':
        raw.pop('delivery_ns',None);raw.pop('ack_drain_ns',None)
    for key in ('status','delivery_ns',*EXECUTOR_FIELDS):
        if raw.get(key)!=row.get(key):raise ValueError('manifest differs from raw result: '+key)
    return dict(row,record_origin='transport-result')


def summarize(rows):
    indexed={}
    for row in rows:
        key=(row['seed'],row['slots'],row['method'])
        if key in indexed:raise ValueError('duplicate condition')
        indexed[key]=row
    paired=[];groups=defaultdict(list);contracts={}
    for (seed,slots,method),row in indexed.items():
        if method=='fast' or row['status']!='success':continue
        ref=indexed.get((seed,slots,'fast'))
        if not ref or ref['status']!='success':continue
        for key in EXECUTOR_FIELDS:
            if row.get(key)!=ref.get(key):raise ValueError('incompatible executor: '+key)
        contract={key:row.get(key) for key in EXECUTOR_FIELDS}
        group_key=(slots,method)
        if group_key in contracts and contracts[group_key]!=contract:
            raise ValueError('cannot pool different executor versions across inputs')
        contracts[group_key]=contract
        a,b=ref['delivery_ns'],row['delivery_ns']
        if min(a,b)<=0:raise ValueError('nonpositive successful completion time')
        pair=dict(seed=seed,slots=slots,method=method,fast_ns=a,method_ns=b,
                  speedup=a/b,time_reduction_percent=100*(1-b/a))
        paired.append(pair);groups[slots,method].append(pair)
    summary=[]
    for (slots,method),pairs in sorted(groups.items()):
        gm=math.exp(sum(math.log(p['speedup']) for p in pairs)/len(pairs))
        summary.append(dict(slots=slots,method=method,pairs=len(pairs),
            wins=sum(p['method_ns']<p['fast_ns'] for p in pairs),
            ties=sum(p['method_ns']==p['fast_ns'] for p in pairs),
            losses=sum(p['method_ns']>p['fast_ns'] for p in pairs),
            geomean_speedup=gm,time_reduction_percent=100*(1-1/gm)))
    return paired,summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifests',nargs='+',type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args();rows=[];sources={}
    for path in args.manifests:
        data=json.loads(path.read_text())
        if data['status'] not in ('completed','completed-with-failures','acceptance-failed'):
            raise ValueError('source is not terminal')
        sources[str(path.resolve())]=hashlib.sha256(path.read_bytes()).hexdigest()
        for row in data['rows']:
            rows.append(dict(checked_row(row),source=str(path)))
    paired,summary=summarize(rows)
    args.output.mkdir(parents=True,exist_ok=False)
    for name,table in (('cells',rows),('paired',paired),('summary',summary)):
        fields=list(dict.fromkeys(k for r in table for k in r))
        with (args.output/f'{name}.csv').open('w') as stream:
            writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(table)
    (args.output/'manifest.json').write_text(json.dumps(dict(status='completed',sources=sources,
        cells=len(rows),successes=sum(r['status']=='success' for r in rows),pairs=len(paired)),indent=2)+'\n')
    print(json.dumps(summary,indent=2))


if __name__=='__main__':main()
