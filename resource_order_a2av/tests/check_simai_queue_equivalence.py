"""Manual 4-message backend check; deliberately outside unittest discovery."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path

from resource_order.model import Message,Plan
from resource_order.topology import build_topology
from resource_order.simai import run


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    flows=[Message(0,0,4,1048576),Message(1,1,6,1048576),Message(2,2,4,1048576),Message(3,3,6,1048576)]
    net=build_topology('tree',racks=4,servers_per_rack=1,gpus_per_server=2,
        overrides={(12,16):(100,.7),(13,16):(100,.7)})
    (args.output/'manifest.json').write_text(json.dumps(dict(purpose='backend queue-equivalence check, not scheduling algorithm',
        script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),messages=[vars(f) for f in flows],
        simulator='/home/julius/fast/SimAI/bin/SimAI_simulator'),indent=2)+'\n')
    rows=[];classes={}
    for index,order in enumerate(itertools.permutations(range(4))):
        plan=Plan.from_order(flows,order);key=plan.dependency_key();category=classes.setdefault(key,len(classes))
        result=run(plan,net,args.output/f'order-{index:02d}','/home/julius/fast/SimAI/bin/SimAI_simulator')
        row=dict(order=order,queue_class=category,status=result['status'],delivery_ns=result.get('delivery_ns'))
        rows.append(row);(args.output/'runs.json').write_text(json.dumps(rows,indent=2)+'\n');print(json.dumps(row),flush=True)
    groups=[]
    for key,category in classes.items():
        selected=[r for r in rows if r['queue_class']==category]
        complete=all(r['status']=='success' for r in selected)
        times=[r['delivery_ns'] for r in selected if r['status']=='success']
        groups.append(dict(queue_class=category,dependencies=key,runs=len(selected),all_success=complete,
            min_delivery_ns=min(times) if times else None,max_delivery_ns=max(times) if times else None,
            identical=complete and len(set(times))==1))
    (args.output/'classes.json').write_text(json.dumps(groups,indent=2)+'\n');print(json.dumps(groups))
    return int(not all(g['identical'] for g in groups))


if __name__=='__main__':raise SystemExit(main())
