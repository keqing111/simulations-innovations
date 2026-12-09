"""Observe the approved run and refresh local reports, without restarting it."""
import json
from pathlib import Path
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
OUT=ROOT/'results/revision-concurrency-20261122'

def main():
    last_render=0;last_count=-1
    with (OUT/'monitor.log').open('x') as log:
        while True:
            state=json.loads((OUT/'manifest.json').read_text())
            alive=Path(f"/proc/{state['pid']}").exists()
            count=state.get('completed',0)
            log.write(json.dumps(dict(time_unix=time.time(),pid=state['pid'],alive=alive,
                                       status=state['status'],completed=count))+'\n');log.flush()
            terminal=state['status']!='running' or not alive
            if terminal or (count!=last_count and time.monotonic()-last_render>300):
                result=subprocess.run([sys.executable,str(HERE/'summarize.py')],cwd=ROOT,
                                      stdout=log,stderr=log,timeout=90)
                log.flush();last_render=time.monotonic();last_count=count
                if result.returncode:print('Report error; see monitor.log',flush=True)
            if terminal:
                print(json.dumps(dict(status=state['status'],alive=alive,completed=count)),flush=True)
                return
            time.sleep(30)

if __name__=='__main__':main()
