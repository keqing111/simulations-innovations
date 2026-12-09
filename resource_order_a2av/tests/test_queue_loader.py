import json
from unittest.mock import patch
import pytest

from revision_20261124.queue_loader import configure,digest


def fixture(tmp_path):
    old=tmp_path/'old';old.mkdir();new=tmp_path/'new';new.mkdir()
    original=old/'libnetwork.so';original.write_bytes(b'old')
    library=new/'libnetwork.so';library.write_bytes(b'new')
    state=dict(status='verified',library=str(library),library_sha256=digest(library),
               original=str(original),original_sha256=digest(original))
    (new/'manifest.json').write_text(json.dumps(state))
    return library,dict(libraries={str(original):digest(original)})


def test_queue_library_override_is_explicit_and_recorded(tmp_path):
    library,build=fixture(tmp_path)
    env={'LD_PRELOAD':'unwanted','LD_LIBRARY_PATH':'elsewhere','OTHER':'unchanged'}
    with patch('revision_20261124.queue_loader.subprocess.check_output',
               return_value=f'libnetwork.so => {library} (0x123)\n'):
        child,libraries,receipt=configure('/backend',build,library,env)
    assert 'LD_PRELOAD' not in child and env['LD_PRELOAD']=='unwanted'
    assert child['OTHER']=='unchanged'
    assert libraries=={str(library):digest(library)}
    assert receipt['manifest_sha256']==digest(library.parent/'manifest.json')


def test_wrong_loader_resolution_is_rejected(tmp_path):
    library,build=fixture(tmp_path)
    with patch('revision_20261124.queue_loader.subprocess.check_output',
               return_value='libnetwork.so => /wrong/libnetwork.so (0x123)\n'):
        with pytest.raises(ValueError,match='unexpected library'):
            configure('/backend',build,library,{})


def test_modified_library_is_rejected_before_loading(tmp_path):
    library,build=fixture(tmp_path);library.write_bytes(b'changed')
    with patch('revision_20261124.queue_loader.subprocess.check_output') as loader:
        with pytest.raises(ValueError,match='library changed'):
            configure('/backend',build,library,{})
    loader.assert_not_called()


def test_unused_build_libraries_are_not_reported_as_loaded(tmp_path):
    library,build=fixture(tmp_path)
    unused=tmp_path/'libunused.so';unused.write_bytes(b'not linked')
    build['libraries'][str(unused)]=digest(unused)
    with patch('revision_20261124.queue_loader.subprocess.check_output',
               return_value=f'libnetwork.so => {library} (0x123)\n'):
        _,loaded,_=configure('/backend',build,library,{})
    assert str(unused) not in loaded
