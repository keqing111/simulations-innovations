"""Compile an isolated runtime against the previously audited local ns-3 build.

Only the scratch translation unit is rebuilt. No frozen source, executable or
library is modified. The exact compile/link commands and library hashes are saved.
"""
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[1]
HERE=Path(__file__).resolve().parent
BUILD=ROOT/'.tools/concurrency-backend-20261122'
OLD=ROOT/'.tools/backend-source-rebuild-02'

def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def main():
    BUILD.mkdir(exist_ok=False)
    source=OLD/'source/scratch'
    scratch=BUILD/'scratch'
    shutil.copytree(source,scratch)
    original=scratch/'NativeFastRuntime.h'
    shutil.copy2(original,scratch/'HistoricalNativeFastRuntime.h')
    shutil.copy2(HERE/'NativeFastRuntime.h',original)
    entries=json.loads((OLD/'cmake-cache/compile_commands.json').read_text())
    entry=next(e for e in entries if e['file']==str(source/'AstraSimNetwork.cc'))
    compile_cmd=shlex.split(entry['command'])
    obj=BUILD/'AstraSimNetwork.o';binary=BUILD/'SimAI_concurrent'
    compile_cmd[compile_cmd.index('-o')+1]=str(obj)
    compile_cmd[compile_cmd.index(entry['file'])]=str(scratch/'AstraSimNetwork.cc')
    lines=subprocess.check_output(['ninja','-C',str(OLD/'cmake-cache'),'-t','commands',
                                   'scratch_AstraSimNetwork'],text=True).splitlines()
    link_cmd=shlex.split(lines[-1])[2:-2]  # remove ': &&' and '&& :', no shell.
    assert link_cmd[0]=='/usr/bin/c++' and '-o' in link_cmd
    old_obj='scratch/CMakeFiles/scratch_AstraSimNetwork.dir/AstraSimNetwork.cc.o'
    link_cmd[link_cmd.index(old_obj)]=str(obj)
    link_cmd[link_cmd.index('-o')+1]=str(binary)
    libs=sorted((OLD/'source/build/lib').glob('libns3.*.so'))
    manifest=dict(status='building',binary=str(binary),compile=compile_cmd,link=link_cmd,
                  cwd=entry['directory'],legacy_runtime_sha256=digest(scratch/'HistoricalNativeFastRuntime.h'),
                  runtime_sha256=digest(original),libraries={str(p):digest(p) for p in libs})
    def save():(BUILD/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    save()
    try:
        for phase,cmd in [('compile',compile_cmd),('link',link_cmd)]:
            with (BUILD/(phase+'.log')).open('x') as stream:
                subprocess.run(cmd,cwd=entry['directory'],stdout=stream,stderr=subprocess.STDOUT,
                               check=True,timeout=600)
        manifest.update(status='built',binary_sha256=digest(binary))
    except BaseException as exc:
        manifest.update(status='failed',error=repr(exc));raise
    finally:save()
    print(binary,flush=True)

if __name__=='__main__':main()
