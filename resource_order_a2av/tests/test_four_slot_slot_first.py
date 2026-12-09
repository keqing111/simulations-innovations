import random
import unittest
from four_slot_20261130.slot_first import construct
from resource_order.model import Network,Link,Message


class SlotFirstTests(unittest.TestCase):
    def test_lazy_heap_equals_exhaustive_greedy(self):
        net=Network(8,[Link(i,8,100 if i%2 else 200,.7) for i in range(8)],1)
        for seed in range(20):
            rng=random.Random(seed)
            fs=[Message(i*8+j,i,j,rng.randint(1,5)*100)
                for i in range(8) for j in range(8) if i!=j]
            for slots in (1,2,4):
                for resources in (False,True):
                    a,meta=construct(fs,net,slots=slots,resource_aware=resources,lazy=True)
                    b,_=construct(fs,net,slots=slots,resource_aware=resources,lazy=False)
                    self.assertEqual(a.order,b.order)
                    self.assertEqual(a.messages,tuple(fs))
                    if not resources:
                        self.assertLessEqual(meta['key_evaluations'],len(fs)*(7//slots+2))

    def test_hot_receiver_does_not_fill_all_source_heads(self):
        net=Network(8,[Link(i,8,100,1) for i in range(8)],1)
        fs=[Message(i*8+j,i,j,1000 if j==0 else 10)
            for i in range(8) for j in range(8) if i!=j]
        plan,meta=construct(fs,net,slots=4)
        by_id={f.id:f for f in fs}
        first=[by_id[i] for i in plan.order if meta['bands'][i]==0]
        self.assertLessEqual(sum(f.dst==0 for f in first),4)
        self.assertEqual({f.src for f in first},set(range(8)))

    def test_empty_invalid_and_deterministic(self):
        net=Network(2,[Link(0,2,100,1),Link(1,2,100,1)],1)
        fs=[Message(0,0,1,10),Message(1,1,0,10)]
        self.assertEqual(construct(fs,net)[0].order,construct(fs[::-1],net)[0].order)
        self.assertEqual(construct([],net)[0].order,())
        with self.assertRaises(ValueError):construct(fs,net,slots=0)


if __name__=='__main__':unittest.main()
