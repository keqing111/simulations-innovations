"""Continue only unattempted cells of the approved frozen sensitivity matrix.

Existing successes AND failures remain immutable. No retries. One failed cell
does not suppress unrelated conditions. Original algorithm/runtime/configuration
are unchanged. Missing Leaf-Spine plans use the original two planning phases.
"""
import argparse
import csv
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
PREVIOUS = ROOT / 'results/revision-concurrency-20261122'
OUT = ROOT / 'results/revision-concurrency-continue-20261123'
sys.path[:0] = [str(ROOT), str(ROOT / 'revision_20261122')]
import run_study as frozen
from resource_order.benchmark import network_for
from resource_order.experiments import demand
from resource_order.scheduler import baseline, construct, interleaved_ranks
from resource_order.pairwise_control import pairwise_xor
from replay import run, digest


def make_leaf_plans(seed):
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
        command = [sys.executable, '-u', str(Path(__file__).resolve()), '--worker', str(seed), str(phase)]
        started = time.monotonic()
        with (folder / f'phase{phase}.log').open('x') as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            while process.poll() is None:
                elapsed = time.monotonic() - started
                print(json.dumps(dict(planning_seed=seed, phase=phase, pid=process.pid,
                                      elapsed_s=round(elapsed, 1))), flush=True)
                if elapsed >= 1800:
                    print('HARD TIMEOUT: terminating planning process', process.pid, flush=True)
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
                    frozen.save(folder / f'phase{phase}-timeout.json',
                                dict(status='timeout', limit_s=1800, command=command))
                    return  # Retain successful phase 1 and all simple plans.
                time.sleep(min(30, max(.1, 1800 - elapsed)))
            if process.returncode:
                frozen.save(folder / f'phase{phase}-failure.json',
                            dict(status='failed', returncode=process.returncode, command=command))
                return


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', nargs=2, type=int)
    args = parser.parse_args()
    os.chdir(ROOT)
    if args.worker:
        frozen.OUT = OUT
        frozen.worker(*args.worker)
        return
    old = frozen.load(PREVIOUS / 'manifest.json')
    if old['status'] not in ('failed', 'completed'):
        raise ValueError('previous campaign has not terminated')
    for name, expected in old['source_sha256'].items():
        if digest(ROOT / 'resource_order' / name) != expected:
            raise ValueError('frozen source changed: ' + name)
    OUT.mkdir(parents=True, exist_ok=False)
    previous_rows = list(csv.DictReader((PREVIOUS / 'summary.csv').open()))
    previous = {(r['topology'], int(r['seed']), int(r['slots']), r['method']): r
                for r in previous_rows}
    if len(previous) != len(previous_rows):
        raise ValueError('duplicate historical condition')
    rows = []
    fields = ('topology', 'seed', 'slots', 'method', 'status', 'delivery_ns', 'ack_drain_ns',
              'peak_send_slots', 'peak_receive_slots', 'wall_s', 'historical_exact', 'path', 'error', 'origin')
    manifest = dict(status='running', started_unix=time.time(), pid=os.getpid(),
                    command=[sys.executable, str(Path(__file__).resolve())],
                    source_sha256=old['source_sha256'], script_sha256=digest(__file__),
                    previous_manifest_sha256=digest(PREVIOUS / 'manifest.json'),
                    previous_summary_sha256=digest(PREVIOUS / 'summary.csv'),
                    previously_attempted=len(previous), planned_conditions=360,
                    ns3_timeout_s=120, planning_timeout_s=1800, retries=False,
                    backend=old['isolated_build'], python=sys.version,
                    affinity=sorted(os.sched_getaffinity(0)))
    frozen.save(OUT / 'manifest.json', manifest)

    def record(row):
        rows.append(row)
        temporary = OUT / 'summary.csv.tmp'
        with temporary.open('w') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        temporary.replace(OUT / 'summary.csv')
        manifest.update(processed=len(rows), last=row)
        frozen.save(OUT / 'manifest.json', manifest)
        print(json.dumps(row), flush=True)

    try:
        for seed in frozen.SEEDS:
            for fabric in ('tree', 'leaf-spine'):
                if fabric == 'leaf-spine' and seed != 83:
                    make_leaf_plans(seed)
                net = network_for(fabric, '128', 'heterogeneous')
                for slots in frozen.SLOTS:
                    for method in frozen.METHODS:
                        key = (fabric, seed, slots, method)
                        if key in previous:
                            record(dict(previous[key], origin='previous-attempt-no-retry'))
                            continue
                        historical = frozen.old_run(fabric, seed, method)
                        source = historical or OUT / 'plans' / f'leaf-spine-s{seed}' / method
                        row = dict(topology=fabric, seed=seed, slots=slots, method=method, origin='new')
                        if not (source / 'plan.json').exists():
                            record(dict(row, status='unavailable-plan', path=str(source),
                                        error='Planning failed/timed out; no replay or retry.'))
                            continue
                        plan = frozen.read_plan(source)
                        if [vars(f) for f in plan.messages] != [vars(f) for f in demand(128, 4 * 2**20, 'zipf', seed)]:
                            raise ValueError('input changed')
                        path = OUT / 'runs' / f'{fabric}-s{seed}-c{slots}-{method}'
                        print('REPLAY', str(path), 'hard timeout 120 s', flush=True)
                        result = run(plan, net, path, slots, reference=historical if slots == 1 else None)
                        record(dict(row, path=str(path), **{k: result.get(k) for k in fields
                                      if k not in row and k not in ('path', 'origin')}))
                        if result['status'] == 'success':
                            frozen.compress_traces(path)
        if len(rows) != 360:
            raise ValueError('condition accounting is incomplete')
        manifest['status'] = 'completed' if all(r['status'] == 'success' for r in rows) else 'completed-with-failures'
    except BaseException as exc:
        manifest.update(status='failed', error=repr(exc))
        raise
    finally:
        manifest.update(finished_unix=time.time(), peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        frozen.save(OUT / 'manifest.json', manifest)


if __name__ == '__main__':
    main()
