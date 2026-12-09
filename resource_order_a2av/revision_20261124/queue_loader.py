"""Explicit, receipt-checked loading of the isolated queue-initialized library."""
import json
from pathlib import Path
import subprocess

from revision_20261123.fast_reference.build_backend import digest


def configure(binary, build, library, env):
    library=Path(library).resolve()
    receipt=library.parent/'manifest.json'
    state=json.loads(receipt.read_text())
    if state.get('status')!='verified' or Path(state['library'])!=library:
        raise ValueError('queue library not verified')
    if digest(library)!=state['library_sha256']:
        raise ValueError('queue library changed')
    original=state['original']
    if build['libraries'].get(original)!=state['original_sha256']:
        raise ValueError('queue library baseline differs from backend')
    if digest(original)!=state['original_sha256']:
        raise ValueError('original queue library changed')
    # Apply only to this child. Never inherit arbitrary loader overrides.
    child=dict(env)
    child.pop('LD_PRELOAD',None)
    child['LD_LIBRARY_PATH']=str(library.parent)+':'+str(Path(original).parent)
    resolved=subprocess.check_output(['ldd',str(binary)],env=child,text=True,timeout=10)
    libraries=dict(build['libraries']);libraries.pop(original)
    libraries[str(library)]=state['library_sha256']
    actual={line.split()[0]:line.split()[2] for line in resolved.splitlines()
            if len(line.split())>=3 and line.split()[1]=='=>'}
    expected_names={Path(path).name:path for path in libraries}
    if actual.get(library.name)!=str(library):
        raise ValueError('loader resolved unexpected library: '+str(library))
    for name,path in actual.items():
        if name.startswith('libns3.') and expected_names.get(name)!=path:
            raise ValueError('loader resolved unexpected ns-3 library: '+path)
    loaded={}
    for path,expected in libraries.items():
        if digest(path)!=expected:raise ValueError('backend dependency changed')
        if Path(path).name not in actual:continue
        if actual[Path(path).name]!=path:
            raise ValueError('loader resolved unexpected library: '+path)
        loaded[path]=expected
    return child,loaded,dict(manifest=str(receipt),manifest_sha256=digest(receipt),loader=resolved)
