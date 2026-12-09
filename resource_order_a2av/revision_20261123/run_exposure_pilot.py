"""Development-only pilot; no mutation of the submitted method or old runs.

Original tree / seed 83 / Zipf 1.2 / 128 GPUs / 4 MiB per sender, slots 1/2/4.
Each new plan starts from the SAME frozen phase-one grouping. Selection uses
no ns-3 feedback. A timed-out planner is retained but not replayed as converged.
No retries. 1800 s per planning job and 120 s per packet replay.
"""
import argparse
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'results/revision-exposure-pilot-20261123'
BASE = ROOT / 'results/tree-heldout83-4m-base-01/tree-zipf-s83-4096k-cover-joint'
CHECKPOINT = BASE.with_suffix('.planning.json')
sys.path[:0] = [str(ROOT), str(ROOT / 'revision_20261122')]
from resource_order.benchmark import network_for
from resource_order.cover import cover_plan
from resource_order.exposure_refinement import minimize_exposure
from replay import run, digest
from run_study import read_plan, save, load, compress_traces
from build_profile import build


def worker(slots):
    folder = OUT / f'c{slots}'
    folder.mkdir(parents=True, exist_ok=False)
    state = load(CHECKPOINT)
    if state['history'][-1]['move'] is not None:
        raise ValueError('phase-one input is unfinished')
    plan = read_plan(BASE)
    cover = tuple(tuple(row) for row in state['cover'])
    ranks = tuple(state['rank_order'])
    if cover_plan(plan.messages, cover, ranks).dependency_key() != plan.dependency_key():
        raise ValueError('input cover and plan differ')
    net = network_for('tree', '128', 'heterogeneous')
    manifest = load(OUT / 'manifest.json')
    library = Path(manifest['native_profile']['binary'])
    if digest(library) != manifest['native_profile']['binary_sha256']:
        raise ValueError('native profile changed')
    history = []
    started = time.perf_counter()

    def record(current, step):
        history.append(step)
        save(folder / 'planning.json', dict(status='stationary' if step['adjacent_swap'] is None else 'planning',
             cover=current, rank_order=ranks, slots=slots, history=history,
             planning_s=time.perf_counter() - started))
        if len(history) % 10 == 0 or step['adjacent_swap'] is None:
            print(json.dumps(dict(slots=slots, iteration=step['iteration'], exposure_us2=step['exposure_us2'],
                                  stationary=step['adjacent_swap'] is None,
                                  elapsed_s=time.perf_counter() - started)), flush=True)

    status = 'failed'
    try:
        final, history = minimize_exposure(plan.messages, cover, net, slots=slots,
                                          rank_order=ranks, on_step=record, native_library=library)
        updated = cover_plan(plan.messages, final, ranks)
        save(folder / 'plan.json', dict(messages=[vars(f) for f in updated.messages], order=updated.order))
        status = 'completed'
    finally:
        usage = resource.getrusage(resource.RUSAGE_SELF)
        save(folder / 'planning-usage.json', dict(status=status, planning_s=time.perf_counter()-started,
             peak_rss_kib=usage.ru_maxrss, user_cpu_s=usage.ru_utime, system_cpu_s=usage.ru_stime,
             scope='New second-phase process including checkpoints; not total two-phase planning.'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', type=int, choices=(1, 2, 4))
    args = parser.parse_args()
    os.chdir(ROOT)
    if args.worker:
        worker(args.worker)
        return
    OUT.mkdir(parents=True, exist_ok=False)
    library = build()
    sources = ('concurrent_predict.py', 'concurrent_profile.cpp', 'exposure_refinement.py', 'cover.py',
               'model.py', 'refinement.py', 'benchmark.py', 'topology.py', 'simai.py')
    manifest = dict(status='running', pid=os.getpid(), started_unix=time.time(),
                    development_input=True, seeds=[83], slots=[1, 2, 4], gpu_count=128,
                    topology='tree-heterogeneous', bytes_per_sender=4*2**20,
                    checkpoint_sha256=digest(CHECKPOINT), base_plan_sha256=digest(BASE/'plan.json'),
                    sources={s: digest(ROOT/'resource_order'/s) for s in sources},
                    script_sha256=digest(__file__), ns3_timeout_s=120, planning_timeout_s=1800,
                    native_profile=load(library.parent/'manifest.json'),
                    rows=[], retries=False)
    save(OUT / 'manifest.json', manifest)
    try:
        for slots in (1, 2, 4):
            command = [sys.executable, '-u', str(Path(__file__).resolve()), '--worker', str(slots)]
            start = time.monotonic()
            with (OUT / f'c{slots}.log').open('x') as log:
                process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                timed_out = False
                while process.poll() is None:
                    elapsed = time.monotonic() - start
                    print(json.dumps(dict(slots=slots, phase='planning', pid=process.pid,
                                          elapsed_s=round(elapsed, 1))), flush=True)
                    if elapsed >= 1800:
                        print('HARD TIMEOUT: terminating planning process', process.pid, flush=True)
                        os.killpg(process.pid, signal.SIGTERM)
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            os.killpg(process.pid, signal.SIGKILL)
                            process.wait()
                        timed_out = True
                        break
                    time.sleep(min(30, max(.1, 1800-elapsed)))
            if timed_out or process.returncode:
                manifest['rows'].append(dict(slots=slots, status='planning-timeout' if timed_out else 'planning-failed',
                                             returncode=process.returncode))
                save(OUT/'manifest.json', manifest)
                continue
            plan = read_plan(OUT / f'c{slots}')
            net = network_for('tree', '128', 'heterogeneous')
            path = OUT / f'c{slots}' / 'replay'
            print('REPLAY', path, 'hard timeout 120 s', flush=True)
            result = run(plan, net, path, slots)
            manifest['rows'].append(dict(slots=slots, status=result['status'],
                 delivery_ns=result.get('delivery_ns'), path=str(path), error=result.get('error')))
            save(OUT/'manifest.json', manifest)
            if result['status'] == 'success':
                compress_traces(path)
        manifest['status'] = 'completed' if all(r['status']=='success' for r in manifest['rows']) else 'completed-with-failures'
    except BaseException as exc:
        manifest.update(status='failed', error=repr(exc))
        raise
    finally:
        manifest['finished_unix'] = time.time()
        save(OUT/'manifest.json', manifest)


if __name__ == '__main__':
    main()
