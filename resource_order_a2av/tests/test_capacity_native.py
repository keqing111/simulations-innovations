import ctypes
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from resource_order.capacity_bound import capacity_evaluator
from resource_order.cover import initial_cover,exchange,alternating_cycles
from resource_order.refinement import proxy_from_work
from resource_order.refinement import minimize_leximax
from resource_order.experiments import demand
from resource_order.topology import build_topology
from tests.replay_capacity_search import CapacityReplay


@unittest.skipUnless(shutil.which('c++'),'C++ compiler required for capacity prototype')
class CapacityNativeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory(prefix='a2av-capacity-test-')
        output=Path(cls.temp.name)/'capacity.so'
        source=Path(__file__).resolve().parents[1]/'resource_order/capacity_native.cpp'
        subprocess.run(['c++','-std=c++17','-O2','-ffp-contract=off','-fPIC','-shared',
                        str(source),'-o',str(output)],check=True,capture_output=True)
        cls.library=ctypes.CDLL(str(output))

    @classmethod
    def tearDownClass(cls):cls.temp.cleanup()

    def test_full_cycle_replay_bitwise_equal(self):
        rng=random.Random(73)
        for n in (4,8,16):
            cover=initial_cover(range(n));work={}
            for s in range(n):
                for d in range(n):
                    if s==d or rng.random()<.15:continue
                    work[s,d]=tuple((e,rng.randrange(1,2**20)*.008/rng.choice((100,200,400,800)))
                                    for e in rng.sample(range(n),rng.randrange(1,min(n,6))))
            fast=capacity_evaluator(cover,work,self.library)
            self.assertEqual(fast(0,0,()).hex(),proxy_from_work(cover,work).hex())
            for a in range(n-1):
                for b in range(a+1,n-1):
                    for cycle in alternating_cycles(cover[a],cover[b]):
                        changed=exchange(cover,a,b,cycle)
                        self.assertEqual(fast(a,b,cycle).hex(),proxy_from_work(changed,work).hex())
            fast.close()

    def test_partial_empty_and_invalid_inputs(self):
        cover=((1,None),(None,0));work={(0,1):(('link',1.5),),(1,0):(('link',2.5),)}
        fast=capacity_evaluator(cover,work,self.library)
        self.assertEqual(fast(0,0,()),proxy_from_work(cover,work))
        self.assertEqual(fast(0,1,(0,1)),proxy_from_work(cover[::-1],work))
        with self.assertRaises(ValueError):fast(0,2,())
        with self.assertRaises(ValueError):fast(0,1,(-1,))
        fast.close()
        with self.assertRaises(ValueError):fast(0,1,())
        with self.assertRaises(ValueError):capacity_evaluator(cover,{(0,1):(('link',float('nan')), )},self.library)
        empty=capacity_evaluator(cover,{},self.library)
        self.assertEqual(empty(0,1,()),0.)
        empty.close()

    def test_small_search_trajectory_unchanged(self):
        network=build_topology('tree',racks=2,servers_per_rack=2,gpus_per_server=2)
        flows=demand(8,2**20,'zipf',19);cover=initial_cover(range(8))
        expected=minimize_leximax(flows,cover,network)
        def native_proxy(rows,work):
            evaluate=capacity_evaluator(rows,work,self.library)
            try:return evaluate(0,0,())
            finally:evaluate.close()
        with patch('resource_order.refinement.proxy_from_work',native_proxy):
            actual=minimize_leximax(flows,cover,network)
        self.assertEqual(actual,expected)

    def test_cached_replay_adapter_keeps_trajectory(self):
        network=build_topology('tree',racks=2,servers_per_rack=2,gpus_per_server=2)
        flows=demand(8,2**20,'zipf',23);cover=initial_cover(range(8))
        expected=minimize_leximax(flows,cover,network)
        replay=CapacityReplay(cover,self.library)
        try:
            with patch('resource_order.refinement.proxy_from_work',replay):
                actual=minimize_leximax(flows,cover,network,on_step=replay.advance)
        finally:replay.close()
        self.assertEqual(actual,expected)


if __name__=='__main__':unittest.main()
