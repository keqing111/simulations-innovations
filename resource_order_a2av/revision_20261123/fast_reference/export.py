"""Audited original FAST host plans, including local balancing and dispatch.

This is a plan exporter only; it does NOT claim a validated ns-3 FAST baseline.
Storage capacity alone is extended from 10 to 16 servers in a forced header.
The vendor implementations and old adapter remain untouched.
"""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
VENDOR = ROOT.parent / 'FAST/nvidia/src'
OLD_TOOLS = ROOT.parent / 'SimAI/astra-sim-alibabacloud/experiments/alltoall/tools'
HERE = Path(__file__).resolve().parent


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(*, legacy=False):
    implementations = [VENDOR/'fast_alltoall'/name for name in
                       ('alltoall_matrix.cc', 'alltoall_algorithm.cc', 'alltoall_local_scheduler.cc')]
    compatibility = OLD_TOOLS/'native_host_compat.h' if legacy else HERE/'host_compat.h'
    driver = OLD_TOOLS/'native_host_dump.cc' if legacy else HERE/'audited_export.cc'
    files = sorted(set(implementations + list((VENDOR/'include/fast_alltoall').glob('*.h')) +
                       [compatibility, driver, OLD_TOOLS/'native_host_dump.cc']))
    hashes = {str(p): digest(p) for p in files}
    compiler = subprocess.check_output(['g++', '--version'], text=True).splitlines()[0]
    flags = ['-std=c++14', '-O2', '-DNOLOG']
    identity = hashlib.sha256(json.dumps([hashes, compiler, flags, legacy], sort_keys=True).encode()).hexdigest()[:16]
    folder = ROOT/'.tools'/('fast-reference-'+identity)
    binary = folder/'export'
    manifest = folder/'manifest.json'
    if folder.exists():
        saved = json.loads(manifest.read_text())
        if saved['binary_sha256'] != digest(binary):
            raise ValueError('cached FAST exporter changed')
        return binary
    folder.mkdir(parents=True, exist_ok=False)
    command = ['g++', *flags, '-I', str(VENDOR/'include'), '-I', str(OLD_TOOLS),
               '-include', str(compatibility), *map(str, implementations), str(driver), '-o', str(binary)]
    subprocess.run(command, check=True, capture_output=True, text=True, timeout=60)
    manifest.write_text(json.dumps(dict(legacy=legacy, source_sha256=hashes, compiler=compiler,
                                        command=command, binary_sha256=digest(binary)), indent=2)+'\n')
    return binary


def export(matrix, *, servers, gpus, legacy=False):
    if type(servers) is not int or type(gpus) is not int or not 1 <= servers <= (10 if legacy else 16) or not 1 <= gpus <= 8:
        raise ValueError('invalid native FAST dimensions')
    n = servers*gpus
    if len(matrix) != n or any(len(row) != n for row in matrix):
        raise ValueError('matrix dimensions differ from hardware')
    if any(type(x) is not int or not 0 <= x <= 2**32-1 for row in matrix for x in row):
        raise ValueError('matrix must use nonnegative uint32-range byte counts')
    if any(matrix[i][i] != 0 for i in range(n)):
        raise ValueError('self copies must be excluded from network demand')
    binary = build(legacy=legacy)
    with tempfile.TemporaryDirectory(prefix='fast-reference-matrix-') as temporary:
        path = Path(temporary)/'matrix.txt'
        path.write_text('\n'.join(' '.join(map(str, row)) for row in matrix)+'\n')
        completed = subprocess.run([str(binary), str(servers), str(gpus), 'native', str(path)],
                                   capture_output=True, text=True, timeout=30)
    if completed.returncode:
        raise ValueError('FAST exporter failed: '+completed.stderr[-2000:])
    flows, stages = [], []
    for line in completed.stdout.splitlines():
        row = line.split()
        if row[0] == 'F':
            flows.append(dict(src=int(row[1]), dst=int(row[2]), bytes=int(row[3]), phase=row[4], stage=int(row[5])))
        elif row[0] == 'P':
            stages.append(dict(stage=int(row[1]), quota=int(row[2]), matching=list(map(int, row[3:]))))
        else:
            raise ValueError('unknown native output')
    expected_remote = sum(matrix[s][d] for s in range(n) for d in range(n) if s//gpus != d//gpus)
    if not legacy and completed.stderr.strip() != f'FAST_PROVENANCE_OK {expected_remote}':
        raise ValueError('missing original GPU-pair provenance audit')
    for p in stages:
        if p['quota'] <= 0 or sorted(p['matching']) != list(range(servers)):
            raise ValueError('invalid native perfect matching')
    # Independently verify remote server-pair conservation and final destination
    # GPU totals using the physical inter/dispatch flow records.
    actual_remote = [[0]*servers for _ in range(servers)]
    delivered = [0]*n
    intrinsic = {}
    phase_bytes = dict(balance=0, intrinsic=0, inter=0, dispatch=0)
    for f in flows:
        s, d, b, phase = f['src'], f['dst'], f['bytes'], f['phase']
        if not 0 <= s < n or not 0 <= d < n or s == d or b <= 0 or phase not in phase_bytes:
            raise ValueError('invalid emitted flow')
        phase_bytes[phase] += b
        if phase == 'inter':
            if s//gpus == d//gpus:
                raise ValueError('nonlocal phase used a local pair')
            actual_remote[s//gpus][d//gpus] += b
            delivered[d] += b
        else:
            if s//gpus != d//gpus:
                raise ValueError('local phase changed source/destination server')
            if phase == 'dispatch':
                delivered[s] -= b; delivered[d] += b
            elif phase == 'intrinsic':
                intrinsic[s,d] = intrinsic.get((s,d), 0)+b
    for s in range(servers):
        for d in range(servers):
            if s != d:
                expected = sum(matrix[a][b] for a in range(s*gpus,(s+1)*gpus) for b in range(d*gpus,(d+1)*gpus))
                if actual_remote[s][d] != expected:
                    raise ValueError('inter-server byte conservation failed')
    for d in range(n):
        if delivered[d] != sum(matrix[s][d] for s in range(n) if s//gpus != d//gpus):
            raise ValueError('dispatch did not reconstruct destination GPU demand')
        for s in range(n):
            if s//gpus == d//gpus and intrinsic.get((s,d),0) != matrix[s][d]:
                raise ValueError('intrinsic flow differs from original demand')
    return dict(flows=flows, stages=stages, phase_bytes=phase_bytes,
                remote_bytes=expected_remote, original_gpu_pair_audit=not legacy,
                compiler_manifest=str(binary.parent/'manifest.json'), raw_output=completed.stdout)
