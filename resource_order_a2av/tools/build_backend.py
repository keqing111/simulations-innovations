"""Build the bundled source backend at the current checkout path (no old workspace).

The original backend and queue-corrected graph backend remain separate.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--jobs',type=int,default=2)
    ap.add_argument('--graph',action='store_true')
    args=ap.parse_args()
    if args.jobs<1:ap.error('positive jobs required')
    archive=ROOT.parent/'backend/backend-sources.tar.gz'
    receipt=json.loads((archive.parent/'archive-check.json').read_text())
    assert hashlib.sha256(archive.read_bytes()).hexdigest()==receipt['archive_sha256']
    target=ROOT/'.tools/backend-source-rebuild-02'
    source=target/'source';cache=target/'cmake-cache'
    if not source.exists():
        target.mkdir(parents=True,exist_ok=True)
        with tarfile.open(archive,'r:gz') as tar:
            for m in tar.getmembers():
                p=Path(m.name)
                if p.is_absolute() or '..' in p.parts or p.parts[0]!='source' or not (m.isfile() or m.isdir()):
                    raise ValueError('unexpected source archive member')
            tar.extractall(target)
    configure=['cmake','-S',str(source),'-B',str(cache),'-G','Ninja',
        '-DCMAKE_BUILD_TYPE=debug','-DCMAKE_EXPORT_COMPILE_COMMANDS=ON','-DNS3_MTP=ON',
        '-DNS3_ASSERT=ON','-DNS3_LOG=ON','-DNS3_EXAMPLES=OFF','-DNS3_TESTS=OFF',
        '-DNS3_WARNINGS_AS_ERRORS=OFF']
    subprocess.run(configure,check=True)
    subprocess.run(['cmake','--build',str(cache),'--target','scratch_AstraSimNetwork','-j',str(args.jobs)],check=True)
    binary=source/'build/scratch/ns3.36.1-AstraSimNetwork-debug'
    state=dict(legacy_binary=str(binary),source_archive_sha256=receipt['archive_sha256'])
    if args.graph:
        from revision_20261123.fast_reference.build_backend import build
        from revision_20261124.build_queue_library import build as queue_build
        state.update(graph_binary=str(build()),queue_library=str(queue_build()))
    runtime=ROOT/'.tools/runtime.json'
    runtime.write_text(json.dumps(state,indent=2)+'\n')
    print('BACKEND_READY',str(runtime),flush=True)

if __name__=='__main__':main()
