import unittest
from audit_route_capacity import audit, shortest_paths
from resource_order.model import Link, Message, Network


class RouteCapacityTests(unittest.TestCase):
    def test_single_path_cannot_redistribute_work(self):
        net=Network(2,[Link(0,2,100,.1),Link(2,1,50,.1)],1)
        r=audit([Message(0,0,1,12500)],net)
        self.assertEqual(r['path_counts'],{1:1})
        self.assertEqual(r['current_exact'],'2')
        self.assertEqual(r['current_exact'],r['lower_exact'])
        self.assertTrue(r['fractional_optimal'])

    def test_parallel_paths_cut_and_fractional_equality(self):
        net=Network(2,[Link(0,2,100,.1),Link(2,1,100,.1),
                       Link(0,3,100,.1),Link(3,1,100,.1)],1)
        r=audit([Message(0,0,1,12500)],net,[('source',{0})])
        self.assertEqual(r['path_counts'],{2:1})
        self.assertEqual(r['current_exact'],'1')
        self.assertEqual(r['lower_exact'],'1/2')
        self.assertEqual(r['fractional_exact'],'1/2')
        self.assertEqual(r['possible_capacity_reduction_pct'],50)
        self.assertTrue(r['fractional_optimal'])

    def test_shared_endpoint_remains_a_bottleneck(self):
        net=Network(2,[Link(0,4,50,.1),Link(4,2,100,.1),Link(2,1,100,.1),
                       Link(4,3,100,.1),Link(3,1,100,.1)],1)
        r=audit([Message(0,0,1,12500)],net)
        self.assertEqual(r['path_counts'],{2:1})
        self.assertEqual(r['current_exact'],'2')
        self.assertEqual(r['fractional_exact'],'2')
        self.assertEqual(r['possible_capacity_reduction_pct'],0)

    def test_asymmetric_paths_uniform_split_need_not_be_optimal(self):
        net=Network(2,[Link(0,2,100,.1),Link(2,1,100,.1),
                       Link(0,3,50,.1),Link(3,1,50,.1)],1)
        r=audit([Message(0,0,1,12500)],net,[('source',{0})])
        self.assertEqual(r['lower_exact'],'2/3')
        self.assertEqual(r['fractional_exact'],'1')
        self.assertFalse(r['fractional_optimal'])
        with self.assertRaises(ValueError):shortest_paths(net,0,1,limit=1)


if __name__=='__main__':unittest.main()
