"""Test-only native-capacity instrumentation of the UNMODIFIED optimizer.

Compare every step against a stationary saved trajectory. No ns-3, no restart
of an experiment, no production monkey-patch or changed search budget.
"""
import argparse
import ctypes
import hashlib
import json
from pathlib import Path
import signal
import subprocess
import tempfile
import time
from unittest.mock import patch

from resource_order import refinement
from resource_order.benchmark import network_for
from resource_order.capacity_bound import capacity_evaluator
from resource_order.cover import exchange
from resource_order.model import Message


class CapacityReplay:
    """Only replaces full capacity recomputation; forwards the exact same work."""
    def __init__(self,cover,library):
        self.cover=tuple(tuple(row) for row in cover)
        self.library=library;self.work=None;self.evaluate=None;self.calls=0

    def __call__(self,cover,work):
        if self.work is None:
            self.work=work;self.evaluate=capacity_evaluator(self.cover,work,self.library)
        elif work is not self.work:
            raise ValueError('optimizer work object unexpectedly changed')
        changed=[k for k,(a,b) in enumerate(zip(self.cover,cover)) if a!=b]
        if len(cover)!=len(self.cover):raise ValueError('cover size changed')
        self.calls+=1
        if not changed:return self.evaluate(0,0,())
        if len(changed)!=2:raise ValueError('not a two-group candidate')
        a,b=changed;cycle=tuple(s for s in range(len(cover[a])) if cover[a][s]!=self.cover[a][s])
        if any(cover[a][s]!=self.cover[b][s] or cover[b][s]!=self.cover[a][s] for s in cycle):
            raise ValueError('candidate is not an exchange')
        if any(cover[b][s]!=self.cover[b][s] for s in range(len(cover[b])) if s not in cycle):
            raise ValueError('candidate changed unmatched sources')
        return self.evaluate(a,b,cycle)

    def advance(self,cover,record):
        if tuple(tuple(row) for row in cover)!=self.cover:
            raise ValueError('checkpoint does not match replay base')
        move=record['move']
        if move is None:return
        self.close()
        self.cover=exchange(cover,move['a'],move['b'],move['cycle'])
        self.evaluate=capacity_evaluator(self.cover,self.work,self.library)

    def close(self):
        if self.evaluate is not None:self.evaluate.close()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--study',type=Path,required=True,help='completed supplement condition')
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.output.exists():p.error('choose a fresh output directory')
    expected_raw=(args.study/'leximax-planning.json').read_bytes();expected=json.loads(expected_raw)
    if expected['status']!='stationary':p.error('reference must be stationary')
    base_raw=(args.study/'cover-joint-planning.json').read_bytes();base=json.loads(base_raw)
    input_raw=(args.study/'input.json').read_bytes()
    flows=tuple(Message(**f) for f in json.loads(input_raw)['messages'])
    network=network_for('tree','128','heterogeneous')
    args.output.mkdir(parents=True)
    source=Path('resource_order/capacity_native.cpp');start=time.perf_counter()
    def timeout(*_):raise TimeoutError('trajectory diagnostic hard timeout, no retry')
    signal.signal(signal.SIGALRM,timeout);signal.alarm(1800)
    checks=[]
    with tempfile.TemporaryDirectory(prefix='a2av-capacity-replay-') as temp:
        binary=Path(temp)/'capacity.so'
        subprocess.run(['c++','-std=c++17','-O2','-ffp-contract=off','-fPIC','-shared',
                        str(source),'-o',str(binary)],check=True,capture_output=True)
        replay=CapacityReplay(base['cover'],ctypes.CDLL(str(binary)))
        def step(cover,record):
            i=len(checks)
            # JSON normalization only changes tuple/list containers, not scores.
            normalized=json.loads(json.dumps(record))
            if i>=len(expected['history']) or normalized!=expected['history'][i]:
                raise AssertionError('trajectory diverged at iteration '+str(i))
            checks.append(i);replay.advance(cover,record)
            if i%20==0:print(json.dumps(dict(verified_steps=len(checks),elapsed_s=time.perf_counter()-start)),flush=True)
        began=time.perf_counter()
        try:
            with patch.object(refinement,'proxy_from_work',replay):
                final,history=refinement.minimize_leximax(flows,tuple(tuple(r) for r in base['cover']),network,
                    native_bound=Path('build/dependency_prefix.so').resolve(),on_step=step)
        finally:replay.close()
        elapsed=time.perf_counter()-began
        if json.loads(json.dumps(final))!=expected['cover'] or len(history)!=len(expected['history']):
            raise AssertionError('final cover or history length differs')
        result=dict(status='verified',study=str(args.study),checked_steps=len(checks),
            capacity_calls=replay.calls,complete_history_equal=True,final_cover_equal=True,
            accelerated_s=elapsed,reference_s=expected['planning_s'],
            expected_sha256=hashlib.sha256(expected_raw).hexdigest(),
            base_sha256=hashlib.sha256(base_raw).hexdigest(),input_sha256=hashlib.sha256(input_raw).hexdigest(),
            cpp_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            optimizer_sha256=hashlib.sha256(Path(refinement.__file__).read_bytes()).hexdigest(),
            scope='Test instrumentation only. Shared host elapsed time; no new ns-3 result or frozen-study replacement.')
    signal.alarm(0)
    (args.output/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
