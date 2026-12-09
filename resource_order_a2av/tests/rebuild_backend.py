"""Build the actual backend sources in a fresh directory, never in-place.

This checks local source-only rebuildability, not clean-machine portability.
No studies are rerun and the frozen backend executable is never replaced.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();source=args.source.resolve();output=args.output.resolve()
    if output.exists():p.error('fresh output directory required')
    if source in output.parents:p.error('output must be outside original backend source')
    output.mkdir(parents=True);copy=output/'source';copy.mkdir()
    records={}
    # Copy no old build cache, object, binary, profile, or repository metadata.
    directories=('src','scratch','build-support','bindings','contrib','examples','doc')
    files=('CMakeLists.txt','VERSION','LICENSE','ns3','test.py','utils.py')
    selected=[]
    for name in directories:selected.extend(p for p in (source/name).rglob('*') if p.is_file())
    selected.extend(source/name for name in files)
    for path in sorted(selected):
        if path.is_symlink():raise ValueError('source symlink requires explicit review: '+str(path))
        relative=path.relative_to(source)
        if '__pycache__' in relative.parts or path.suffix in ('.pyc','.o','.so','.a'):continue
        destination=copy/relative;destination.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(path,destination)
        value=digest(path)
        if digest(destination)!=value:raise ValueError('source copy changed')
        records[str(relative)]=value
    manifest=dict(status='prepared',source=str(source),copy=str(copy),source_sha256=records,
        pid=os.getpid(),started_unix=time.time(),commands=[],
        scope='Fresh local build from actual assembled sources; no frozen binary replacement, no new network result, not a clean-machine certificate.')
    def save():
        (output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    save()
    commands=[['cmake','-S',str(copy),'-B',str(output/'cmake-cache'),'-G','Ninja',
        '-DCMAKE_BUILD_TYPE=debug','-DNS3_MTP=ON','-DNS3_ASSERT=ON','-DNS3_LOG=ON',
        '-DNS3_EXAMPLES=OFF','-DNS3_TESTS=OFF','-DNS3_WARNINGS_AS_ERRORS=OFF'],
        ['cmake','--build',str(output/'cmake-cache'),'--target','scratch_AstraSimNetwork','-j','2']]
    try:
        for index,command in enumerate(commands):
            log=output/f'step-{index}.log';began=time.monotonic()
            entry=dict(command=command,log=str(log),status='running');manifest['commands'].append(entry)
            manifest['status']='building';save()
            with log.open('w') as stream:
                process=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
                try:code=process.wait(timeout=3600)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid,signal.SIGTERM);process.wait(timeout=30)
                    entry['status']='timeout';raise
            entry.update(exit_code=code,elapsed_s=time.monotonic()-began,status='completed' if code==0 else 'failed');save()
            if code:raise RuntimeError('build step failed; inspect '+str(log))
        binary=copy/'build/scratch/ns3.36.1-AstraSimNetwork-debug'
        if not binary.is_file():raise RuntimeError('expected binary missing')
        manifest.update(status='built',binary=str(binary),binary_sha256=digest(binary),finished_unix=time.time())
        save();print(json.dumps({k:v for k,v in manifest.items() if k!='source_sha256'},indent=2))
    except BaseException as exc:
        manifest.update(status='failed',error=repr(exc),finished_unix=time.time());save();raise


if __name__=='__main__':main()
