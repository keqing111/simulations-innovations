"""One development input, concurrency-aware phases; authorized 2026-11-24.

Tree / seed 83 / 128 GPU / Zipf 1.2 / 4 MiB per sender / C=4.
Same initial cover as frozen phase one. Two packet replays (scalar and refine).
No retry, no test-result selection, no packet feedback to the planner.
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
sys.path[:0] = [str(ROOT), str(ROOT / 'revision_20261122')]
from resource_order.benchmark import network_for
from resource_order.cover import initial_cover, cover_plan
from resource_order.experiments import demand
from revision_20261123.concurrent_refinement import minimize
from revision_20261123.build_multislot import build
from revision_20261123.resume_study import deadline_command
from replay import run, digest
from run_study import read_plan, save, load, write_plan, compress_traces

OUT = ROOT / 'results/revision-multislot-pilot-20261123'
BASE = ROOT / 'results/tree-heldout83-4m-base-01/tree-zipf-s83-4096k-cover-joint'
CHECKPOINT = BASE.with_suffix('.planning.json')
SLOTS = 4


def worker(phase):
    folder = OUT / phase
    folder.mkdir(parents=True, exist_ok=False)
    manifest = load(OUT / 'manifest.json')
    library = Path(manifest['native']['binary'])
    if digest(library) != manifest['native']['binary_sha256']:
        raise ValueError('native library changed')
    state = load(CHECKPOINT)
    plan = read_plan(BASE)
    if [vars(f) for f in plan.messages] != [vars(f) for f in demand(128, 4*2**20, 'zipf', 83)]:
        raise ValueError('frozen input differs from expected demand')
    ranks = tuple(state['rank_order'])
    if cover_plan(plan.messages, state['cover'], ranks).dependency_key() != plan.dependency_key():
        raise ValueError('base input queues differ')
    cover = initial_cover(ranks)
    if phase == 'refine':
        scalar = load(OUT / 'scalar/planning.json')
        if scalar['history'][-1]['move'] is not None:
            raise ValueError('scalar phase did not converge')
        cover = tuple(tuple(row) for row in scalar['cover'])
    net = network_for('tree', '128', 'heterogeneous')
    started = time.perf_counter()
    history = []

    def checkpoint(current, step):
        history.append(step)
        save(folder/'planning.json', dict(status='stationary' if step['move'] is None else 'planning',
            cover=current, rank_order=ranks, history=history, slots=SLOTS,
            planning_s=time.perf_counter()-started))
        if len(history) % 25 == 0 or step['move'] is None:
            print(json.dumps(dict(phase=phase, iteration=step['iteration'], joint_us=step['joint_us'],
                elapsed_s=time.perf_counter()-started, stationary=step['move'] is None)), flush=True)

    status = 'failed'
    try:
        final, _ = minimize(plan.messages, cover, net, slots=SLOTS, native_library=library,
                            phase=phase, on_step=checkpoint)
        write_plan(folder/'plan', cover_plan(plan.messages, final, ranks))
        status = 'completed'
    finally:
        usage = resource.getrusage(resource.RUSAGE_SELF)
        save(folder/'planning-usage.json', dict(status=status, planning_s=time.perf_counter()-started,
            user_cpu_s=usage.ru_utime, system_cpu_s=usage.ru_stime, peak_rss_kib=usage.ru_maxrss,
            scope='Per-phase worker; wall includes checkpoints, excludes compilation and replay.'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', choices=('scalar', 'refine'))
    args = parser.parse_args()
    os.chdir(ROOT)
    if args.worker:
        worker(args.worker)
        return
    OUT.mkdir(parents=True, exist_ok=False)
    library = build()
    manifest = dict(status='running', pid=os.getpid(), started_unix=time.time(), development_input=True,
        seed=83, slots=SLOTS, topology='tree', gpus=128, bytes_per_sender=4*2**20,
        native=load(library.parent/'manifest.json'), input_sha256=digest(BASE/'plan.json'),
        checkpoint_sha256=digest(CHECKPOINT), ns3_timeout_s=120, planning_timeout_s=1800, retries=False,
        sources={str(p.relative_to(ROOT)):digest(p) for p in (
            Path(__file__), Path(__file__).with_name('concurrent_refinement.py'),
            Path(__file__).with_name('multislot_prefix.py'), Path(__file__).with_name('multislot_prefix.cpp'),
            ROOT/'resource_order/cover.py', ROOT/'resource_order/refinement.py',
            ROOT/'resource_order/topology.py', ROOT/'revision_20261122/replay.py')}, rows=[])
    save(OUT/'manifest.json', manifest)
    try:
        for phase in ('scalar', 'refine'):
            command = deadline_command(
                [sys.executable, '-u', str(Path(__file__).resolve()), '--worker', phase], 1800)
            started = time.monotonic()
            timed_out = False
            with (OUT/f'{phase}.log').open('x') as log:
                process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                while process.poll() is None:
                    elapsed = time.monotonic()-started
                    print(json.dumps(dict(phase=phase, pid=process.pid, elapsed_s=round(elapsed,1))), flush=True)
                    if elapsed >= 1800:
                        print('HARD TIMEOUT: terminating planner', process.pid, flush=True)
                        os.killpg(process.pid, signal.SIGTERM)
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            os.killpg(process.pid, signal.SIGKILL)
                            process.wait()
                        timed_out = True
                        break
                    time.sleep(min(30, max(.1,1800-elapsed)))
            timed_out = timed_out or process.returncode in (124, 137)
            if timed_out or process.returncode:
                manifest['rows'].append(dict(phase=phase, status='planning-timeout' if timed_out else 'planning-failed',
                                             returncode=process.returncode))
                break  # A missing scalar phase cannot seed refinement.
            path = OUT/phase/'replay'
            print('REPLAY', path, 'hard timeout 120 s', flush=True)
            result = run(read_plan(OUT/phase/'plan'), network_for('tree','128','heterogeneous'), path, SLOTS)
            manifest['rows'].append(dict(phase=phase,status=result['status'],path=str(path),
                                         delivery_ns=result.get('delivery_ns'),error=result.get('error')))
            save(OUT/'manifest.json',manifest)
            if result['status']=='success':compress_traces(path)
        manifest['status']='completed' if len(manifest['rows'])==2 and all(
            r['status']=='success' for r in manifest['rows']) else 'completed-with-failures'
    except BaseException as exc:
        manifest.update(status='failed',error=repr(exc))
        raise
    finally:
        manifest['finished_unix']=time.time()
        save(OUT/'manifest.json',manifest)


if __name__=='__main__':
    main()
