"""Check a rebuilt binary against one existing successful packet experiment.

No planning or input changes are allowed. A mismatch is preserved, not retried.
"""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile

from resource_order.model import Link,Message,Network,Plan
from resource_order.pairwise_control import normalized_config
from resource_order.simai import prepare,run


def load_network(path):
    lines=Path(path).read_text().splitlines();header=lines[0].split()
    if len(header)!=6 or header[5]!='A100':raise ValueError('unsupported topology header')
    nodes,gpus_per_server,servers,switches,count=map(int,header[:5])
    gpus=nodes-servers-switches
    if gpus!=servers*gpus_per_server:raise ValueError('inconsistent GPU grouping')
    if list(map(int,lines[1].split()))!=list(range(gpus,nodes)):raise ValueError('unexpected switch IDs')
    links=[]
    for line in lines[2:]:
        a,b,rate,delay,loss=line.split()
        if not rate.endswith('Gbps') or not delay.endswith('us') or loss!='0':
            raise ValueError('unsupported units or loss setting')
        links.append(Link(int(a),int(b),float(rate[:-4]),float(delay[:-2])))
    if len(links)!=count:raise ValueError('link count mismatch')
    return Network(gpus,links,gpus_per_server)


def check_inputs(plan,network,reference):
    with tempfile.TemporaryDirectory(prefix='backend-replay-check-') as folder:
        prepare(plan,network,folder)
        for name in ('schedule.csv','commands.csv','topology.txt','routes.csv','workload.txt','flow.txt','trace.txt'):
            if (Path(folder)/name).read_bytes()!=(reference/name).read_bytes():
                raise ValueError('replay input differs: '+name)
        if normalized_config(Path(folder)/'ns3.conf')!=normalized_config(reference/'ns3.conf'):
            raise ValueError('transport config differs')


def route_map(data):
    """Routes are a mapping, not an ordered event stream; reject duplicates."""
    result={}
    for line in data.decode().splitlines():
        values=tuple(map(int,line.split(',')))
        if len(values)!=3 or min(values)<0:raise ValueError('invalid route row')
        u,d,v=values
        if (u,d) in result:raise ValueError('duplicate routing key')
        result[u,d]=v
    return result


def audit_existing(reference,output):
    """Keep the original strict verdict; explain an ordering-only difference."""
    receipt=output/'route-order-audit.json'
    if receipt.exists():raise ValueError('audit already exists')
    strict_bytes=(output/'replay-check.json').read_bytes()
    strict=json.loads(strict_bytes)
    if Path(strict['reference']).resolve()!=reference:raise ValueError('wrong reference')
    files={}
    for name in ('commands.csv.events.csv','fct.txt','routes.csv.applied.csv'):
        a=(reference/name).read_bytes();b=(output/name).read_bytes()
        record=dict(reference_sha256=hashlib.sha256(a).hexdigest(),replay_sha256=hashlib.sha256(b).hexdigest(),equal=a==b)
        if record!=strict['files'][name]:raise ValueError('artifact changed since strict check')
        files[name]=record
    expected_a=(reference/'routes.csv').read_bytes();expected_b=(output/'routes.csv').read_bytes()
    if expected_a!=expected_b:raise ValueError('requested routes differ')
    expected=route_map(expected_a)
    a=route_map((reference/'routes.csv.applied.csv').read_bytes())
    b=route_map((output/'routes.csv.applied.csv').read_bytes())
    requested=all(expected.get(k)==v for k,v in a.items()) and all(expected.get(k)==v for k,v in b.items())
    metrics_equal=True
    old=json.loads((reference/'result.json').read_text());new=json.loads((output/'result.json').read_text())
    if old['status']!='success' or new['status']!='success':raise ValueError('simulation not successful')
    for key,record in strict['metrics'].items():
        if old[key]!=record['reference'] or new[key]!=record['replay']:raise ValueError('metrics changed since strict check')
        metrics_equal=metrics_equal and old[key]==new[key]
    success=metrics_equal and files['commands.csv.events.csv']['equal'] and files['fct.txt']['equal'] and a==b and requested
    report=dict(status='semantic_match' if success else 'mismatch',
        strict_verdict=strict['status'],strict_receipt_sha256=hashlib.sha256(strict_bytes).hexdigest(),
        reference=str(reference),replay=str(output),files=files,metrics_equal=metrics_equal,
        reference_route_entries=len(a),replay_route_entries=len(b),route_maps_equal=a==b,
        applied_routes_match_requested=requested,
        scope='Existing outputs only; ordered events/FCT remain byte-exact. Only routing-map row order is ignored, with duplicate keys rejected. No simulation retry or new workload.')
    receipt.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
    if not success:raise SystemExit(1)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build-manifest',type=Path,required=True)
    parser.add_argument('--reference',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--audit-existing',action='store_true',help='Audit an existing strict receipt without rerunning simulation')
    args=parser.parse_args();reference=args.reference.resolve();output=args.output.resolve()
    build=json.loads(args.build_manifest.read_text())
    if build['status']!='built':raise ValueError('build not complete')
    binary=Path(build['binary'])
    if hashlib.sha256(binary.read_bytes()).hexdigest()!=build['binary_sha256']:raise ValueError('rebuilt binary changed')
    if args.audit_existing:
        audit_existing(reference,output)
        return
    if output.exists():parser.error('fresh output directory required')
    old=json.loads((reference/'result.json').read_text())
    if old['status']!='success' or old['returncode']!=0:raise ValueError('reference did not succeed')
    raw=json.loads((reference/'plan.json').read_text())
    plan=Plan.from_order([Message(**f) for f in raw['messages']],raw['order'])
    network=load_network(reference/'topology.txt');check_inputs(plan,network,reference)
    new=run(plan,network,output,str(binary),timeout_s=120,send_latency_ns=old['send_latency_ns'])
    report=dict(status='mismatch',reference=str(reference),build_manifest=str(args.build_manifest.resolve()),
        metrics={},files={},scope='One fixed-plan local rebuild replay, not an independent workload or clean-machine proof.')
    if new['status']=='success':
        for key in ('delivery_ns','ack_drain_ns','messages','payload_bytes'):
            report['metrics'][key]=dict(reference=old[key],replay=new[key],equal=old[key]==new[key])
        for name in ('commands.csv.events.csv','fct.txt','routes.csv.applied.csv'):
            a=(reference/name).read_bytes();b=(output/name).read_bytes()
            report['files'][name]=dict(equal=a==b,reference_sha256=hashlib.sha256(a).hexdigest(),replay_sha256=hashlib.sha256(b).hexdigest())
        if all(x['equal'] for x in report['metrics'].values()) and all(x['equal'] for x in report['files'].values()):
            report['status']='exact_match'
    else:report['simulation_error']=new.get('error')
    (output/'replay-check.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
    if report['status']!='exact_match':raise SystemExit(1)


if __name__=='__main__':main()
