"""Frozen-plan transport sensitivity. Default must replay before alternatives.

This is not a new planner and not an algorithm benchmark on replanned inputs.
The two controls are separate, never combined or selected for favorable results.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path

from tests.check_simai_rng import replay


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--sources',type=Path,nargs='+',required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    profiles=[('original',{}),('timer300',dict(rp_timer_us=300)),
              ('local400',dict(gpu_link_gbps=400))]
    manifest=dict(sources=[str(s.resolve()) for s in args.sources],profiles=profiles,
        purpose='frozen queue sensitivity; local400 changes local bandwidth AND source QP line rate',
        source_sha256={str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in
            (Path(__file__),Path(__file__).with_name('check_simai_rng.py'))})
    (args.output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    records=[]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for label,options in profiles:
            jobs=[pool.submit(replay,source,args.output/f'source-{i}-{label}',1,**options)
                  for i,source in enumerate(args.sources)]
            for i,job in enumerate(jobs):
                record=job.result();record['profile']=label;record['source_index']=i
                records.append(record)
                (args.output/'summary.json').write_text(json.dumps(records,indent=2)+'\n')
                print(json.dumps({k:record.get(k) for k in ('source_index','profile','status','delivery_ns','error')}),flush=True)
            if any(r['status']!='success' for r in records):raise SystemExit('failed validation; stopping')


if __name__=='__main__':main()
