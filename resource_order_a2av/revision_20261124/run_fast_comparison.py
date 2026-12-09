"""Approved common-executor comparison: 5 inputs x 2 capacities x 4 methods.

All methods use split local/remote pools. No historical shared-pool times are
substituted. Acceptance failure halts expansion; later failures stay visible.
"""
import csv
import argparse
import json
import os
from pathlib import Path
import signal
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'revision_20261122')]
from run_study import old_run, read_plan, save
from resource_order.benchmark import network_for
from revision_20261123.fast_reference.export import export
from revision_20261123.fast_reference.dependencies import build as fast_graph
from revision_20261123.fast_reference.ordering_graph import build as fifo_graph
from revision_20261123.fast_reference.build_backend import build, digest
from revision_20261123.fast_reference.packet_adapter import run

OUT = ROOT/'results/revision-fast-comparison-20261124'


def valid_result(result):
    """Keep invalid audit observations separate from performance columns."""
    result=dict(result)
    if result['status']!='success':
        invalid={k:result.pop(k) for k in ('delivery_ns','ack_drain_ns') if k in result}
        if invalid:result['invalid_measurements']=invalid
    return result


def prepare_once(seed, cache, failures, factory):
    if seed in failures:
        raise ValueError('preparation previously failed; no retry: '+failures[seed])
    if seed not in cache:
        try:
            value=factory(seed)
        except Exception as exc:
            failures[seed]=repr(exc)
            raise
        cache.clear()
        cache[seed]=value
    return cache[seed]


def cells():
    return [(seed, slots, method) for seed in (83,97,109,131,149)
            for slots in (1,4) for method in ('spreadout','fast','leximax','large-first')]


def remaining_cells(previous):
    if previous['status'] not in ('acceptance-failed','completed-with-failures','interrupted'):
        raise ValueError('previous run must be terminal and incomplete')
    if [tuple(c) for c in previous['planned_cells']]!=cells():
        raise ValueError('previous planned matrix differs from approved original matrix')
    attempted=[(r['seed'],r['slots'],r['method']) for r in previous['rows']]
    if len(attempted)!=len(set(attempted)) or not set(attempted)<=set(cells()):
        raise ValueError('invalid previous attempt ledger')
    pending=[c for c in cells() if c not in set(attempted)]
    for seed,slots,method in pending:
        pair=[(seed,slots,'spreadout'),(seed,slots,'fast')]
        if all(c in pending for c in pair):
            return pair+[c for c in pending if c not in pair]
    raise ValueError('no unattempted acceptance pair; do not retry old cells')


def common_matrix(plans, ranks):
    matrices = []
    for plan in plans:
        matrix = [[0]*ranks for _ in range(ranks)]
        for f in plan.messages:
            if not 0 <= f.src < ranks or not 0 <= f.dst < ranks:
                raise ValueError('demand endpoint outside matrix')
            matrix[f.src][f.dst] += f.bytes
        matrices.append(matrix)
    if not matrices or any(m != matrices[0] for m in matrices[1:]):
        raise ValueError('different demand matrices')
    return matrices[0]


def execute(output, metadata, invoke, *, scheduled_cells=None):
    scheduled_cells=cells() if scheduled_cells is None else scheduled_cells
    if len(scheduled_cells)!=len(set(scheduled_cells)) or not set(scheduled_cells)<=set(cells()):
        raise ValueError('invalid or duplicate experimental cell')
    output.mkdir(parents=True, exist_ok=False)
    state = dict(metadata, status='running', pid=os.getpid(), started_unix=time.time(),
                 planned_cells=scheduled_cells, rows=[], retries=False)
    save(output/'manifest.json', state)
    try:
        for index, (seed,slots,method) in enumerate(scheduled_cells):
            name = f'tree-s{seed}-c{slots}-{method}'
            print('RUN', name, flush=True)
            try:
                result = invoke(seed, slots, method, output/name)
            except Exception as exc:
                result = dict(status='failed', error=repr(exc))
            result=valid_result(result)
            state['rows'].append(dict(seed=seed,slots=slots,method=method,path=str(output/name),**result))
            save(output/'manifest.json', state)
            print(name, result['status'], result.get('delivery_ns'), flush=True)
            if index < 2 and result['status'] != 'success':
                state['status'] = 'acceptance-failed'
                break
        else:
            state['status'] = ('completed' if all(r['status']=='success' for r in state['rows'])
                               else 'completed-with-failures')
    except BaseException as exc:
        state.update(status='interrupted',error=repr(exc))
        raise
    finally:
        state['finished_unix'] = time.time()
        save(output/'manifest.json',state)
        fields = ('seed','slots','method','status','delivery_ns','ack_drain_ns','physical_messages',
                  'physical_bytes','wall_s','error','path')
        with (output/'summary.csv').open('w') as stream:
            writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore')
            writer.writeheader();writer.writerows(state['rows'])
    return state


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=OUT)
    parser.add_argument('--remaining-from',type=Path)
    parser.add_argument('--network-library',type=Path,
                        help='explicit verified isolated queue library; never changes defaults')
    args=parser.parse_args(argv);output=args.output.resolve()
    if args.network_library and args.remaining_from:
        raise ValueError('corrected library requires a fresh complete comparison, not legacy continuation')
    scheduled=cells();previous=None
    if args.remaining_from:
        previous=json.loads(args.remaining_from.read_text())
        scheduled=remaining_cells(previous)
        for seed,slots,method in scheduled:
            if (args.remaining_from.parent/f'tree-s{seed}-c{slots}-{method}').exists():
                raise ValueError('unrecorded attempt exists; no automatic retry')
    if output.exists():
        raise FileExistsError('fresh output required; no retry')
    binary=build()
    network_library=args.network_library.resolve() if args.network_library else None
    library_receipt=None;effective_libraries=None
    if network_library is not None:
        from revision_20261124.queue_loader import configure
        _,effective_libraries,library_receipt=configure(binary,
            json.loads((binary.parent/'manifest.json').read_text()),network_library,os.environ)
    net=network_for('tree','128','heterogeneous')
    inputs={}
    for seed in (83,97,109,131,149):
        for method in ('spreadout','leximax','large-first'):
            path=old_run('tree',seed,method)/'plan.json'
            inputs[str(path)]=digest(path)
    if previous and inputs!=previous['source_plans']:
        raise ValueError('continuation input plans differ from original run')
    cache={};failures={}

    def timeout(signum,frame):
        raise TimeoutError('graph planning exceeded 1800 seconds')

    signal.signal(signal.SIGALRM, timeout)

    def prepare_seed(seed):
        signal.alarm(1800)
        try:
            started=time.perf_counter()
            plans={m:read_plan(old_run('tree',seed,m)) for m in ('spreadout','leximax','large-first')}
            for m in plans:
                path=old_run('tree',seed,m)/'plan.json'
                if digest(path)!=inputs[str(path)]:
                    raise ValueError('frozen source plan changed')
            matrix=common_matrix(plans.values(),128)
            native=export(matrix,servers=16,gpus=8)
            graphs={m:fifo_graph(p,ranks=128,gpus=8) for m,p in plans.items()}
            graphs['fast']=fast_graph(native,servers=16,gpus=8)
            save(output/f'native-s{seed}.json',native)
            save(output/f'preparation-s{seed}.json',dict(graph_planning_wall_s=time.perf_counter()-started,
                logical_bytes=sum(map(sum,matrix)),fast_phase_bytes=native['phase_bytes'],
                input_paths={m:str(old_run('tree',seed,m)) for m in plans}))
            return graphs
        except Exception as exc:
            save(output/f'preparation-s{seed}-failure.json',dict(error=repr(exc),retry=False))
            raise
        finally:
            signal.alarm(0)

    def invoke(seed, slots, method, folder):
        if network_library is not None:
            if (digest(network_library)!=effective_libraries[str(network_library)] or
                digest(library_receipt['manifest'])!=library_receipt['manifest_sha256']):
                raise ValueError('pinned queue-library build changed during comparison')
        if seed in failures:
            return dict(status='unavailable',error='input preparation failed; no retry: '+failures[seed])
        graphs=prepare_once(seed,cache,failures,prepare_seed)
        return run(graphs[method],net,folder,binary,remote_slots=slots,
                   local_slots=2,pool_mode='split',timeout_s=120,network_library=network_library)

    execute(output, dict(topology='tree',gpu_count=128,servers=16,gpus_per_server=8,
        bytes_per_sender=4*2**20,load='zipf1.2-independent-row-permutations',
        pool_mode='split',local_slots=2,ns3_timeout_s=120,planning_timeout_s=1800,
        source_plans=inputs,runner_sha256=digest(__file__),backend_sha256=digest(binary),
        network_library=None if network_library is None else str(network_library),
        effective_libraries=effective_libraries,queue_library_receipt=library_receipt,
        previous_manifest=None if previous is None else str(args.remaining_from.resolve()),
        previous_manifest_sha256=None if previous is None else digest(args.remaining_from),
        purpose='FAST common-executor comparison; not shared-pool historical results'),invoke,
        scheduled_cells=scheduled)


if __name__=='__main__':
    main()
