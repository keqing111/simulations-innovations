"""Read-only kernel diagnostic on a saved cover, never an experiment restart."""
import argparse
import ctypes
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time

from resource_order.benchmark import network_for
from resource_order.capacity_bound import capacity_evaluator
from resource_order.cover import exchange,proposals
from resource_order.model import Message
from resource_order.refinement import proxy_from_work,QUANTUM_US


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--checkpoint',type=Path,required=True)
    p.add_argument('--input',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.output.exists():p.error('choose a fresh output directory')
    raw=args.checkpoint.read_bytes();state=json.loads(raw);last=state['history'][-1]
    cover=tuple(tuple(row) for row in state['cover']);move=last['move']
    if move:cover=exchange(cover,move['a'],move['b'],move['cycle'])
    flows=tuple(Message(**f) for f in json.loads(args.input.read_text())['messages'])
    net=network_for('tree','128','heterogeneous')
    if len(cover[0])!=128:p.error('this diagnostic is explicitly bound to the 128GPU tree')
    work={(f.src,f.dst):tuple((e,f.bytes*.008/net.links[e].gbps)
           for e in net.path(f.src,f.dst)) for f in flows}
    moves,_=proposals(flows,cover,net,positive_only=False)
    # Deterministic evenly spaced indices, chosen without kernel timing or scores.
    count=min(96,len(moves));indices=sorted({i*(len(moves)-1)//max(1,count-1) for i in range(count)})
    sample=[moves[i] for i in indices];phi=proxy_from_work(cover,work)
    near=0
    for m in moves:
        value=(phi-m['proxy_gain_us'])/QUANTUM_US
        fraction=value-round(value)
        near+=min(abs(fraction-.5),abs(fraction+.5))<=1e-4
    source=Path('resource_order/capacity_native.cpp')
    with tempfile.TemporaryDirectory(prefix='a2av-capacity-benchmark-') as temp:
        binary=Path(temp)/'capacity.so'
        command=['c++','-std=c++17','-O2','-ffp-contract=off','-fPIC','-shared',str(source),'-o',str(binary)]
        subprocess.run(command,check=True,capture_output=True)
        library=ctypes.CDLL(str(binary));start=time.perf_counter()
        native=capacity_evaluator(cover,work,library);prepare=time.perf_counter()-start
        try:
            start=time.perf_counter()
            actual=[native(m['a'],m['b'],m['cycle']) for m in sample]
            native_time=time.perf_counter()-start
        finally:native.close()
        start=time.perf_counter()
        expected=[proxy_from_work(exchange(cover,m['a'],m['b'],m['cycle']),work) for m in sample]
        python_time=time.perf_counter()-start
        if [x.hex() for x in expected]!=[x.hex() for x in actual]:
            raise ArithmeticError('native and Python capacity evaluations differ')
        result=dict(checkpoint=str(args.checkpoint),checkpoint_sha256=hashlib.sha256(raw).hexdigest(),
            checkpoint_iteration=last['iteration'],post_exchange=bool(move),
            input_sha256=hashlib.sha256(args.input.read_bytes()).hexdigest(),
            source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),compile_command=command,
            all_candidates=len(moves),near_half_grid=near,sampled_indices=indices,
            bitwise_equal=True,python_with_materialization_s=python_time,
            native_prepare_s=prepare,native_evaluation_s=native_time,
            sample_speedup=python_time/native_time,
            scope='Kernel sample only, concurrent study jobs. No full optimizer trajectory or network speedup claim. Frozen experiments remain unchanged.')
    args.output.mkdir(parents=True)
    (args.output/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
