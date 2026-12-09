"""Audit retained concurrency traces, without launching or retrying ns-3.

Optional --predict evaluates the three fixed plans with the diagnostic fluid
surrogate. It neither tunes an algorithm nor generates packet-level results.
"""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from resource_order.benchmark import network_for
from resource_order.model import Message, Plan
from resource_order.concurrent_predict import evaluate

RUNS = ROOT / 'results/revision-concurrency-20261122/runs'


def load(path):
    return json.loads(path.read_text())


def opened(path):
    return path.open() if path.exists() else gzip.open(str(path) + '.gz', 'rt')


def records(path):
    with opened(path) as stream:
        yield from csv.DictReader(stream, skipinitialspace=True)


def payloads(folder):
    data = load(folder / 'plan.json')
    flows = {f['id']: f for f in data['messages']}
    wire = {int(k): flows[v] for k, v in data['wire_to_message'].items()}
    return data, wire


def success_metrics(method, predict):
    folder = RUNS / f'tree-s83-c4-{method}'
    result = load(folder / 'result.json')
    if result['status'] != 'success':
        raise ValueError('not a successful paired run')
    data, wire = payloads(folder)
    events = {}
    for r in records(folder / 'commands.csv.events.csv'):
        events.setdefault(int(r['flow_id']), {})[r['event']] = int(r['time_ns'])
    target = next(i for i, f in wire.items() if (f['src'], f['dst']) == (72, 62))
    rates = [(int(r['time']), int(r['curr_rate'])) for r in records(folder / 'rate.txt')
             if r['src'] == '72' and r['dst'] == '62' and int(r['size']) > 100000]
    previous, peak, integral = {}, 0, 0
    for r in records(folder / 'native_wan_queue.csv'):
        key = (int(r['node_id']), int(r['port_id']))
        t, b = int(r['time_ns']), int(r['queue_bytes'])
        if key in previous:
            old_t, old_b = previous[key]
            integral += (t - old_t) * old_b
        previous[key] = t, b
        peak = max(peak, b)
    if any(b for t, b in previous.values()):
        raise ValueError('queue occupancy did not return to zero')
    with opened(folder / 'stdout.log') as f:
        drops = sum('Headroom full' in line for line in f)
    with opened(folder / 'pfc.txt') as f:
        pfc = sum(bool(line.strip()) for line in f)
    largest = max(f['bytes'] for f in wire.values())
    starts = sorted(events[i]['data_release'] for i, f in wire.items() if f['bytes'] == largest)
    row = dict(method=method, ns3_delivery_ns=result['delivery_ns'],
               max_output_queue_bytes=peak, summed_queue_byte_ns=integral,
               headroom_drop_messages=drops, pfc_log_rows=pfc,
               largest_message_count=len(starts), largest_message_bytes=largest,
               largest_latest_start_ns=starts[-1],
               witness=dict(src=72, dst=62, wire_id=target, bytes=wire[target]['bytes'],
                            events=events[target], rate_samples_ns_bps=rates,
                            min_observed_rate_bps=min(rate for t, rate in rates)),
               source=str(folder), plan_sha256=hashlib.sha256((folder / 'plan.json').read_bytes()).hexdigest())
    if predict:
        plan = Plan.from_order([Message(**f) for f in data['messages']], data['order'])
        start = time.perf_counter()
        estimate = evaluate(plan, network_for('tree', '128', 'heterogeneous'),
                            slots=4, shared=True, keep_events=False)
        row.update(fluid_predicted_ns=estimate['predicted_ns'],
                   diagnostic_wall_s=time.perf_counter() - start)
    return row


def failed_metrics():
    folder = RUNS / 'tree-s83-c8-no-resource'
    _, wire = payloads(folder)
    rows = list(records(folder / 'commands.csv.events.csv'))
    stages = ('credit_send', 'credit_arrive', 'data_release', 'data_ready', 'ack_done')
    seen = {k: {int(r['flow_id']) for r in rows if r['event'] == k} for k in stages}
    # injected_bytes is cumulative sequence progress, NOT a per-row increment.
    injected = {int(r['flow_id']): int(r['injected_bytes'])
                for r in records(folder / 'native_injection.csv')}
    with opened(folder / 'stdout.log') as f:
        drops = sum('Headroom full' in line for line in f)
    return dict(source=str(folder), status=load(folder / 'result.json')['status'],
                last_trace_ns=int(rows[-1]['time_ns']), event_counts={k: len(v) for k, v in seen.items()},
                headroom_drop_messages=drops,
                pending_credit_count=len(seen['credit_send'] - seen['credit_arrive']),
                pending_ack_count=len(seen['data_ready'] - seen['ack_done']),
                pending_payload=[dict(wire_id=i, message=wire[i], injected_bytes=injected.get(i, 0))
                                 for i in sorted(seen['data_release'] - seen['data_ready'])],
                interpretation='Incomplete transport run, not a measured algorithm completion time. '
                'Drops and outstanding controls are observed; exact loss locations are not traced.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--predict', action='store_true')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    result = dict(status='analyzing', type='retained-trace diagnostic, not a new ns-3 experiment',
                  inputs=['tree', 83, 4], methods=[], script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    target = args.output / 'diagnosis.json'
    target.write_text(json.dumps(result, indent=2) + '\n')
    for method in ('cover-joint', 'leximax', 'large-first'):
        row = success_metrics(method, args.predict)
        result['methods'].append(row)
        target.write_text(json.dumps(result, indent=2) + '\n')
        print(method, 'analyzed', flush=True)
    result.update(failed_case=failed_metrics(), status='analyzed')
    target.write_text(json.dumps(result, indent=2) + '\n')
    print(str(target), flush=True)


if __name__ == '__main__':
    main()
