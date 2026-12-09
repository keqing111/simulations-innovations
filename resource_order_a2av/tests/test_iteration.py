import tempfile
import unittest
from pathlib import Path

from resource_order.model import Message,Plan
from resource_order.scheduler import construct
from resource_order.topology import build_topology


class IterationTests(unittest.TestCase):
    def test_orthogonal_switches_preserve_original_variants(self):
        n=build_topology('leaf-spine',racks=2,servers_per_rack=1,gpus_per_server=2)
        flows=[Message(len(range(i*3+j)),i,d,100+(i*7+d*13)%100)
               for i in range(4) for j,d in enumerate(k for k in range(4) if k!=i)]
        for shared in (False,True):
            a=construct(flows,n,shared=shared)
            b=construct(flows,n,anchor_shared=shared,fill_shared=shared)
            self.assertEqual(a.dependency_key(),b.dependency_key())

    def test_dependency_diagnostics_count_path_not_groups(self):
        from resource_order.diagnostics import dependency_depth,merge_intervals
        p=Plan.from_order([Message(0,0,1,100),Message(1,2,3,100),Message(2,0,3,100)],[0,1,2])
        self.assertEqual(dependency_depth(p),{0:1,1:1,2:2})
        self.assertEqual(merge_intervals([(5,9),(0,3),(2,6),(12,14)]),[(0,9),(12,14)])


if __name__=='__main__':unittest.main()
