"""Build an isolated graph-event backend; never edit frozen source or binaries."""
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OLD = ROOT/'.tools/backend-source-rebuild-02'


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def build():
    source = OLD/'source/scratch'
    inputs = {str(p): digest(p) for p in (HERE/'GraphRuntimeAdapter.h', HERE/'PacketDagRuntime.h',
                                         source/'NativeFastRuntime.h', source/'NativeFastTransport.h',
                                         source/'AstraSimNetwork.cc', source/'entry.h')}
    identity = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:16]
    folder = ROOT/'.tools'/('packet-dag-backend-'+identity)
    manifest_path = folder/'manifest.json'
    if folder.exists():
        state = json.loads(manifest_path.read_text())
        if state['status'] != 'built' or digest(state['binary']) != state['binary_sha256']:
            raise ValueError('existing graph backend incomplete or changed; no automatic retry')
        return Path(state['binary'])
    folder.mkdir(parents=True, exist_ok=False)
    scratch = folder/'scratch';shutil.copytree(source, scratch)
    shutil.copy2(source/'NativeFastRuntime.h', scratch/'HistoricalNativeFastRuntime.h')
    shutil.copy2(HERE/'GraphRuntimeAdapter.h', scratch/'NativeFastRuntime.h')
    shutil.copy2(HERE/'PacketDagRuntime.h', scratch/'PacketDagRuntime.h')
    entries = json.loads((OLD/'cmake-cache/compile_commands.json').read_text())
    entry = next(e for e in entries if e['file'] == str(source/'AstraSimNetwork.cc'))
    compile_command = shlex.split(entry['command'])
    obj, binary = folder/'AstraSimNetwork.o', folder/'SimAI_packet_dag'
    compile_command[compile_command.index('-o')+1] = str(obj)
    compile_command[compile_command.index(entry['file'])] = str(scratch/'AstraSimNetwork.cc')
    lines = subprocess.check_output(['ninja', '-C', str(OLD/'cmake-cache'), '-t', 'commands',
                                     'scratch_AstraSimNetwork'], text=True).splitlines()
    link_command = shlex.split(lines[-1])[2:-2]
    if link_command[0] != '/usr/bin/c++':
        raise ValueError('unexpected linker command')
    link_command[link_command.index('scratch/CMakeFiles/scratch_AstraSimNetwork.dir/AstraSimNetwork.cc.o')] = str(obj)
    link_command[link_command.index('-o')+1] = str(binary)
    libraries = {str(p):digest(p) for p in sorted((OLD/'source/build/lib').glob('libns3.*.so'))}
    state = dict(status='building', binary=str(binary), source_sha256=inputs, libraries=libraries,
                 compile=compile_command, link=link_command, cwd=entry['directory'])

    def save():
        manifest_path.write_text(json.dumps(state, indent=2)+'\n')

    save()
    try:
        for phase, command in [('compile', compile_command), ('link', link_command)]:
            with (folder/(phase+'.log')).open('x') as log:
                subprocess.run(command, cwd=entry['directory'], check=True, timeout=600,
                               stdout=log, stderr=subprocess.STDOUT)
        state.update(status='built', binary_sha256=digest(binary))
    except BaseException as exc:
        state.update(status='failed', error=repr(exc));raise
    finally:
        save()
    return binary


if __name__ == '__main__':
    print(build(), flush=True)
