"""Planning-only measurement of missing RSS; frozen algorithms, no replay/retry.

Fresh subprocess per phase. Phase two starts from its historical phase-one
checkpoint so that each measurement independently repeats the original job.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import resource
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'revision_20261123'))
from planner_summary import locations

OUT = ROOT / 'results/revision-planner-memory-20261125'
SEEDS = (83, 97, 109, 131, 149)


def read(path):
    return json.loads(Path(path).read_text())


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, value):
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, indent=2) + '\n')
    temporary.replace(path)


def worker(topology, seed, phase):
    from resource_order.benchmark import network_for
    from resource_order.experiments import demand
    from resource_order.cover import initial_cover, cover_plan, minimize_joint
    from resource_order.refinement import minimize_leximax
    from resource_order.scheduler import interleaved_ranks

    folder = OUT / f'{topology}-s{seed}-phase{phase}'
    folder.mkdir(exist_ok=False)
    net = network_for(topology, '128', 'heterogeneous')
    flows = demand(128, 4 * 2**20, 'zipf', seed)
    ranks = interleaved_ranks(net, across_racks=False)
    expected_path = locations(ROOT, topology, seed, phase)[0]
    initial = initial_cover(ranks)
    if phase == 2:
        prior = read(locations(ROOT, topology, seed, 1)[0])
        assert prior['rank_order'] == list(ranks)
        initial = tuple(tuple(row) for row in prior['cover'])
        del prior
    # Input identity is checked against the original serialized demand, not
    # merely against the seed value.
    plan_path = (expected_path.parent / ('plan.json' if phase == 1 else 'final/plan.json'))
    original_messages = read(plan_path)['messages']
    assert [vars(message) for message in flows] == original_messages
    del original_messages
    save(folder / 'provenance.json', dict(checkpoint=str(expected_path),
         checkpoint_sha256=digest(expected_path), input_plan=str(plan_path),
         input_plan_sha256=digest(plan_path), affinity=sorted(os.sched_getaffinity(0))))
    history = []
    started = time.perf_counter()
    status = 'failed'
    measured = None
    def checkpoint(cover, record):
        history.append(record)
        save(folder / 'checkpoint.json', dict(cover=cover, history=history,
             planning_s=time.perf_counter()-started,
             status='stationary' if record['move'] is None else 'planning'))
        if len(history) % 100 == 0 or record['move'] is None:
            print(json.dumps(dict(scans=len(history), elapsed_s=time.perf_counter()-started)), flush=True)
    try:
        if phase == 1:
            final, _ = minimize_joint(flows, initial, net, on_step=checkpoint,
                cache_pairs=True, native_bound=ROOT / 'build/dependency_partial.so')
        else:
            final, _ = minimize_leximax(flows, initial, net, on_step=checkpoint,
                cache_pairs=True, native_bound=ROOT / 'build/dependency_prefix.so',
                critical_pruning=False)
        cover_plan(flows, final, ranks)  # validates coverage without replay
        measured = (time.perf_counter()-started, resource.getrusage(resource.RUSAGE_SELF))
        expected = read(expected_path)
        assert [list(row) for row in final] == expected['cover'], 'final cover changed'
        assert json.loads(json.dumps([r['move'] for r in history])) == [r['move'] for r in expected['history']], 'trajectory changed'
        status = 'completed'
    finally:
        elapsed, usage = measured or (time.perf_counter()-started, resource.getrusage(resource.RUSAGE_SELF))
        save(folder / 'usage.json', dict(status=status,
             planning_s=elapsed, scans=len(history),
             accepted_exchanges=len(history)-1 if status == 'completed' else None,
             peak_rss_mib=usage.ru_maxrss/1024, user_cpu_s=usage.ru_utime,
             system_cpu_s=usage.ru_stime,
             scope='Fresh phase worker, including imports, input validation and checkpoints; no ns-3.'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', nargs=3, metavar=('TOPOLOGY', 'SEED', 'PHASE'))
    args = parser.parse_args()
    if args.worker:
        topology, seed, phase = args.worker
        worker(topology, int(seed), int(phase))
        return
    OUT.mkdir(exist_ok=False)
    sources = list((ROOT / 'resource_order').glob('*.py'))
    hashes = {p.name: digest(p) for p in sources}
    old = read(ROOT / 'results/tree-heldout83-4m-leximax-01/manifest.json')
    for name in ('cover.py', 'refinement.py', 'experiments.py', 'topology.py', 'model.py', 'scheduler.py'):
        assert hashes[name] == old['source_sha256'][name], name
    assert digest(ROOT / 'build/dependency_prefix.so') == old['native_sha256']
    old_base = read(ROOT / 'results/tree-heldout83-4m-base-01/manifest.json')
    assert digest(ROOT / 'build/dependency_partial.so') == old_base['native_bound_sha256']
    jobs = [('tree', seed, phase) for seed in SEEDS for phase in (1, 2)]
    jobs += [('leaf-spine', 83, phase) for phase in (1, 2)]
    save(OUT / 'manifest.json', dict(started_unix=time.time(), jobs=jobs,
         platform=platform.platform(), python=sys.version, cpuinfo=Path('/proc/cpuinfo').read_text(),
         affinity=sorted(os.sched_getaffinity(0)), source_sha256=hashes,
         runner_sha256=digest(__file__), phase_timeout_s=1800, replay=False,
         authorization='User requested rerun of missing memory measurements, 2026-11-25.'))
    outcomes = []
    for topology, seed, phase in jobs:
        command = [sys.executable, '-u', __file__, '--worker', topology, str(seed), str(phase)]
        began = time.monotonic()
        timeout = False
        log = OUT / f'{topology}-s{seed}-phase{phase}.log'
        with log.open('x') as stream:
            process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
            previous_size, unchanged = -1, 0
            while process.poll() is None:
                elapsed = time.monotonic()-began
                if elapsed >= 1800:
                    timeout = True
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
                    break
                current_size = log.stat().st_size
                unchanged = unchanged + 1 if current_size == previous_size else 0
                previous_size = current_size
                print(json.dumps(dict(job=[topology, seed, phase], pid=process.pid,
                     elapsed_s=round(elapsed, 1), advisory='output_stall' if unchanged == 3 else None)), flush=True)
                time.sleep(30)
        outcomes.append(dict(job=[topology, seed, phase], command=command,
             exit_code=process.returncode, timeout=timeout, elapsed_s=time.monotonic()-began))
        save(OUT / 'status.json', dict(completed_jobs=outcomes, total_jobs=len(jobs)))
        if process.returncode or timeout:
            raise RuntimeError('Stopped on failure; no automatic retry. See ' + str(log))
    print('All planning-only measurements completed.', flush=True)


if __name__ == '__main__':
    main()
