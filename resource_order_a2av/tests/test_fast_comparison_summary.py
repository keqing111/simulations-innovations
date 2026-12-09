import importlib
import pytest


def module():return importlib.import_module('revision_20261124.summarize_fast_comparison')


def row(seed,method,time,status='success',backend='a'):
    return dict(seed=seed,slots=4,method=method,status=status,delivery_ns=time,
                backend_sha256=backend,pool_mode='split',local_slots=2)


def test_pairing_excludes_failures_and_reports_per_input_geometric_speedup():
    pairs,summary=module().summarize([
        row(83,'fast',100),row(83,'leximax',50),row(97,'fast',200),row(97,'leximax',200),
        row(109,'fast',999,'failed'),row(109,'leximax',1)])
    assert len(pairs)==2
    stat=summary[0]
    assert stat['method']=='leximax' and stat['slots']==4
    assert stat['pairs']==2 and (stat['wins'],stat['ties'],stat['losses'])==(1,1,0)
    assert stat['geomean_speedup']==pytest.approx(2**.5)
    assert stat['time_reduction_percent']==pytest.approx(100*(1-1/2**.5))


def test_pairing_rejects_duplicates_and_changed_executor():
    m=module()
    with pytest.raises(ValueError):m.summarize([row(83,'fast',100)]*2)
    with pytest.raises(ValueError):m.summarize([row(83,'fast',100),row(83,'leximax',50,backend='b')])


def test_no_successful_pairs_is_not_zero_speedup():
    assert module().summarize([row(83,'fast',100,'failed'),row(83,'leximax',50)])==([],[])


@pytest.mark.parametrize('field',['libraries','simulation_config_sha256','topology_sha256','routes_sha256'])
def test_pairing_rejects_backend_dependencies_or_configuration_change(field):
    a=row(83,'fast',100);b=row(83,'leximax',50)
    a[field]='original';b[field]='corrected'
    with pytest.raises(ValueError,match=field):module().summarize([a,b])


def test_different_executor_versions_cannot_be_pooled_across_inputs():
    rows=[row(83,'fast',100),row(83,'leximax',50),
          row(97,'fast',200,backend='b'),row(97,'leximax',100,backend='b')]
    with pytest.raises(ValueError,match='pool'):module().summarize(rows)


def test_preparation_failure_without_transport_file_remains_a_failure(tmp_path):
    source=dict(path=str(tmp_path/'missing'),status='failed',error='export failed',delivery_ns=1)
    checked=module().checked_row(source)
    assert checked['status']=='failed' and 'delivery_ns' not in checked
    assert checked['record_origin']=='controller-only-failure'
    with pytest.raises(ValueError,match='missing raw'):
        module().checked_row(dict(source,status='success'))


def test_raw_library_receipt_must_match_controller(tmp_path):
    import json
    raw=dict(status='success',delivery_ns=100,libraries={'lib':'original'})
    (tmp_path/'result.json').write_text(json.dumps(raw))
    with pytest.raises(ValueError,match='libraries'):
        module().checked_row(dict(raw,path=str(tmp_path),libraries={'lib':'different'}))


def test_failed_transport_partial_measurements_are_not_valid_results(tmp_path):
    import json
    (tmp_path/'result.json').write_text(json.dumps(dict(status='failed',delivery_ns=100)))
    checked=module().checked_row(dict(status='failed',path=str(tmp_path)))
    assert 'delivery_ns' not in checked
