"""Recovery must exclude failures and unfinished directories, not just successes."""
import csv
import importlib.util
from pathlib import Path
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]


def module():
    path = ROOT / 'revision_20261123/resume_study.py'
    assert path.exists(), 'Recovery entry has not been implemented'
    spec = importlib.util.spec_from_file_location('resume_study_test', path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def history(tmp_path, rows):
    old = tmp_path / 'old'
    old.mkdir()
    (old / 'runs').mkdir()
    with (old / 'summary.csv').open('w') as stream:
        writer = csv.DictWriter(stream, fieldnames=('topology', 'seed', 'slots', 'method', 'status'))
        writer.writeheader()
        writer.writerows(rows)
    return old


def row(method, status):
    return dict(topology='tree', seed=83, slots=1, method=method, status=status)


def test_skips_success_failure_and_uncommitted_even_when_finished_marker_exists(tmp_path):
    m = module()
    old = history(tmp_path, [row('spreadout', 'success'), row('small-first', 'failed')])
    orphan = old / 'runs/tree-s83-c1-large-first'
    orphan.mkdir()
    (orphan / 'commands.csv.events.csv').write_text('event\nfinished\n')
    keys = [('tree', 83, 1, x) for x in ('spreadout', 'small-first', 'large-first', 'leximax')]
    records, pending = m.inventory(old, keys)
    assert pending == [('tree', 83, 1, 'leximax')]
    assert [r['status'] for r in records] == ['success', 'failed', 'interrupted']
    assert not records[-1].get('delivery_ns')
    assert not (orphan / 'result.json').exists()


def test_rejects_duplicate_or_unknown_historical_condition(tmp_path):
    m = module()
    old = history(tmp_path, [row('spreadout', 'success'), row('spreadout', 'success')])
    with pytest.raises(ValueError, match='duplicate'):
        m.inventory(old, [('tree', 83, 1, 'spreadout')])
    with pytest.raises(ValueError, match='unknown'):
        m.inventory(old, [('tree', 83, 1, 'leximax')])


def test_unknown_run_directory_fails_closed(tmp_path):
    m = module()
    old = history(tmp_path, [])
    (old / 'runs/unrecognized-run').mkdir()
    with pytest.raises(ValueError, match='unknown'):
        m.inventory(old, [('tree', 83, 1, 'spreadout')])


def test_plan_selection_reuses_complete_old_folder_and_never_refills_partial_one(tmp_path):
    m = module()
    old, new = tmp_path / 'old', tmp_path / 'new'
    folder = old / 'plans/leaf-spine-s131'
    (folder / 'spreadout').mkdir(parents=True)
    (folder / 'spreadout/plan.json').write_text('{}')
    assert m.plan_source('leaf-spine', 131, 'spreadout', old, new) == folder / 'spreadout'
    # Missing method in an already attempted planning folder stays unavailable.
    assert m.plan_source('leaf-spine', 131, 'leximax', old, new) == folder / 'leximax'
    assert m.plan_source('leaf-spine', 149, 'leximax', old, new) == new / 'plans/leaf-spine-s149/leximax'


def test_fresh_output_guard_does_not_overwrite(tmp_path):
    m = module()
    target = tmp_path / 'new'
    target.mkdir()
    (target / 'manifest.json').write_text('preserve')
    with pytest.raises(FileExistsError):
        m.create_output(target)
    assert (target / 'manifest.json').read_text() == 'preserve'


def test_post_audit_failure_does_not_export_completion_times():
    m = module()
    assert hasattr(m, 'replay_fields'), 'Failed replay timing needs a success gate'
    raw = dict(status='failed', delivery_ns=100, ack_drain_ns=120, wall_s=1.5,
               error='unexpected route', historical_exact=True)
    result = m.replay_fields(raw)
    assert result['status'] == 'failed'
    assert result['delivery_ns'] is None and result['ack_drain_ns'] is None
    assert result['historical_exact'] is None
    assert result['wall_s'] == 1.5 and result['error'] == 'unexpected route'
    assert raw['delivery_ns'] == 100  # Keep the raw diagnostic record unchanged.
    assert m.replay_fields(dict(raw, status='success'))['delivery_ns'] == 100


def test_planning_deadline_is_enforced_by_child_supervisor():
    m = module()
    assert hasattr(m, 'deadline_command'), 'Planner needs an independent deadline supervisor'
    started = time.monotonic()
    process = subprocess.Popen(m.deadline_command(
        [sys.executable, '-c', 'import time; time.sleep(30)'], .1), start_new_session=True)
    try:
        assert process.wait(timeout=3) == 124
        assert time.monotonic() - started < 3
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
