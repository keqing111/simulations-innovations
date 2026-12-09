import unittest
import numpy as np
from four_slot_20261130.window_order import cost,windows,optimize_loads,improve
from four_slot_20261130.coordinated import construct,dependency_depth
from resource_order.model import Link,Network,Message


def naive_cost(a,c):
    return sum(max([sum(a[k,e] for k in range(max(0,t),min(len(a),t+c)))
                    for e in range(a.shape[1])],default=0.) for t in range(1-c,len(a)))/c if len(a) else 0.


class WindowOrderTests(unittest.TestCase):
    def test_complementary_resources_and_dominant_resource_boundary(self):
        loads=np.array([[1.,0.]]*4+[[0.,1.]]*4)
        order,info=optimize_loads(loads,4)
        self.assertLess(info['final_cost_us'],info['initial_cost_us'])
        dominant=np.array([[5.,1.],[7.,3.],[4.,2.],[9.,0.]])
        order,info=optimize_loads(dominant,4)
        self.assertEqual(order,list(range(4)))
        self.assertEqual(info['initial_cost_us'],dominant[:,0].sum())

    def test_score_and_two_window_swap_formula(self):
        rng=np.random.default_rng(83)
        for k in (2,5,9):
            a=rng.integers(0,100,size=(k,4)).astype(float)
            for c in (1,2,4,12):
                self.assertAlmostEqual(cost(a,c),naive_cost(a,c))
                self.assertGreaterEqual(cost(a,c)+1e-9,max(a.sum(axis=0)))
                old=windows(a,c)
                for i in range(k-1):
                    b=a.copy();b[[i,i+1]]=b[[i+1,i]]
                    expected=old.copy();delta=a[i+1]-a[i]
                    expected[i]+=delta;expected[i+c]-=delta
                    np.testing.assert_allclose(expected,windows(b,c))

    def test_strict_descent_stationarity_and_one_slot_invariance(self):
        rng=np.random.default_rng(157)
        for _ in range(20):
            a=rng.integers(0,100,size=(9,5)).astype(float)
            for c in (1,2,4):
                order,info=optimize_loads(a,c)
                self.assertEqual(sorted(order),list(range(len(a))))
                self.assertLessEqual(cost(a[order],c),cost(a,c)+1e-8)
                self.assertTrue(all(s['decrease_us']>0 for s in info['swaps']))
                for i in range(len(a)-1):
                    swapped=order[:];swapped[i],swapped[i+1]=swapped[i+1],swapped[i]
                    self.assertGreaterEqual(cost(a[swapped],c)+1e-8,cost(a[order],c))
                if c==1:self.assertEqual(order,list(range(len(a))))

    def test_group_cover_and_fifo_depth_unchanged(self):
        n=8;net=Network(n,[Link(i,n,100 if i<4 else 200,1) for i in range(n)],1)
        fs=[Message(i*n+j,i,j,1+(i*7+j*3)%11) for i in range(n) for j in range(n) if i!=j]
        plan,_=construct(fs,ranks=n);new,_=improve(plan,net,slots=4)
        self.assertEqual(new.messages,plan.messages)
        old_groups={frozenset(plan.order[i:i+n]) for i in range(0,len(fs),n)}
        new_groups={frozenset(new.order[i:i+n]) for i in range(0,len(fs),n)}
        self.assertEqual(old_groups,new_groups);self.assertEqual(dependency_depth(new),n-1)

    def test_invalid_and_empty(self):
        self.assertEqual(cost(np.empty((0,2)),4),0.)
        for width in (0,-1,1.5,True):
            with self.assertRaises(ValueError):cost(np.zeros((2,2)),width)
        for x in (np.array([1,2]),np.array([[-1,2]]),np.array([[np.nan,1]])):
            with self.assertRaises(ValueError):cost(x,4)


if __name__=='__main__':unittest.main()
