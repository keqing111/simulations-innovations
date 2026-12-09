"""Read-only certificates for the fixed N-1 complete-matching search space.

Layer count describes endpoint ordering, not runtime barriers or flow launches.
No optimizer or network replay is called.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from resource_order.model import Message, Plan


def certificate(plan, n):
    if type(n) is not int or n < 2:
        raise ValueError('requires at least two endpoints')
    expected = {(s,d) for s in range(n) for d in range(n) if s != d}
    if len(plan.messages) != n*(n-1) or {(f.src,f.dst) for f in plan.messages} != expected:
        raise ValueError('certificate requires dense, one-message-per-pair demand')
    plan = Plan.from_order(plan.messages, plan.order)
    by_id = {f.id:f for f in plan.messages}
    sent, received = [0]*n, [0]*n
    levels, parents, mismatches = {}, {}, []
    for ident in plan.order:
        f = by_id[ident]
        if sent[f.src] != received[f.dst]:
            mismatches.append(dict(src=f.src, dst=f.dst,
                                   send_position=sent[f.src]+1, receive_position=received[f.dst]+1))
        sent[f.src] += 1
        received[f.dst] += 1
        predecessors = [p for p in (plan.send_after[ident], plan.receive_after[ident]) if p is not None]
        parent = max(predecessors, key=lambda p:(levels[p], -p), default=None)
        parents[ident] = parent
        levels[ident] = 1 + (levels[parent] if parent is not None else 0)
    tail = max(plan.order, key=lambda p:(levels[p], -p))
    depth = levels[tail]
    chain = []
    while tail is not None:
        f = by_id[tail]
        chain.append([f.src, f.dst])
        tail = parents[tail]
    chain.reverse()
    if (depth == n-1) != (not mismatches):
        raise AssertionError('layer and endpoint-position certificates disagree')
    return dict(ranks=n, messages=len(plan.messages), fixed_complete_layers=n-1,
                minimum_order_layers=depth, equal_rank_mismatches=len(mismatches),
                compatible_with_nminus1=not mismatches,
                first_mismatch=mismatches[0] if mismatches else None,
                longest_endpoint_chain=chain)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError('choose a fresh analysis directory')
    raw = (args.snapshot/'source-summary.csv').read_bytes()
    rows, certificates, fingerprints, seen = [], [], {}, set()
    for r in csv.DictReader(raw.decode().splitlines()):
        # One saved plan per input/method; concurrency replays are not new plans.
        if r['slots'] != '1' or r['status'] != 'success':
            continue
        key = r['topology'], r['seed'], r['method']
        if key in seen:
            raise ValueError('duplicate input/method')
        seen.add(key)
        path = Path(r['path'])/'plan.json'
        payload = path.read_bytes()
        fingerprints[str(path)] = hashlib.sha256(payload).hexdigest()
        data = json.loads(payload)
        plan = Plan.from_order([Message(**f) for f in data['messages']], data['order'])
        cert = certificate(plan, 128)
        metadata = dict(topology=r['topology'], seed=int(r['seed']), method=r['method'])
        certificates.append(dict(**metadata, **cert))
        rows.append(dict(**metadata, **{k:v for k,v in cert.items()
                    if k not in ('first_mismatch','longest_endpoint_chain')}))
    if not rows:
        raise ValueError('snapshot has no completed single-slot plans')
    args.output.mkdir(parents=True, exist_ok=False)
    with (args.output/'plans.csv').open('x') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (args.output/'certificates.json').write_text(json.dumps(certificates, indent=2)+'\n')
    (args.output/'manifest.json').write_text(json.dumps(dict(
        status='analyzed', new_simulations=0, plans=len(rows), snapshot=str(args.snapshot),
        snapshot_sha256=hashlib.sha256(raw).hexdigest(), plan_sha256=fingerprints,
        script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        scope='Dense 128-rank endpoint FIFO orders; layers are not runtime barriers.'), indent=2)+'\n')
    print(json.dumps(dict(plans=len(rows), excluded=sum(not r['compatible_with_nminus1'] for r in rows))))


if __name__ == '__main__':
    main()
