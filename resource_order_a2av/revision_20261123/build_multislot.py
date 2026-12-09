"""Content-addressed build; never overwrite a library used by a live worker."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
FLAGS = ['-std=c++17', '-O3', '-ffp-contract=off', '-fPIC', '-shared']


def build():
    source = Path(__file__).with_name('multislot_prefix.cpp')
    compiler = subprocess.check_output(['g++', '--version'], text=True).splitlines()[0]
    digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    identity = hashlib.sha256((digest(source) + compiler + str(FLAGS)).encode()).hexdigest()[:16]
    folder = ROOT / '.tools' / ('multislot-prefix-' + identity)
    library, manifest = folder / 'prefix.so', folder / 'manifest.json'
    if folder.exists():
        saved = json.loads(manifest.read_text())
        if saved['binary_sha256'] != digest(library):
            raise ValueError('cached multi-slot library changed')
        return library
    folder.mkdir(parents=True, exist_ok=False)
    command = ['g++', *FLAGS, str(source), '-o', str(library)]
    subprocess.run(command, check=True, capture_output=True, text=True, timeout=60)
    manifest.write_text(json.dumps(dict(source=str(source), source_sha256=digest(source),
        compiler=compiler, command=command, binary=str(library), binary_sha256=digest(library)), indent=2)+'\n')
    return library


if __name__ == '__main__':
    print(build())
