"""Account for retained port gaps on the input's capacity-critical resource.

No search or simulation. The resource is chosen from bytes/capacity alone,
not from whichever observed gap best explains a method's outcome.
"""
import argparse
from collections import defaultdict
import csv
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from resource_order.benchmark import network_for
from resource_order.cover_diagnostics import resource_gap_queue_state, resource_gap_readiness
from tail_comparison import load_events


def critical_resource(flows, network):
    work = defaultdict(Fraction)
    for flow in flows:
        for edge in network.path(flow['src'], flow['dst']):
            work[edge] += Fraction(flow['bytes'], 125)/Fraction(str(network.links[edge].gbps))
    if not work: raise ValueError('empty input')
    largest = max(work.values())
    return min(edge for edge, value in work.items() if value == largest), largest


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''): h.update(block)
    return h.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--topology', choices=('tree','leaf-spine'), required=True)
    parser.add_argument('--slots', type=int, choices=(1,2,4,8), required=True)
    args = parser.parse_args()
    if args.output.exists(): raise ValueError('choose a new output directory')
    source = args.snapshot/'source-summary.csv'
    raw = source.read_bytes()
    meta = json.loads((args.snapshot/'manifest.json').read_text())
    if hashlib.sha256(raw).hexdigest() != meta['source_sha256']:
        raise ValueError('snapshot hash mismatch')
    methods = ('cover-joint','leximax','large-first')
    cases = {(int(r['seed']), r['method']): r for r in csv.DictReader(raw.decode().splitlines())
             if r['topology']==args.topology and int(r['slots'])==args.slots and r['method'] in methods}
    seeds = sorted(s for s,m in cases if m=='cover-joint' and
                   all(cases.get((s,v),{}).get('status')=='success' for v in methods))
    if not seeds: raise ValueError('no complete successful three-method condition')
    results, sources = [], {}
    net = network_for(args.topology, '128', 'heterogeneous')
    for seed in seeds:
        reference = None
        for method in methods:
            row = cases[seed, method]; folder = Path(row['path'])
            plan = json.loads((folder/'plan.json').read_text())
            signature = sorted((f['src'], f['dst'], f['bytes']) for f in plan['messages'])
            if reference is not None and reference != signature: raise ValueError('unpaired demand')
            reference = signature
            events, _, finish = load_events(folder)
            if finish != int(row['delivery_ns']): raise ValueError('summary/result mismatch')
            edge, bound = critical_resource(plan['messages'], net)
            tail = min(pair for pair, event in events.items() if event['data_ready']==finish)
            messages = [dict(**f, start_ns=events[f['src'],f['dst']]['data_release'])
                        for f in plan['messages']]
            queue = resource_gap_queue_state(folder, edge)
            readiness = resource_gap_readiness(folder, edge, messages)
            if queue['internal_nonpayload_ns'] != readiness['internal_nonpayload_ns']:
                raise ValueError('different observed gap intervals')
            result = dict(topology=args.topology, seed=seed, slots=args.slots, method=method,
                          edge_from=edge[0], edge_to=edge[1], exact_capacity_lower_us=str(bound),
                          capacity_lower_us=float(bound), delivery_ns=finish,
                          tail_src=tail[0],tail_dst=tail[1],
                          critical_resource_on_tail_path=edge in net.path(*tail),
                          **{k:v for k,v in queue.items() if k not in ('edge','note')},
                          **{k:v for k,v in readiness.items() if k not in ('edge','note','internal_nonpayload_ns')})
            results.append(result)
            for name in ('plan.json','result.json','topology.txt','routes.csv','commands.csv.events.csv',
                         'native_wan.csv','native_wan_queue.csv'):
                path = folder/name
                if not path.exists(): path = Path(str(path)+'.gz')
                sources[str(path)] = digest(path)
            print(json.dumps(result), flush=True)
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output/'gaps.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(results[0]));writer.writeheader();writer.writerows(results)
    (args.output/'manifest.json').write_text(json.dumps(dict(
        kind='read-only trace accounting, not a new simulation', source=str(source.resolve()),
        source_sha256=hashlib.sha256(raw).hexdigest(), topology=args.topology,slots=args.slots,
        complete_three_method_seeds=seeds,methods=methods,evidence_sha256=sources,
        script_sha256=digest(Path(__file__)),diagnostic_sha256=digest(ROOT/'resource_order/cover_diagnostics.py'),
        interpretation='Internal gaps between payload transmissions only; queue-empty is not avoidable-idle proof; '
                       'released-pending includes upstream queues, propagation and rate limiting. '
                       'Do not add the queue and readiness partitions; they partition the same intervals differently.'
    ),indent=2)+'\n')


if __name__ == '__main__': main()
