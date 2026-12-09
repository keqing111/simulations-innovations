"""Recover only the 102 user-approved unattempted cells; never retry old runs."""
import argparse
from collections import Counter
import csv
import json
import os
from pathlib import Path
import platform
import resource
import shutil
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
PREVIOUS = ROOT / 'results/revision-concurrency-continue-20261123'
OUT = ROOT / 'results/revision-concurrency-recover-20261123'
sys.path[:0] = [str(ROOT), str(ROOT / 'revision_20261122')]
import run_study as frozen
from replay import BUILD, digest, run
from resource_order.benchmark import network_for
from resource_order.experiments import demand

FIELDS = ('topology', 'seed', 'slots', 'method', 'status', 'delivery_ns', 'ack_drain_ns',
          'peak_send_slots', 'peak_receive_slots', 'wall_s', 'historical_exact', 'path', 'error', 'origin')


def conditions():
    return [(fabric, seed, slots, method) for seed in frozen.SEEDS
            for fabric in ('tree', 'leaf-spine') for slots in frozen.SLOTS for method in frozen.METHODS]


def inventory(previous, keys):
    """An existing run directory counts as attempted even without result.json."""
    with (previous / 'summary.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    allowed = set(keys)
    seen = set()
    for row in rows:
        key = (row['topology'], int(row['seed']), int(row['slots']), row['method'])
        if key not in allowed:
            raise ValueError('unknown historical condition')
        if key in seen:
            raise ValueError('duplicate historical condition')
        if row['status'] not in ('success', 'failed', 'unavailable-plan'):
            raise ValueError('nonterminal historical summary row')
        seen.add(key)
    names = {f'{f}-s{s}-c{c}-{m}': (f, s, c, m) for f, s, c, m in keys}
    for path in sorted((previous / 'runs').iterdir()):
        if path.name not in names or not path.is_dir():
            raise ValueError('unknown historical run: ' + str(path))
        key = names[path.name]
        if key in seen:
            continue
        f, s, c, m = key
        rows.append(dict(topology=f, seed=s, slots=c, method=m, status='interrupted',
                         path=str(path), origin='previous-uncommitted-no-retry',
                         error='Attempted but not committed to summary; no completion time inferred.'))
        seen.add(key)
    return rows, [key for key in keys if key not in seen]


def plan_source(fabric, seed, method, previous=PREVIOUS, output=OUT):
    historical = frozen.old_run(fabric, seed, method)
    if historical:
        return historical
    folder = previous / 'plans' / f'leaf-spine-s{seed}'
    # Even an incomplete old folder is never implicitly replanned.
    return (folder if folder.exists() else output / 'plans' / folder.name) / method


def create_output(output):
    output.mkdir(parents=True, exist_ok=False)


def replay_fields(result):
    fields = {key: result.get(key) for key in FIELDS[4:11] + ('error',)}
    if result['status'] != 'success':
        # Raw result.json remains intact for diagnostics, including post-audit failures.
        fields.update(delivery_ns=None, ack_drain_ns=None, historical_exact=None)
    return fields


def deadline_command(command, seconds):
    supervisor = shutil.which('timeout')
    if supervisor is None:
        raise RuntimeError('GNU timeout is required for a controller-independent deadline')
    return [supervisor, '--signal=TERM', '--kill-after=10s', f'{seconds}s', *command]


def make_leaf_plans(seed):
    """Same frozen planner and limits, with workers routed to the new directory."""
    from resource_order.scheduler import baseline, construct, interleaved_ranks
    from resource_order.pairwise_control import pairwise_xor
    folder = OUT / 'plans' / f'leaf-spine-s{seed}'
    folder.mkdir(parents=True, exist_ok=False)
    net = network_for('leaf-spine', '128', 'heterogeneous')
    flows = demand(128, 4 * 2**20, 'zipf', seed)
    ranks = interleaved_ranks(net, across_racks=False)
    for method in frozen.METHODS[:7]:
        if method.startswith('pairwise'):
            plan = pairwise_xor(flows, 128, ranks if method.endswith('server') else None)
        elif method == 'no-resource':
            plan = construct(flows, net, shared=False)
        elif method == 'spreadout-server':
            plan = baseline(flows, 'spreadout', 128, rank_order=ranks)
        else:
            plan = baseline(flows, method, 128)
        frozen.write_plan(folder / method, plan)
    for phase in (1, 2):
        command = deadline_command(
            [sys.executable, '-u', str(Path(__file__).resolve()), '--worker', str(seed), str(phase)], 1800)
        began = time.monotonic()
        with (folder / f'phase{phase}.log').open('x') as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            while process.poll() is None:
                elapsed = time.monotonic() - began
                print(json.dumps(dict(planning_seed=seed, phase=phase, pid=process.pid,
                                      elapsed_s=round(elapsed, 1))), flush=True)
                if elapsed >= 1800:
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
                    frozen.save(folder / f'phase{phase}-timeout.json',
                                dict(status='timeout', limit_s=1800, command=command))
                    return
                time.sleep(min(30, max(.1, 1800 - elapsed)))
            if process.returncode in (124, 137):
                frozen.save(folder / f'phase{phase}-timeout.json',
                            dict(status='timeout', limit_s=1800, command=command, returncode=process.returncode))
                return
            if process.returncode:
                frozen.save(folder / f'phase{phase}-failure.json',
                            dict(status='failed', returncode=process.returncode, command=command))
                return


def preflight():
    if digest(PREVIOUS / 'summary.csv') != '0fd8173db7439fa781584fb2c33f7bf16d63a4fb46825a820663246d1435a73b':
        raise ValueError('approved historical summary changed')
    old = frozen.load(PREVIOUS / 'manifest.json')
    for name, expected in old['source_sha256'].items():
        if digest(ROOT / 'resource_order' / name) != expected:
            raise ValueError('frozen source changed: ' + name)
    backend = old['backend']
    if frozen.load(BUILD / 'manifest.json')['binary_sha256'] != backend['binary_sha256']:
        raise ValueError('backend manifest changed')
    for name, expected in {backend['binary']: backend['binary_sha256'], **backend['libraries']}.items():
        if digest(name) != expected:
            raise ValueError('backend changed: ' + name)
    rows, pending = inventory(PREVIOUS, conditions())
    if len(pending) != 102 or Counter(r['status'] for r in rows) != dict(success=255, failed=2, interrupted=1):
        raise ValueError('inventory differs from approved 257 + 1 + 102 recovery')
    orphan = next(r for r in rows if r['status'] == 'interrupted')
    if Path(orphan['path']).name != 'leaf-spine-s131-c1-large-first':
        raise ValueError('approved interrupted condition changed')
    if OUT.exists():
        raise FileExistsError('recovery already attempted; will not overwrite or retry: ' + str(OUT))
    return old, rows, pending


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--worker', nargs=2, type=int)
    args = parser.parse_args()
    os.chdir(ROOT)
    if args.worker:
        if args.worker[0] != 149 or args.worker[1] not in (1, 2):
            raise ValueError('only previously unattempted seed 149 planning is approved')
        if frozen.load(OUT / 'manifest.json')['status'] != 'running':
            raise ValueError('worker needs an active recovery campaign')
        frozen.OUT = OUT
        frozen.worker(*args.worker)
        return
    old, rows, pending = preflight()
    overview = dict(previous_statuses=dict(Counter(r['status'] for r in rows)),
                    pending=len(pending), pending_by_input=dict(Counter(f'{f}-s{s}' for f, s, _, _ in pending)))
    print(json.dumps(overview), flush=True)
    if args.dry_run:
        return
    create_output(OUT)
    manifest = dict(status='running', started_unix=time.time(), pid=os.getpid(),
                    command=[sys.executable, str(Path(__file__).resolve())], approval='User confirmed 102-cell recovery',
                    **overview, planned_conditions=360, new_processed=0, retries=False,
                    ns3_timeout_s=120, planning_timeout_s=1800,
                    source_sha256=old['source_sha256'], backend=old['backend'], script_sha256=digest(__file__),
                    previous_manifest_sha256=digest(PREVIOUS / 'manifest.json'),
                    previous_summary_sha256=digest(PREVIOUS / 'summary.csv'),
                    python=sys.version, platform=platform.platform(), affinity=sorted(os.sched_getaffinity(0)),
                    cpu=Path('/proc/cpuinfo').read_text().split('\n\n')[0],
                    boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                    native_sha256={name: digest(ROOT / 'build' / name)
                                   for name in ('dependency_partial.so', 'dependency_prefix.so')})

    def persist():
        temporary = OUT / 'summary.csv.tmp'
        with temporary.open('w') as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        temporary.replace(OUT / 'summary.csv')
        manifest.update(processed=len(rows), statuses=dict(Counter(r['status'] for r in rows)))
        frozen.save(OUT / 'manifest.json', manifest)

    frozen.save(OUT / 'inventory.json', dict(conditions=conditions(), pending=pending, preserved=rows))
    persist()
    try:
        for fabric, seed, slots, method in pending:
            source = plan_source(fabric, seed, method)
            folder = OUT / 'plans' / f'leaf-spine-s{seed}'
            if source.parent == folder and not folder.exists():
                if seed != 149:
                    raise ValueError('unexpected new planning input')
                make_leaf_plans(seed)
            row = dict(topology=fabric, seed=seed, slots=slots, method=method, origin='recovery-new')
            if not (source / 'plan.json').exists():
                row.update(status='unavailable-plan', path=str(source), error='Planning failed/timed out; no retry.')
            else:
                plan = frozen.read_plan(source)
                if [vars(f) for f in plan.messages] != [vars(f) for f in demand(128, 4 * 2**20, 'zipf', seed)]:
                    raise ValueError('frozen input changed')
                path = OUT / 'runs' / f'{fabric}-s{seed}-c{slots}-{method}'
                print('REPLAY', str(path), 'timeout 120 s', flush=True)
                manifest.update(current=dict(row, path=str(path), plan_source=str(source),
                                             plan_sha256=digest(source / 'plan.json')))
                frozen.save(OUT / 'manifest.json', manifest)
                result = run(plan, network_for(fabric, '128', 'heterogeneous'), path, slots,
                             timeout_s=120, reference=frozen.old_run(fabric, seed, method) if slots == 1 else None)
                row.update(path=str(path), **replay_fields(result))
            rows.append(row)
            manifest.update(new_processed=manifest['new_processed'] + 1, last=row)
            persist()
            print(json.dumps(row), flush=True)
            if row['status'] == 'success':
                frozen.compress_traces(Path(row['path']))
        if len(rows) != 360:
            raise ValueError('incomplete condition accounting')
        manifest['status'] = 'completed-with-failures'
    except BaseException as exc:
        manifest.update(status='failed', error=repr(exc))
        raise
    finally:
        manifest.update(finished_unix=time.time(), peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        frozen.save(OUT / 'manifest.json', manifest)


if __name__ == '__main__':
    main()
