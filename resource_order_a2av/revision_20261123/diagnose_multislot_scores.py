"""Read-only re-scoring of existing plans, not a new simulation or optimizer."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from resource_order.model import Message,Plan
from resource_order.benchmark import network_for
from resource_order.cover import queue_cover
from resource_order.refinement import resource_proxy
from resource_order.concurrent_predict import prepare_isolated_profile


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    source=args.snapshot/'source-summary.csv'
    raw=source.read_bytes()
    rows=list(csv.DictReader(raw.decode().splitlines()))
    selected={(r['topology'],int(r['seed']),int(r['slots']),r['method']):r for r in rows
              if r['method'] in ('cover-joint','leximax') and r['status']=='success'}
    cache={}; output=[]; provenance={}
    for fabric,seed,slots,method in sorted(selected):
        if method!='cover-joint' or (fabric,seed,slots,'leximax') not in selected:continue
        pair=[]
        for variant in ('cover-joint','leximax'):
            row=selected[fabric,seed,slots,variant]
            path=Path(row['path'])/'plan.json'; payload=path.read_bytes()
            sha=hashlib.sha256(payload).hexdigest(); provenance[str(path)]=sha
            data=json.loads(payload)
            flows=tuple(Message(**f) for f in data['messages'])
            plan=Plan.from_order(flows,data['order'])
            key=(fabric,sha)
            if key not in cache:
                net=network_for(fabric,'128','heterogeneous')
                cover=queue_cover(plan,128)
                # The primary objective is defined on the original perfect
                # groups. For dense 128-GPU A2A, ASAP layering recovers those
                # groups; refuse other inputs rather than change the proxy.
                if len(cover)!=127 or any(set(r)!=set(range(128)) for r in cover):
                    raise ValueError('cannot reconstruct original complete groups')
                phi=resource_proxy(flows,cover,net)
                cache[key]=(phi,{c:prepare_isolated_profile(flows,net,slots=c,keep_events=False)(plan.order)
                                 ['predicted_ns']/1000 for c in (1,2,4,8)})
            phi,times=cache[key]
            pair.append(dict(method=variant,phi_us=phi,D1_us=times[1],DC_us=times[slots],
                             ns3_us=int(row['delivery_ns'])/1000,flow_signature=flows))
        a,b=pair
        if a.pop('flow_signature')!=b.pop('flow_signature'):raise ValueError('unpaired demand')
        record=dict(topology=fabric,seed=seed,slots=slots)
        for prefix,values in (('phase1',a),('phase2',b)):
            record.update({prefix+'_'+k:v for k,v in values.items() if k!='method'})
        record['DC_reduction_pct']=100*(1-b['DC_us']/a['DC_us'])
        record['ns3_reduction_pct']=100*(1-b['ns3_us']/a['ns3_us'])
        output.append(record)
    if not output:raise ValueError('no complete phase pair in snapshot')
    args.output.mkdir(parents=True,exist_ok=False)
    with (args.output/'scores.csv').open('x') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(output[0]));writer.writeheader();writer.writerows(output)
    (args.output/'manifest.json').write_text(json.dumps(dict(
        kind='deterministic model audit; no new ns3 or search',snapshot_sha256=hashlib.sha256(raw).hexdigest(),
        source=str(source.resolve()),plans=provenance,script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        model_sha256={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in
                     ('resource_order/concurrent_predict.py','resource_order/refinement.py','resource_order/cover.py',
                      'resource_order/model.py','resource_order/topology.py','resource_order/benchmark.py')}
    ),indent=2)+'\n')
    print(json.dumps(output,indent=2))


if __name__=='__main__':main()
