"""Complete one tree planning case for RSS, using frozen planner functions.

Seed 109 is fixed before measurement; both phases run once in fresh processes.
No network replay, no algorithm edits, no automatic retry after a failure.
"""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure_planner_memory as original

OUT = original.ROOT / 'results/revision-tree-memory-s109-20261125'


def compact_save(path, value):
    # Preserve the same full checkpoint contents without pretty-print padding.
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, separators=(',', ':')) + '\n')
    temporary.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', type=int, choices=(1, 2))
    args = parser.parse_args()
    original.OUT = OUT
    if args.phase:
        original.save = compact_save
        original.worker('tree', 109, args.phase)
        return
    OUT.mkdir(exist_ok=False)
    prior = original.read(original.ROOT / 'results/tree-heldout83-4m-leximax-01/manifest.json')
    hashes = {name: original.digest(original.ROOT / 'resource_order' / name)
              for name in ('cover.py', 'refinement.py', 'experiments.py', 'topology.py', 'model.py', 'scheduler.py')}
    assert all(value == prior['source_sha256'][name] for name, value in hashes.items())
    assert original.digest(original.ROOT / 'build/dependency_prefix.so') == prior['native_sha256']
    original.save(OUT / 'manifest.json', dict(seed=109, topology='tree', timeout_per_phase_s=1800,
        source_sha256=hashes, runner_sha256=original.digest(__file__),
        base_runner_sha256=original.digest(original.__file__),
        note='Existing complete timings unchanged. Compact JSON changes observation I/O only.',
        authorization='2026-11-25: user requested measured or retained memory values in table.'))
    records = []
    for phase in (1, 2):
        command = [sys.executable, '-u', __file__, '--phase', str(phase)]
        started = time.monotonic()
        timed_out = False
        with (OUT / f'phase{phase}.log').open('x') as log:
            child = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            while child.poll() is None:
                elapsed = time.monotonic() - started
                print(json.dumps(dict(phase=phase, pid=child.pid, elapsed_s=round(elapsed, 1))), flush=True)
                if elapsed >= 1800:
                    timed_out = True
                    os.killpg(child.pid, signal.SIGTERM)
                    try:
                        child.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
                    break
                time.sleep(min(30, 1800-elapsed))
        records.append(dict(phase=phase, exit_code=child.returncode, timeout=timed_out))
        original.save(OUT / 'status.json', dict(phases=records))
        if child.returncode or timed_out:
            raise RuntimeError('Measurement stopped; no automatic retry.')


if __name__ == '__main__':
    main()
