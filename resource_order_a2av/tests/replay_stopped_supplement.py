"""One explicitly authorized current-checkpoint replay, not continued search.

Keep the frozen runner's stationary-only policy unchanged. This separate
post-amendment diagnostic preserves the interrupted source and its stop reason.
"""
import hashlib
import json
from pathlib import Path

from resource_order.benchmark import network_for
from resource_order.cover import cover_plan, exchange, isolated_costs, dependency_bound
from resource_order.cover_trajectory import at_steps
from resource_order.model import Message
from resource_order.refinement import resource_proxy
from resource_order.simai import run
from tests.summarize_supplement import audit_run


def main():
    receipt = Path('results/supplement-stop-20261118.json')
    read = lambda p: json.loads(Path(p).read_text())
    digest = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
    decision = read(receipt)
    source, output = Path(decision['source']), Path(decision['output'])
    if output.exists():
        raise ValueError('Preserve prior replay; output must be new')
    if (decision['case'], decision['seed'], decision['observed_exit_code']) != ('small', 83, 143):
        raise ValueError('This amendment only authorizes the named stopped condition')
    meta = read(source / 'manifest.json')
    if meta['pid'] != decision['pid']:
        raise ValueError('Stop receipt does not identify the source run')
    if Path(f"/proc/{decision['pid']}").exists():
        raise ValueError('Source process must have ended before checkpoint capture')
    frozen = read('results/refinement-frozen-core-audit-01.json')['core_files_sha256']
    if any(digest(Path('resource_order') / name) != value for name, value in frozen.items()):
        raise ValueError('Frozen algorithm/execution source differs')
    joint_path, refinement_path = [source / (m + '-planning.json')
                                   for m in ('cover-joint', 'leximax')]
    joint, refinement = read(joint_path), read(refinement_path)
    if joint['status'] != 'stationary' or joint['history'][-1]['move'] is not None:
        raise ValueError('The preceding scalar stage must be complete')
    at_steps(joint, [len(joint['history']) - 1])
    cover = tuple(tuple(row) for row in joint['cover'])
    history = refinement['history']
    if refinement['status'] != 'planning' or history[-1]['move'] is None:
        raise ValueError('Expected the named unfinished refinement, not a completed plan')
    for index, row in enumerate(history):
        if row['iteration'] != index:
            raise ValueError('Noncontiguous refinement history')
        if index < len(history) - 1:
            move = row['move']
            cover = exchange(cover, move['a'], move['b'], move['cycle'])
    if cover != tuple(tuple(row) for row in refinement['cover']):
        raise ValueError('Reconstructed current cover differs')
    raw = read(source / 'input.json')['messages']
    messages = [Message(**f) for f in raw]
    network = network_for('tree', '128', 'heterogeneous')
    phi = resource_proxy(messages, cover, network)
    dependency = dependency_bound(cover, isolated_costs(messages, network))
    if (abs(phi - history[-1]['proxy_us']) > 1e-8
            or abs(dependency - history[-1]['dependency_bound_us']) > 1e-8):
        raise ValueError('Checkpoint objective differs from reconstructed plan')
    reference = Path(meta['source_plan']).parent
    rows = read(source / 'results.json')
    expected = read(decision['original_protocol'])['simple_methods'] + ['cover-joint']
    if len(rows) != len(expected) or {r['method'] for r in rows} != set(expected):
        raise ValueError('Expected exactly seven controls and the completed scalar stage')
    for row in rows:
        actual = audit_run(row['path'], raw, reference)
        if actual['delivery_ns'] != row['delivery_ns']:
            raise ValueError('Existing result differs from actual events')
    output.mkdir(parents=True)
    # Preserve exact source bytes; snapshot status remains "planning".
    for name in ('input.json', 'cover-joint-planning.json', 'leximax-planning.json'):
        (output / name).write_bytes((source / name).read_bytes())
    manifest = dict(status='replaying_author_stopped_plan', case='small', seed=83,
                    receipt=str(receipt), receipt_sha256=digest(receipt),
                    source=str(source), source_manifest_sha256=digest(source / 'manifest.json'),
                    checkpoint_sha256=digest(refinement_path),
                    scalar_exchanges=len(joint['history'])-1,
                    refinement_exchanges=len(history)-1, stationary=False,
                    planning_s=refinement['planning_s'],
                    timing_note='Saved-checkpoint elapsed time; interrupted in-flight evaluation is excluded.')
    save = lambda p, value: p.write_text(json.dumps(value, indent=2) + '\n')
    save(output / 'manifest.json', manifest)
    plan = cover_plan(messages, cover, refinement['rank_order'])
    result = run(plan, network, output / 'leximax', meta['binary'], timeout_s=120,
                 send_latency_ns=read(reference / 'result.json')['send_latency_ns'])
    if result['status'] != 'success':
        raise RuntimeError('Stopped-plan network replay failed; no automatic retry')
    actual = audit_run(output / 'leximax', raw, reference)
    rows.append(dict(method='leximax', status='success', delivery_ns=actual['delivery_ns'],
                     planning_s=refinement['planning_s'],
                     stopping='author_stopped', stationary=False,
                     path=str((output / 'leximax').resolve())))
    save(output / 'results.json', rows)
    manifest['status'] = 'evaluated_early_stop'
    save(output / 'manifest.json', manifest)
    save(output / 'driver.json', dict(status='evaluated_early_stop', exit_code=0,
                                     receipt=str(receipt), stationary=False))
    print(json.dumps(rows[-1]), flush=True)


if __name__ == '__main__':
    main()
