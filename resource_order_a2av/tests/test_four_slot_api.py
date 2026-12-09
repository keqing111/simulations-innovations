import unittest
from four_slot_20261130 import plan
from four_slot_20261130.coordinated import construct,dependency_depth
from four_slot_20261130.window_order import improve
from resource_order.model import Message,Network,Link


class PlannerApiTests(unittest.TestCase):
    def test_composed_api_matches_checked_components(self):
        n=8;net=Network(n,[Link(i,n,100 if i%2 else 200,.7) for i in range(n)],1)
        fs=[Message(i*n+j,i,j,1+(i*7+j*3)%11) for i in range(n) for j in range(n) if i!=j]
        first,_=construct(fs,ranks=n);expected,_=improve(first,net,slots=4)
        actual,info=plan(fs,net,slots=4)
        self.assertEqual(actual,expected);self.assertEqual(actual.messages,tuple(fs))
        self.assertEqual(dependency_depth(actual),n-1)
        self.assertEqual(info['slots'],4)
        self.assertGreaterEqual(info['total_s'],0)
        self.assertLessEqual(info['reordering']['final_cost_us'],info['reordering']['initial_cost_us']+1e-8)

    def test_empty_and_invalid(self):
        net=Network(2,[Link(0,2,100,1),Link(1,2,100,1)],1)
        p,info=plan([],net);self.assertEqual(p.order,())
        with self.assertRaises(ValueError):plan([],net,slots=0)
        with self.assertRaises(ValueError):plan([Message(0,0,1,10)],net)


if __name__=='__main__':unittest.main()
