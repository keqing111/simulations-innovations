import subprocess
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'.tools/backend-source-rebuild-02/source'


def test_production_patch_keeps_original_type_and_source_untouched(tmp_path):
    from revision_20261124.queue_fix import prepared_source,SOURCE
    before=SOURCE.read_bytes()
    path=prepared_source(tmp_path,rename_for_test=False)
    text=path.read_text()
    assert 'IsolatedBEgressQueue' not in text
    assert 'BEgressQueue::BEgressQueue()' in text
    assert 'm_nBytes = m_nPackets = 0;' in text
    assert SOURCE.read_bytes()==before


def test_library_link_replaces_only_queue_object_and_output():
    from revision_20261124.build_queue_library import link_command
    original=': && /usr/bin/c++ -shared -o /old/lib.so a.o src/network/CMakeFiles/libnetwork-obj.dir/utils/broadcom-egress-queue.cc.o b.o && :'
    assert link_command(original,Path('/new/q.o'),Path('/new/lib.so'))==[
        '/usr/bin/c++','-shared','-o','/new/lib.so','a.o','/new/q.o','b.o']


def test_link_input_hashes_ignore_soname_and_output(tmp_path):
    from revision_20261124.build_queue_library import link_inputs,digest
    obj=tmp_path/'original.o';obj.write_bytes(b'object')
    assert link_inputs(['-Wl,-soname,lib.so','original.o','result.so'],
                       tmp_path,('result.so',))=={str(obj):digest(obj)}


def test_missing_objects_are_restored_outside_original_build(tmp_path):
    from revision_20261124.build_queue_library import restore_objects,digest
    old=tmp_path/'old';old.mkdir();new=tmp_path/'new';new.mkdir()
    source=old/'source.cc';source.write_text('int value;')
    entry=dict(file=str(source),directory=str(old),
               command=f'/usr/bin/c++ -c {source} -o deleted.o')
    args,commands,sources=restore_objects(['deleted.o'],old,[entry],new,())
    assert args==[str(new/'restored-0.o')]
    assert commands[0][0][-1]==args[0]
    assert sources=={str(source):digest(source)}
    assert not (old/'deleted.o').exists()


def test_actual_ns3_queue_initializes_shadowed_counters(tmp_path):
    from revision_20261124.queue_fix import prepared_source
    source=prepared_source(tmp_path)
    binary=tmp_path/'queue-test'
    lib=BASE/'build/lib'
    subprocess.run(['g++','-std=c++17','-DNS3_ASSERT_ENABLE','-DNS3_LOG_ENABLE','-DNS3_MTP',
        '-DBEgressQueue=IsolatedBEgressQueue',
        '-I'+str(BASE/'build/include'),'-I'+str(BASE/'src/network/utils'),
        str(ROOT/'revision_20261124/queue_initialization_test.cc'),str(source),
        '-L'+str(lib),'-Wl,-rpath,'+str(lib),'-lns3.36.1-network-debug',
        '-lns3.36.1-core-debug','-o',str(binary)],check=True,capture_output=True,text=True,timeout=60)
    result=subprocess.run([str(binary)],capture_output=True,text=True,timeout=5)
    assert result.returncode==0,result.stderr
    assert 'round trips passed' in result.stdout
