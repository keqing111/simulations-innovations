"""Portable correctness suite; excludes audits requiring deleted old raw traces."""
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
PATTERNS=('test_model.py','test_topology.py','test_experiments.py','test_scheduler.py',
          'test_cover.py','test_refinement.py','test_scan_limit.py','test_simai.py',
          'test_pairwise_control.py','test_four_slot*.py','test_fast_reference_export.py',
          'test_fast_reference_dependencies.py','test_packet_dag_runtime.py')
suite=unittest.TestSuite()
for pattern in PATTERNS:
    suite.addTests(unittest.TestLoader().discover(str(ROOT/'tests'),pattern=pattern))
result=unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not result.wasSuccessful())
