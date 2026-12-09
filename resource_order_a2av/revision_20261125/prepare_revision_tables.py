"""Read-only evidence checks and compact table data; never edits a manuscript."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from revision_20261123.planner_summary import collect
from revision_20261124.summarize_fast_comparison import checked_row


def write_table(path,rows):
    with path.open('x',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();sources={}
    def read(path):
        path=path.resolve();data=path.read_bytes()
        sources[str(path)]=hashlib.sha256(data).hexdigest()
        return data
    fast=ROOT/'results/revision-fast-queue-fixed-20261125/manifest.json'
    manifest=json.loads(read(fast))
    if manifest['status']!='completed':raise ValueError('FAST comparison incomplete')
    rows=[checked_row(r) for r in manifest['rows'] if r['slots']==1]
    index={(r['seed'],r['method']):r for r in rows}
    paired=[]
    for seed in (83,97,109,131,149):
        row=dict(seed=seed)
        for method in ('spreadout','fast','leximax','large-first'):
            r=index[seed,method];read(Path(r['path'])/'result.json')
            row[method+'_ms']=r['delivery_ns']/1e6
        row['reduction_vs_fast_percent']=100*(1-row['leximax_ms']/row['fast_ms'])
        paired.append(row)
    source=ROOT/'results/revision-paired-final-20261124/source-summary.csv'
    historical=list(csv.DictReader(read(source).decode().splitlines()))
    singles=[];groups={}
    for row in historical:
        if row['slots']!='1':continue
        singles.append(row)
        if row['status']!='success':continue
        raw=json.loads(read(Path(row['path'])/'result.json'))
        if raw['status']!='success' or raw['delivery_ns']!=int(row['delivery_ns']):
            raise ValueError('historical summary differs from raw result')
        groups.setdefault((row['topology'],row['method']),[]).append((int(row['seed']),raw['delivery_ns']/1e6))
    means=[]
    for (topology,method),values in sorted(groups.items()):
        ns=[v for _,v in values]
        means.append(dict(topology=topology,method=method,n=len(ns),
                          seeds=';'.join(str(s) for s,_ in sorted(values)),
                          mean_ms=statistics.mean(ns),sample_sd_ms=statistics.stdev(ns),
                          min_ms=min(ns),max_ms=max(ns),execution='historical unified pool, one slot'))
    planning,record_sources=collect(ROOT);sources.update(record_sources)
    if len(planning)!=20 or any(r['status'] not in ('stationary','proxy_stationary') for r in planning):
        raise ValueError('planning evidence incomplete')
    costs=[]
    for topology in ('tree','leaf-spine'):
        for phase in (1,2):
            rs=[r for r in planning if r['topology']==topology and r['phase']==phase]
            # Seed83 Leaf process includes replay handling: keep it in raw data,
            # but do not mix its driver RSS into this worker-memory range.
            rss=[r['process_peak_rss_mib'] for r in rs if r['process_peak_rss_mib'] is not None
                 and r['process_scope'].startswith('phase worker;')]
            costs.append(dict(topology=topology,phase=phase,n=len(rs),
                scans_min=min(r['scans_recorded'] for r in rs),scans_max=max(r['scans_recorded'] for r in rs),
                accepted_min=min(r['accepted_exchanges'] for r in rs),accepted_max=max(r['accepted_exchanges'] for r in rs),
                wall_min_s=min(r['checkpoint_wall_s'] for r in rs),wall_max_s=max(r['checkpoint_wall_s'] for r in rs),
                worker_rss_n=len(rss),worker_rss_min_mib=min(rss) if rss else None,
                worker_rss_max_mib=max(rss) if rss else None))
    args.output.mkdir(parents=True,exist_ok=False)
    for name,table in [('fast-single-slot-paired',paired),('topology-single-slot-means',means),('planning-compact',costs)]:
        write_table(args.output/(name+'.csv'),table)
    result=dict(status='evidence-checked-not-manuscript-edited',sources=sources,
        script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        fast_paired_inputs=len(paired),historical_single_slot_cells=len(singles),
        historical_single_slot_successes=sum(r['status']=='success' for r in singles),
        excluded=[dict(topology=r['topology'],seed=r['seed'],method=r['method'],status=r['status'])
                  for r in singles if r['status']!='success'],
        planning_phases=len(planning),
        notes=['FAST table: separate local2/remote1 pools; do not mix with historical main figure.',
               'Topology table: sample standard deviation across demands, not independent simulation repeats.',
               'Planning time: checkpoint wall, not CPU time. RSS is process-wide worker high-water memory.',
               'No historical tree RSS imputed; Leaf83 driver RSS excluded from compact worker table.'])
    (args.output/'manifest.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='sources'},ensure_ascii=False))


if __name__=='__main__':main()
