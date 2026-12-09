"""Pilot orchestration contract with a mocked optimizer; never launches ns-3."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from resource_order.cover import initial_cover, cover_plan, exchange, alternating_cycles
from resource_order.model import Message
from resource_order.topology import build_topology
from revision_20261123 import run_multislot_pilot as pilot


class MultislotPilotTests(unittest.TestCase):
    def test_planning_timeout_is_enforced_without_controller_polling(self):
        command = pilot.deadline_command([sys.executable, '-c', 'import time; time.sleep(30)'], .05)
        result = subprocess.run(command, timeout=3, capture_output=True)
        self.assertEqual(result.returncode, 124)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='multislot-pilot-unit-')
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.base=root/'base';self.base.mkdir()
        self.out=root/'out';self.out.mkdir()
        self.state=root/'checkpoint.json'
        self.library=root/'native.so';self.library.write_bytes(b'unit-test-only')
        self.flows=tuple(Message(s*8+d,s,d,1000+s+d) for s in range(8) for d in range(8) if s!=d)
        self.cover=initial_cover(range(8))
        plan=cover_plan(self.flows,self.cover,range(8))
        pilot.save(self.base/'plan.json',dict(messages=[vars(f) for f in self.flows],order=plan.order))
        pilot.save(self.state,dict(cover=self.cover,rank_order=list(range(8)),history=[dict(move=None)]))
        pilot.save(self.out/'manifest.json',dict(native=dict(binary=str(self.library),binary_sha256=pilot.digest(self.library))))
        self.net=build_topology('tree',racks=2,servers_per_rack=1,gpus_per_server=4)
        for target,value in (('BASE',self.base),('OUT',self.out),('CHECKPOINT',self.state)):
            context=patch.object(pilot,target,value);context.start();self.addCleanup(context.stop)
        for target,value in (('demand',self.flows),('network_for',self.net)):
            context=patch.object(pilot,target,return_value=value);context.start();self.addCleanup(context.stop)

    def test_phase_two_uses_completed_new_phase_one(self):
        changed=exchange(self.cover,0,1,alternating_cycles(self.cover[0],self.cover[1])[0])
        observed=[]
        def optimizer(messages,cover,network,**kwargs):
            observed.append((kwargs['phase'],cover,kwargs['slots']))
            result=changed if kwargs['phase']=='scalar' else cover
            kwargs['on_step'](result,dict(iteration=0,joint_us=1.,move=None))
            return result,[]
        with patch.object(pilot,'minimize',side_effect=optimizer):
            pilot.worker('scalar');pilot.worker('refine')
        self.assertEqual(observed,[('scalar',self.cover,4),('refine',changed,4)])
        for phase in ('scalar','refine'):
            self.assertEqual(pilot.read_plan(self.out/phase/'plan').messages,self.flows)
            usage=pilot.load(self.out/phase/'planning-usage.json')
            self.assertEqual(usage['status'],'completed')
            self.assertGreater(usage['peak_rss_kib'],0)
        with self.assertRaises(FileExistsError):pilot.worker('scalar')

    def test_failed_optimizer_is_not_exported_as_plan(self):
        with patch.object(pilot,'minimize',side_effect=RuntimeError('test failure')):
            with self.assertRaises(RuntimeError):pilot.worker('scalar')
        self.assertFalse((self.out/'scalar/plan/plan.json').exists())
        self.assertEqual(pilot.load(self.out/'scalar/planning-usage.json')['status'],'failed')

    def test_unfinished_scalar_cannot_seed_refinement(self):
        (self.out/'scalar').mkdir()
        pilot.save(self.out/'scalar/planning.json',dict(history=[dict(move={'a':0})],cover=self.cover))
        with patch.object(pilot,'minimize') as optimizer:
            with self.assertRaisesRegex(ValueError,'did not converge'):pilot.worker('refine')
            optimizer.assert_not_called()


if __name__=='__main__':unittest.main()
