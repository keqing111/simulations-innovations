"""Sequential monitor for the two commands approved with '两项都执行'.

No scientific configuration changes and no retries. Per-job hard timeouts are
owned by the already-approved scripts. Independent second task still runs if
the first task fails. All output and process identities are retained locally.
"""
import json
import os
from pathlib import Path
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'results/revision-approved-pair-20261123'
TASKS = (
    ('exposure-pilot', ['python3', '-u', 'revision_20261123/run_exposure_pilot.py'],
     ROOT / 'results/revision-exposure-pilot-20261123/manifest.json'),
    ('frozen-continuation', ['python3', '-u', 'revision_20261123/continue_study.py'],
     ROOT / 'results/revision-concurrency-continue-20261123/manifest.json'),
)


def save(state):
    temporary = OUT / 'manifest.json.tmp'
    temporary.write_text(json.dumps(state, indent=2, ensure_ascii=False) + '\n')
    temporary.replace(OUT / 'manifest.json')


def main():
    OUT.mkdir(parents=True, exist_ok=False)
    state = dict(status='running', pid=os.getpid(), started_unix=time.time(),
                 authorization='两项都执行', order='serial; avoid concurrent planning/replay interference',
                 tasks=[], retries=False)
    save(state)
    try:
        for name, command, child_manifest in TASKS:
            task = dict(name=name, command=command, status='starting', started_unix=time.time())
            state['tasks'].append(task)
            save(state)
            with (OUT / (name + '.log')).open('x') as output:
                process = subprocess.Popen(command, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT,
                                           start_new_session=True)
                task.update(pid=process.pid, status='running')
                save(state)
                print(json.dumps(dict(event='started', **task)), flush=True)
                while process.poll() is None:
                    task['checked_unix'] = time.time()
                    task['elapsed_s'] = task['checked_unix'] - task['started_unix']
                    if child_manifest.exists():
                        child = json.loads(child_manifest.read_text())
                        task['child_status'] = child['status']
                        task['processed'] = child.get('processed', len(child.get('rows', [])))
                    save(state)
                    print(json.dumps(dict(event='alive', name=name, pid=process.pid,
                                          elapsed_s=round(task['elapsed_s'], 1),
                                          child_status=task.get('child_status'), processed=task.get('processed'))), flush=True)
                    time.sleep(30)
                task.update(returncode=process.returncode, finished_unix=time.time(), status='exited')
                if child_manifest.exists():
                    task['child_status'] = json.loads(child_manifest.read_text())['status']
                save(state)
                print(json.dumps(dict(event='exited', **task)), flush=True)
        state['status'] = 'finished'
    except BaseException as exc:
        state.update(status='monitor-failed', error=repr(exc))
        raise
    finally:
        state['finished_unix'] = time.time()
        save(state)


if __name__ == '__main__':
    main()
