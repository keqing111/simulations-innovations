import importlib
import pytest
from resource_order.model import Message, Plan


def fixture():
    plan = Plan.from_order((Message(8,0,1,40),), [8])
    rows = [dict(time_ns=t,event=k,flow_id=i) for t,k,i in (
        (10,'begin',-1),(10,'credit_send',0),(30,'credit_arrive',0),
        (50,'data_release',0),(100,'data_ready',0),(180,'ack_done',0),
        (180,'finished',-1))]
    return plan, rows


def test_calibration_preserves_three_measured_durations_not_sender_wait():
    m = importlib.import_module('revision_20261124.trace_calibration')
    plan, rows = fixture()
    costs, meta = m.extract(plan, rows, {0:8})
    assert costs == {(0,1):(.05,.02,0.,.08)}
    assert meta['observed_delivery_us'] == .09


def test_calibration_rejects_missing_duplicate_and_nonmonotone_events():
    m = importlib.import_module('revision_20261124.trace_calibration')
    plan, rows = fixture()
    for bad in (rows[:-2]+rows[-1:], rows+[rows[2]],
                [dict(r,time_ns=20) if r['event']=='ack_done' else r for r in rows]):
        with pytest.raises(ValueError):
            m.extract(plan,bad,{0:8})


def test_reconstruction_handles_send_fifo_and_asymmetric_ack():
    m = importlib.import_module('revision_20261124.trace_calibration')
    events=m.reconstruct(((1,None,None),(2,None,None)),
        {(0,1):(3.,2.,0.,10.),(0,2):(4.,1.,0.,7.)},slots=1)
    assert events == {(0,1):(0.,2.,2.,5.,15.),(0,2):(0.,1.,15.,19.,26.)}


def test_controller_refuses_existing_output_before_work(tmp_path):
    m = importlib.import_module('revision_20261124.run_calibrated_pilot')
    existing=tmp_path/'existing';existing.mkdir()
    (existing/'evidence.txt').write_text('keep')
    with pytest.raises(FileExistsError):
        m.main(['--output',str(existing)])
    assert (existing/'evidence.txt').read_text()=='keep'


def test_interrupted_planner_is_terminated_and_reaped(tmp_path,monkeypatch):
    import subprocess,sys
    m=importlib.import_module('revision_20261124.run_calibrated_pilot')
    original=subprocess.Popen;children=[]
    def spawn(*args,**kwargs):
        child=original(*args,**kwargs);children.append(child);return child
    def interrupt(seconds):raise KeyboardInterrupt
    monkeypatch.setattr(m.subprocess,'Popen',spawn)
    # Patch the controller's pause only, not subprocess.wait's own sleep.
    monkeypatch.setattr(m,'planner_sleep',interrupt)
    with (tmp_path/'log').open('w') as log:
        with pytest.raises(KeyboardInterrupt):
            m.wait_planner([sys.executable,'-c','import time;time.sleep(20)'],log)
    assert len(children)==1
    assert children[0].poll() is not None
