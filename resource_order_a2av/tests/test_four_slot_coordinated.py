import itertools
import unittest
from four_slot_20261130.coordinated import construct,dependency_depth
from resource_order.model import Message
from revision_20261123.fast_reference.ordering_graph import build


class CoordinatedTests(unittest.TestCase):
    def test_cover_depth_and_actual_whole_messages(self):
        for n in (2,4,8):
            fs=[Message(i*n+j,i,j,1+(i*7+j*3)%11) for i in range(n) for j in range(n) if i!=j]
            p,info=construct(fs,ranks=n)
            self.assertEqual(p.messages,tuple(fs));self.assertEqual(len(set(p.order)),len(fs))
            self.assertEqual(dependency_depth(p),n-1)
            by_id={f.id:f for f in fs}
            for k in range(n-1):
                chosen=[by_id[i] for i in p.order[k*n:(k+1)*n]]
                self.assertEqual({f.src for f in chosen},set(range(n)))
                self.assertEqual({f.dst for f in chosen},set(range(n)))
            graph=build(p,ranks=n,gpus=1)
            self.assertFalse(graph['global_barrier'])
            self.assertEqual(sum(f['bytes'] for f in graph['flows']),sum(f.bytes for f in fs))

    def test_first_matching_is_maximum_volume(self):
        n=4;fs=[Message(i*n+j,i,j,1+(i*7+j*3)%11) for i in range(n) for j in range(n) if i!=j]
        p,info=construct(fs,ranks=n);sizes={(f.src,f.dst):f.bytes for f in fs}
        optimum=max(sum(sizes[i,j] for i,j in enumerate(perm)) for perm in itertools.permutations(range(n))
                    if all(i!=j for i,j in enumerate(perm)))
        self.assertEqual(info['matching_bytes'][0],optimum)
        self.assertEqual(p.order,construct(fs[::-1],ranks=n)[0].order)

    def test_irregular_support_rejected(self):
        with self.assertRaises(ValueError):construct([Message(0,0,1,100)],ranks=3)
        self.assertEqual(construct([],ranks=3)[0].order,())


if __name__=='__main__':unittest.main()
