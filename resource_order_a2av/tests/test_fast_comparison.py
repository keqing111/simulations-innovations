import importlib
import json
from pathlib import Path
import pytest
from resource_order.model import Message, Plan


def module():
    return importlib.import_module('revision_20261124.run_fast_comparison')


def test_grid_has_40_unique_conditions_and_acceptance_pair_first():
    cells = module().cells()
    assert len(cells) == len(set(cells)) == 40
    assert cells[:2] == [(83, 1, 'spreadout'), (83, 1, 'fast')]
    assert {c[0] for c in cells} == {83, 97, 109, 131, 149}
    assert {c[1] for c in cells} == {1, 4}


def test_matrix_comparison_ignores_order_but_rejects_changed_bytes():
    m = module()
    a = Plan.from_order((Message(0,0,1,12), Message(1,1,0,10)), [0,1])
    b = Plan.from_order(a.messages, [1,0])
    assert m.common_matrix([a,b], 2) == [[0,12],[10,0]]
    c = Plan.from_order((Message(0,0,1,13), Message(1,1,0,10)), [0,1])
    with pytest.raises(ValueError, match='demand'):
        m.common_matrix([a,c], 2)


def test_failed_acceptance_is_recorded_once_and_stops_matrix(tmp_path):
    m = module()
    def invoke(seed, slots, method, folder):
        return {'status':'failed', 'error':'test external transport failure', 'delivery_ns':123,
                'ack_drain_ns':130}
    out = tmp_path/'fresh'
    m.execute(out, {}, invoke)
    state = json.loads((out/'manifest.json').read_text())
    assert state['status'] == 'acceptance-failed'
    assert len(state['rows']) == 1
    assert 'delivery_ns' not in state['rows'][0]
    assert state['rows'][0]['invalid_measurements']['delivery_ns'] == 123
    before = (out/'manifest.json').read_bytes()
    with pytest.raises(FileExistsError):
        m.execute(out, {}, invoke)
    assert (out/'manifest.json').read_bytes() == before


def test_later_failure_kept_without_retry_and_all_other_cells_run(tmp_path):
    m = module()
    count = 0
    def invoke(seed, slots, method, folder):
        nonlocal count
        count += 1
        return {'status':'failed','error':'timeout'} if count == 3 else {'status':'success','delivery_ns':100}
    m.execute(tmp_path/'fresh', {}, invoke)
    state = json.loads((tmp_path/'fresh/manifest.json').read_text())
    assert state['status'] == 'completed-with-failures'
    assert len(state['rows']) == count == 40
    assert state['rows'][2]['status'] == 'failed'


def test_failed_preparation_is_never_repeated():
    m=module();cache={};failures={};calls=[]
    def factory(seed):
        calls.append(seed)
        raise ValueError('invalid native export')
    for _ in range(3):
        with pytest.raises(ValueError):m.prepare_once(97,cache,failures,factory)
    assert calls==[97]
    assert failures[97]=='ValueError(\'invalid native export\')'


def test_remaining_cells_skip_success_and_failure_and_gate_on_new_pair():
    m=module()
    report=dict(status='acceptance-failed',planned_cells=m.cells(),rows=[
        dict(seed=83,slots=1,method='spreadout',status='success'),
        dict(seed=83,slots=1,method='fast',status='failed')])
    pending=m.remaining_cells(report)
    assert len(pending)==len(set(pending))==38
    assert pending[:2]==[(83,4,'spreadout'),(83,4,'fast')]
    assert (83,1,'fast') not in pending
    assert (83,1,'spreadout') not in pending
    with pytest.raises(ValueError):m.remaining_cells(dict(report,status='running'))
    with pytest.raises(ValueError):m.remaining_cells(dict(report,rows=report['rows']*2))


def test_continuation_executes_only_explicit_pending_cells(tmp_path):
    m=module();jobs=[(83,4,'spreadout'),(83,4,'fast'),(97,1,'large-first')]
    def invoke(seed,slots,method,folder):
        return dict(status='success',delivery_ns=1)
    m.execute(tmp_path/'fresh',{},invoke,scheduled_cells=jobs)
    report=json.loads((tmp_path/'fresh/manifest.json').read_text())
    assert [(r['seed'],r['slots'],r['method']) for r in report['rows']]==jobs


def test_fixed_library_cannot_be_used_to_continue_legacy_batch(tmp_path):
    m=module()
    with pytest.raises(ValueError,match='fresh complete'):
        m.main(['--output',str(tmp_path/'new'),'--remaining-from',str(tmp_path/'old.json'),
                '--network-library',str(tmp_path/'lib.so')])
    assert not (tmp_path/'new').exists()


def test_cli_pins_same_library_for_all_four_methods_and_40_cells(tmp_path,monkeypatch):
    m=module()
    import revision_20261124.queue_loader as loader
    binary=tmp_path/'binary';binary.write_bytes(b'unit fixture')
    (tmp_path/'manifest.json').write_text('{}')
    library=tmp_path/'lib.so';library.write_bytes(b'unit library')
    receipt=tmp_path/'library-manifest.json';receipt.write_text('{}')
    (tmp_path/'plan.json').write_text('{}')
    monkeypatch.setattr(m,'build',lambda:binary)
    monkeypatch.setattr(m,'old_run',lambda *args:tmp_path)
    monkeypatch.setattr(loader,'configure',lambda *args:({},
        {str(library):m.digest(library)},dict(manifest=str(receipt),manifest_sha256=m.digest(receipt))))
    methods=('spreadout','fast','leximax','large-first')
    monkeypatch.setattr(m,'prepare_once',lambda *args:{key:key for key in methods})
    calls=[]
    def transport(graph,network,folder,binary,**kwargs):
        calls.append((graph,kwargs))
        return dict(status='success',delivery_ns=100)
    monkeypatch.setattr(m,'run',transport)
    m.main(['--output',str(tmp_path/'fresh'),'--network-library',str(library)])
    assert len(calls)==40 and {graph for graph,_ in calls}==set(methods)
    assert all(args['network_library']==library and args['local_slots']==2 for _,args in calls)
    state=json.loads((tmp_path/'fresh/manifest.json').read_text())
    assert state['effective_libraries']=={str(library):m.digest(library)}
    assert state['status']=='completed'
