"""Bounded development comparison of two frozen event-list constructions."""
import argparse
import json
import os
from pathlib import Path
import resource
import signal
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/'revision_20261122')]
from run_study import old_run, read_plan, write_plan, save
from resource_order.benchmark import network_for
from revision_20261123.fast_reference.build_backend import build, digest
from revision_20261123.fast_reference.ordering_graph import build as graph_for
from revision_20261123.fast_reference.packet_adapter import run
from revision_20261124.queue_loader import configure
from revision_20261124.run_fast_comparison import valid_result
from revision_20261125.event_order import construct

LIBRARY = ROOT/'.tools/queue-initialized-53632af5eeda998e/libns3.36.1-network-debug.so'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seed', type=int, default=83)
    parser.add_argument('--topology', choices=['tree','leaf'], default='tree')
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    net = network_for(args.topology, '128', 'heterogeneous')
    source = old_run(args.topology, args.seed, 'cover-joint')
    original = read_plan(source)
    binary = build()
    _, libraries, receipt = configure(binary, json.loads((binary.parent/'manifest.json').read_text()),
                                      LIBRARY, os.environ)
    state = dict(status='running', pid=os.getpid(), seed=args.seed, topology=args.topology,
                 remote_slots=4, local_slots=2, pool_mode='split', development=True,
                 planning_timeout_s=1800, ns3_timeout_s=120, rows=[],
                 input_path=str(source), input_sha256=digest(source/'plan.json'),
                 backend_sha256=digest(binary), libraries=libraries, queue_library_receipt=receipt,
                 code_sha256={str(p):digest(p) for p in
                              (Path(__file__),Path(__file__).with_name('event_order.py'))},
                 methods=['event-resource','event-volume'], automatic_retries=False,
                 memory_scope='ru_maxrss: cumulative Python controller high-water RSS, not isolated phase RSS')
    save(out/'manifest.json', state)
    def timeout(signum, frame):
        raise TimeoutError('planning phase exceeded 1800 seconds')
    signal.signal(signal.SIGALRM, timeout)
    try:
        for method in state['methods']:
            row = dict(method=method, status='planning')
            started = time.perf_counter()
            print('PLAN', args.topology, args.seed, method, flush=True)
            try:
                signal.alarm(1800)
                plan, diagnostics = construct(original.messages, net, remote_slots=4,
                                              local_slots=2, shared=method=='event-resource')
                write_plan(out/(method+'-plan'), plan)
                graph = graph_for(plan, ranks=128, gpus=8)
                row.update(planning_wall_s=time.perf_counter()-started,
                           controller_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                           dependency_changed=plan.dependency_key()!=original.dependency_key())
                save(out/(method+'-planning.json'), dict(**row, diagnostic=diagnostics))
                signal.alarm(0)
                if digest(LIBRARY) != libraries[str(LIBRARY)]:
                    raise ValueError('pinned network library changed')
                print('REPLAY', method, flush=True)
                row.update(valid_result(run(graph, net, out/method, binary, remote_slots=4,
                           local_slots=2, pool_mode='split', timeout_s=120, network_library=LIBRARY)))
            except Exception as exc:
                row.update(status='failed', error=repr(exc))
            finally:
                signal.alarm(0)
            state['rows'].append(row)
            save(out/'manifest.json', state)
            print(method, row['status'], row.get('delivery_ns'), row.get('error'), flush=True)
        state['status'] = ('completed' if all(r['status']=='success' for r in state['rows'])
                           else 'completed-with-failures')
    except BaseException as exc:
        state.update(status='interrupted', error=repr(exc))
        raise
    finally:
        save(out/'manifest.json', state)


if __name__ == '__main__':
    main()
