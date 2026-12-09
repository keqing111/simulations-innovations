"""Build the exact optional isolated-profile accelerator, content addressed."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
FLAGS = ['-std=c++17', '-O3', '-ffp-contract=off', '-fPIC', '-shared']


def build():
    source = ROOT / 'resource_order/concurrent_profile.cpp'
    compiler = subprocess.check_output(['g++', '--version'], text=True).splitlines()[0]
    source_sha = hashlib.sha256(source.read_bytes()).hexdigest()
    identity = hashlib.sha256((source_sha + compiler + str(FLAGS)).encode()).hexdigest()[:16]
    folder = ROOT / '.tools' / ('concurrent-profile-' + identity)
    library = folder / 'profile.so'
    manifest = folder / 'manifest.json'
    if folder.exists():
        saved = json.loads(manifest.read_text())
        if saved['binary_sha256'] != hashlib.sha256(library.read_bytes()).hexdigest():
            raise ValueError('cached accelerator changed')
        return library
    folder.mkdir(parents=True, exist_ok=False)
    command = ['g++', *FLAGS, str(source), '-o', str(library)]
    subprocess.run(command, check=True, capture_output=True, text=True, timeout=60)
    manifest.write_text(json.dumps(dict(source=str(source), source_sha256=source_sha,
        compiler=compiler, command=command, binary=str(library),
        binary_sha256=hashlib.sha256(library.read_bytes()).hexdigest()), indent=2) + '\n')
    return library


if __name__ == '__main__':
    print(build())
