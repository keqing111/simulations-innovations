"""Score retained plans, never invoke ns-3 or search for new orders."""
import argparse
import json
from pathlib import Path
import sys
import time
import signal
import math

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from resource_order.model import Message,Plan
from resource_order.benchmark import network_for
from revision_20261124.recovery_score import evaluate
from revision_20261123.fast_reference.build_backend import digest


def check_topology(path,net):
    actual={}
    for line in path.read_text().splitlines()[2:]:
        src,dst,bw,delay,error=line.split()
        if error!='0':raise ValueError('unexpected error model')
        actual[int(src),int(dst)]=(float(bw.removesuffix('Gbps')),float(delay.removesuffix('us')))
    expected={e:link for e,link in net.links.items() if e[0]<e[1]}
    if actual.keys()!=expected.keys():raise ValueError('physical topology differs from scoring model')
    for edge,(bw,delay) in actual.items():
        if not math.isclose(bw,expected[edge].gbps,rel_tol=1e-10) or delay!=expected[edge].delay_us:
            raise ValueError('physical link parameters differ from scoring model')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',action='append',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--topology',choices=('tree','leaf-spine'),default='tree')
    parser.add_argument('--slots',type=int,default=4)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=False)
    if args.slots<1:raise ValueError('positive slots required')
    net=network_for(args.topology,'128','heterogeneous');records=[];reference=None
    metadata=dict(status='running',pid=__import__('os').getpid(),arguments=vars(args)|{'output':str(args.output)},
        code_sha256={str(p):digest(p) for p in (Path(__file__),
            ROOT/'revision_20261124/recovery_score.py',ROOT/'resource_order/concurrent_predict.py',
            ROOT/'resource_order/readiness.py',ROOT/'resource_order/model.py',ROOT/'resource_order/benchmark.py')},
        purpose='fixed retained-plan diagnostic only; no ns-3 or new schedule',source_sha256={})
    def save_meta():(args.output/'manifest.json').write_text(json.dumps(metadata,indent=2)+'\n')
    save_meta()
    def timeout(signum,frame):raise TimeoutError('diagnostic scoring exceeded 1800s')
    signal.signal(signal.SIGALRM,timeout)
    for spec in args.run:
        label,path=spec.split('=',1);folder=Path(path)
        raw=json.loads((folder/'plan.json').read_text())
        plan=Plan.from_order([Message(**f) for f in raw['messages']],raw['order'])
        actual=json.loads((folder/'result.json').read_text())
        if actual['status']!='success' or actual['endpoint_slots']!=args.slots:
            raise ValueError('requires successful matching-slot evidence')
        check_topology(folder/'topology.txt',net)
        for name in ('plan.json','result.json','topology.txt','ns3.conf'):
            metadata['source_sha256'][str((folder/name).resolve())]=digest(folder/name)
        save_meta()
        signature=({(f.src,f.dst):f.bytes for f in plan.messages},
                   digest(folder/'topology.txt'),actual['backend_sha256'])
        if reference is None:reference=signature
        if signature!=reference:raise ValueError('incompatible comparison inputs/backend')
        config=dict(line.split(maxsplit=1) for line in (folder/'ns3.conf').read_text().splitlines() if line.strip())
        recovery=float(config['RP_TIMER'])
        for period in (0.,recovery):
            row=dict(method=label,recovery_us=period,actual_ns=actual['delivery_ns'],
                     source=str(folder.resolve()),plan_sha256=digest(folder/'plan.json'),
                     status='running')
            started=time.perf_counter();signal.alarm(1800)
            try:
                result=evaluate(plan,net,slots=args.slots,recovery_us=period)
                row.update(status='success',predicted_ns=result['predicted_ns'])
            except Exception as exc:row.update(status='failed',error=repr(exc))
            finally:signal.alarm(0)
            row['wall_s']=time.perf_counter()-started;records.append(row)
            (args.output/'scores.json').write_text(json.dumps(records,indent=2)+'\n')
            print(row,flush=True)
    metadata['status']='completed' if all(r['status']=='success' for r in records) else 'completed-with-failures'
    save_meta()


if __name__=='__main__':main()
