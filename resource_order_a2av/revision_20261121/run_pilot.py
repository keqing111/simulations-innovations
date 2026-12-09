"""Approved seed-83 topology pilot. Frozen planners and transport, fresh outputs.

No algorithm changes, retries, best-checkpoint selection, or extra demand seeds.
RSS is RUSAGE_SELF for each fresh Python driver, including its planner and I/O
but excluding ns-3 child RSS. Planning wall times remain in existing checkpoints.
"""
import argparse
import csv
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
OUT = ROOT / 'results/revision-leaf-spine83-20261121'
sys.path.insert(0, str(ROOT))


def save(path, data):
    path.write_text(json.dumps(data, indent=2) + '\n')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def worker(kind):
    started = time.perf_counter()
    status = 'failed'
    try:
        stem = 'leaf-spine-zipf-s83-4096k-cover-joint'
        if kind == 'base':
            from resource_order.benchmark import main
            sys.argv = ['benchmark', '--output', str(OUT/'base'), '--scale', '128',
                        '--topologies', 'leaf-spine', '--profile', 'heterogeneous',
                        '--loads', 'zipf', '--seeds', '83', '--kib', '4096',
                        '--methods', 'spreadout', 'spreadout-server', 'small-first',
                        'large-first', 'no-resource', 'cover-joint',
                        '--native-bound', str(ROOT/'build/dependency_partial.so')]
            code = main()
        elif kind == 'refine':
            from resource_order.refinement import main
            sys.argv = ['refinement', '--base-run', str(OUT/'base'/stem),
                        '--checkpoint', str(OUT/'base'/(stem+'.planning.json')),
                        '--output', str(OUT/'refine'), '--scale', '128',
                        '--topology', 'leaf-spine',
                        '--native-bound', str(ROOT/'build/dependency_prefix.so')]
            code = main()
        else:
            from resource_order.benchmark import network_for
            from resource_order.model import Message
            from resource_order.pairwise_control import pairwise_xor, check_inputs
            from resource_order.scheduler import interleaved_ranks
            from resource_order.simai import run
            ref = OUT/'base/leaf-spine-zipf-s83-4096k-spreadout'
            flows = tuple(Message(**m) for m in json.loads((ref/'plan.json').read_text())['messages'])
            net = network_for('leaf-spine', '128', 'heterogeneous')
            rows = []
            for method in ('pairwise-xor', 'pairwise-xor-server'):
                began = time.perf_counter()
                ranks = interleaved_ranks(net, across_racks=False) if method.endswith('server') else None
                plan = pairwise_xor(flows, 128, ranks)
                planning_s = time.perf_counter()-began
                check_inputs(plan, net, ref)
                result = run(plan, net, OUT/method, '/home/julius/fast/SimAI/bin/SimAI_simulator')
                rows.append(dict(method=method, status=result['status'],
                                 delivery_ns=result.get('delivery_ns'), planning_s=planning_s))
                save(OUT/'xor-results.json', rows)
                print(json.dumps(rows[-1]), flush=True)
                if result['status'] != 'success':
                    raise RuntimeError('ns-3 failed; no automatic retry')
            code = 0
        if code:
            raise RuntimeError(f'{kind} exited with code {code}')
        status = 'completed'
    finally:
        usage = resource.getrusage(resource.RUSAGE_SELF)
        save(OUT/(kind+'-process-usage.json'), dict(
            status=status, elapsed_s=time.perf_counter()-started,
            user_cpu_s=usage.ru_utime, system_cpu_s=usage.ru_stime,
            peak_rss_kib=usage.ru_maxrss,
            scope='Fresh Python driver including planner, imports, JSON and replay I/O; excludes ns-3 child RSS. Not pure optimizer-only allocation.'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--worker', choices=['base', 'refine', 'xor'])
    args = parser.parse_args()
    os.chdir(ROOT)
    if args.worker:
        worker(args.worker)
        return
    old = json.loads((ROOT/'results/tree-heldout83-4m-leximax-01/manifest.json').read_text())
    base = json.loads((ROOT/'results/tree-heldout83-4m-base-01/manifest.json').read_text())
    sources = {name:digest(ROOT/'resource_order'/name) for name in
               ('cover.py', 'refinement.py', 'experiments.py', 'topology.py', 'model.py', 'simai.py', 'scheduler.py')}
    assert all(old['source_sha256'][k] == v for k,v in sources.items()), 'Frozen source changed'
    assert digest(ROOT/'build/dependency_prefix.so') == old['native_sha256']
    assert digest(ROOT/'build/dependency_partial.so') == base['native_bound_sha256']
    from resource_order.experiments import demand
    prior_path = ROOT/'results/tree-heldout83-4m-leximax-01/final'
    prior_messages = json.loads((prior_path/'plan.json').read_text())['messages']
    assert [vars(f) for f in demand(128, 4*2**20, 'zipf', 83)] == prior_messages
    prior_result = json.loads((prior_path/'result.json').read_text())
    assert all(digest(Path(path)) == sha for path,sha in prior_result['backend_sha256'].items()), 'Backend files changed'
    OUT.mkdir(parents=True, exist_ok=False)
    manifest = dict(status='running', started_unix=time.time(), pid=os.getpid(),
                    demand_seed=83, gpus=128, kib_per_sender=4096, zipf_alpha=1.2,
                    topology='leaf-spine', profile='heterogeneous', source_sha256=sources,
                    protocol=str(Path(__file__).with_name('EXPERIMENT_PLAN.md')),
                    runner_sha256=digest(Path(__file__)),
                    python=sys.version, platform=platform.platform(),
                    cpu_affinity=sorted(os.sched_getaffinity(0)),
                    cpu_info=Path('/proc/cpuinfo').read_text().split('\n\n')[0],
                    hard_timeout_s=10800, timeout_scope='entire pilot including replay',
                    ns3_timeout_s=120, concurrent_study_jobs=1)
    save(OUT/'manifest.json', manifest)
    deadline=time.monotonic()+10800
    try:
        for phase in ('base', 'xor', 'refine'):
            command=[sys.executable, '-u', str(Path(__file__).resolve()), '--worker', phase]
            print(f'Start {phase}: {command}', flush=True)
            with (OUT/(phase+'.log')).open('x') as log:
                with subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True) as proc:
                    while proc.poll() is None:
                        if time.monotonic() >= deadline:
                            print('Hard timeout: stopping pilot process group', flush=True)
                            # Outer timeout also covers a Python worker in native code.
                            os.killpg(proc.pid, signal.SIGKILL)
                            raise TimeoutError('approved 3-hour whole-pilot limit')
                        print(json.dumps(dict(phase=phase, pid=proc.pid, alive=True,
                                              log_bytes=(OUT/(phase+'.log')).stat().st_size)), flush=True)
                        time.sleep(30)
                    if proc.returncode:
                        raise RuntimeError(f'{phase} failed with {proc.returncode}; no retry')
        manifest['status']='completed'
    except BaseException as exc:
        manifest.update(status='failed', error=repr(exc))
        raise
    finally:
        manifest['finished_unix']=time.time()
        save(OUT/'manifest.json', manifest)


if __name__ == '__main__':
    main()
