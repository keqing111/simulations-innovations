"""Package only the verified source files of a completed local backend build."""
import argparse
import hashlib
import io
import json
from pathlib import Path,PurePosixPath
import tarfile


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--build-manifest',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args()
    if args.output.exists():p.error('fresh output directory required')
    manifest_bytes=args.build_manifest.read_bytes();manifest=json.loads(manifest_bytes)
    if manifest['status']!='built':raise ValueError('requires completed source build')
    source=Path(manifest['copy']);expected=manifest['source_sha256']
    for name,digest in expected.items():
        path=PurePosixPath(name)
        if path.is_absolute() or '..' in path.parts:raise ValueError('unsafe source path')
        actual=source/name
        if actual.is_symlink() or hashlib.sha256(actual.read_bytes()).hexdigest()!=digest:
            raise ValueError('built source changed: '+name)
    args.output.mkdir(parents=True)
    archive=args.output/'backend-sources.tar.gz'
    with tarfile.open(archive,'x:gz') as tar:
        for name,digest in sorted(expected.items()):
            path=source/name;data=path.read_bytes()
            if hashlib.sha256(data).hexdigest()!=digest:raise ValueError('source changed while packaging')
            info=tarfile.TarInfo('source/'+name)
            info.size=len(data);info.mode=path.stat().st_mode&0o777
            tar.addfile(info,io.BytesIO(data))
    checked={}
    with tarfile.open(archive,'r:gz') as tar:
        for member in tar:
            if not member.isfile():raise ValueError('archive contains non-file')
            name=str(PurePosixPath(member.name).relative_to('source'))
            if name in checked:raise ValueError('duplicate archive member')
            checked[name]=hashlib.sha256(tar.extractfile(member).read()).hexdigest()
    if checked!=expected:raise ValueError('archive content does not match source manifest')
    (args.output/'build-manifest.json').write_bytes(manifest_bytes)
    report=dict(status='source_archive_verified',archive=str(archive.resolve()),
        archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
        archive_bytes=archive.stat().st_size,source_files=len(checked),
        build_manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        excludes='Old build objects, executables, shared libraries, caches, experiment outputs, manuscripts and repository metadata; only manifest-listed source files included.',
        scope='Exact sources of the successful local build. System compiler/libraries still required; not a container or clean-machine certificate.')
    (args.output/'archive-check.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
