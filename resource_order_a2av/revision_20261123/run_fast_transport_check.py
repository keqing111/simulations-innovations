"""Small packet-transport acceptance runs, not a paper performance sweep.

Run only after configuration confirmation. No retries, no frozen modifications.
"""
import json
import argparse
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'revision_20261122')]
from replay import run as historical_run
from resource_order.experiments import demand
from resource_order.scheduler import baseline
from resource_order.topology import build_topology
from fast_reference.export import export
from fast_reference.dependencies import build as fast_graph
from fast_reference.ordering_graph import build as fifo_graph
from fast_reference.build_backend import build, digest
from fast_reference.packet_adapter import run

OUT = ROOT/'results/revision-fast-transport-check-20261123'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUT)
    parser.add_argument('--remote-slots', nargs='+', type=int, choices=(1,4), default=[1,4])
    args = parser.parse_args(argv)
    if len(set(args.remote_slots)) != len(args.remote_slots):
        parser.error('duplicate capacity would repeat an experiment')
    output = args.output.resolve()
    if output.exists():
        raise ValueError('existing acceptance output; do not automatically retry')
    binary = build()
    net = build_topology('tree', racks=4, servers_per_rack=1, gpus_per_server=2,
                         overrides={(12,16):(100,.7),(13,16):(200,.7),
                                    (14,17):(100,.7),(15,17):(400,.7)})
    flows = demand(8,64*1024,'zipf',7)
    plan = baseline(flows,'spreadout',8)
    matrix = [[0]*8 for _ in range(8)]
    for f in flows:
        matrix[f.src][f.dst] = f.bytes
    native = export(matrix,servers=4,gpus=2)
    graphs = dict(fifo=fifo_graph(plan,ranks=8,gpus=2),fast=fast_graph(native,servers=4,gpus=2))
    output.mkdir(parents=True,exist_ok=False)
    state = dict(status='running',pid=os.getpid(),started_unix=time.time(),purpose=__doc__,
                 gpu_count=8,servers=4,gpus_per_server=2,bytes_per_sender=64*1024,
                 load='zipf1.2-independent-row-permutations',seed=7,local_slots=2,
                 remote_slots=args.remote_slots,timeout_s=120,retries=False,rows=[],
                 fast_phase_bytes=native['phase_bytes'],logical_bytes=sum(f.bytes for f in flows),
                 fast_compiler_manifest=native['compiler_manifest'],
                 sources={str(p.relative_to(ROOT)):digest(p) for p in
                          [Path(__file__),*sorted((ROOT/'revision_20261123/fast_reference').glob('*.py'))]})

    def save():
        temporary = output/'manifest.json.tmp'
        temporary.write_text(json.dumps(state,indent=2)+'\n')
        temporary.replace(output/'manifest.json')

    save()
    (output/'native_export.json').write_text(json.dumps(native,indent=2)+'\n')
    try:
        for slots in args.remote_slots:
            name=f'fifo-shared-c{slots}-historical'
            print('RUN',name,flush=True)
            reference=historical_run(plan,net,output/name,slots,timeout_s=120)
            state['rows'].append(dict(name=name,**reference));save()
            for mode,method in (('shared','fifo'),('split','fifo'),('split','fast')):
                name=f'{method}-{mode}-c{slots}'
                print('RUN',name,flush=True)
                result=run(graphs[method],net,output/name,binary,remote_slots=slots,
                           local_slots=2,pool_mode=mode,timeout_s=120)
                if mode=='shared' and result['status']=='success' and reference['status']=='success':
                    result['historical_delivery_equal']=result['delivery_ns']==reference['delivery_ns']
                    result['historical_ack_equal']=result['ack_drain_ns']==reference['ack_drain_ns']
                    # Equality is a check, not a reason to silently replace
                    # the graph engine or hide same-time packet ordering effects.
                state['rows'].append(dict(name=name,**result));save()
                print(name,result['status'],result.get('delivery_ns'),flush=True)
        state['status']='completed' if all(r['status']=='success' for r in state['rows']) else 'completed-with-failures'
    except BaseException as exc:
        state.update(status='failed',error=repr(exc));raise
    finally:
        state['finished_unix']=time.time();save()


if __name__=='__main__':
    main()
