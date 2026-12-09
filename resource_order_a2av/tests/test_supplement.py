from collections import defaultdict
import random
import unittest
from pathlib import Path
from resource_order.experiments import demand
from resource_order.supplement import shared_destinations,check_native_interfaces


class SupplementTests(unittest.TestCase):
    def test_shared_preserves_bytes_and_aligns_popularity(self):
        original=demand(8,1048576,'zipf',83)
        changed=shared_destinations(original,8,83)
        self.assertEqual(changed,shared_destinations(original,8,83))
        self.assertEqual([(f.id,f.src,f.bytes) for f in original],[(f.id,f.src,f.bytes) for f in changed])
        popularity=list(range(8));random.Random(83).shuffle(popularity)
        groups=defaultdict(list)
        for f in changed:groups[f.src].append(f)
        for src,fs in groups.items():
            self.assertEqual({f.dst for f in fs},set(range(8))-{src})
            self.assertEqual([f.dst for f in sorted(fs,key=lambda f:(-f.bytes,f.id))],
                             [d for d in popularity if d!=src])
            self.assertEqual(sum(f.bytes for f in fs),1048576)

    def test_size_pairing_keeps_destination_rank_sequence(self):
        large=demand(128,4*1048576,'zipf',83)
        small=demand(128,1048576,'zipf',83)
        self.assertEqual([(f.id,f.src,f.dst) for f in large],[(f.id,f.src,f.dst) for f in small])
        self.assertEqual(sum(f.bytes for f in large),4*sum(f.bytes for f in small))

    def test_sparse_rejected(self):
        with self.assertRaises(ValueError):shared_destinations(demand(8,1024,'zipf',83)[:-1],8,83)

    def test_native_abi_separation(self):
        root=Path(__file__).resolve().parents[1]/'build'
        joint=root/'dependency_partial.so'; prefix=root/'dependency_prefix.so'
        if not joint.exists() or not prefix.exists():self.skipTest('optional native libraries absent')
        check_native_interfaces(joint,prefix)
        with self.assertRaises(AttributeError):check_native_interfaces(prefix,prefix)


if __name__=='__main__':unittest.main()
