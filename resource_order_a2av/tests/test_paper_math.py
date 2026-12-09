"""Small exhaustive checks of the stated invariants, not performance evidence."""
from fractions import Fraction
from itertools import permutations, product
import unittest

from resource_order.cover import alternating_cycles, dependency_bound, exchange


def complete_covers(n):
    rows = [p for p in permutations(range(n)) if all(i != d for i, d in enumerate(p))]
    return [c for c in product(rows, repeat=n-1)
            if all(len({row[i] for row in c}) == n-1 for i in range(n))]


def exact_dependency(cover, costs):
    send = [Fraction(0)] * len(cover[0])
    recv = send.copy()
    for row in cover:
        for src, dst in enumerate(row):
            if (src, dst) not in costs:
                continue
            forward, reverse, serial = costs[src, dst]
            done = max(send[src], recv[dst] + reverse) + forward + serial
            recv[dst], send[src] = done, done + reverse
    return max(recv)


class PaperMathTests(unittest.TestCase):
    def test_all_four_rank_covers_preserve_coverage_under_each_cycle(self):
        covers = complete_covers(4)
        self.assertTrue(covers)
        all_covers = set(covers)
        for cover in covers:
            for a in range(3):
                for b in range(a+1, 3):
                    for cycle in alternating_cycles(cover[a], cover[b]):
                        self.assertIn(exchange(cover, a, b, cycle), all_covers)

    def test_endpoint_floor_for_dense_sparse_and_asymmetric_delays(self):
        # Directed delays intentionally differ; no symmetric RTT assumption.
        for sparse in (False, True):
            costs = {(i, j): tuple(map(Fraction, (1+i, 2+j, 3+2*i+j)))
                     for i in range(4) for j in range(4)
                     if i != j and (not sparse or (i+j) % 2)}
            sends, recvs = [], []
            for endpoint in range(4):
                outgoing = [v for (i, j), v in costs.items() if i == endpoint]
                incoming = [v for (i, j), v in costs.items() if j == endpoint]
                sends.append(sum(map(sum, outgoing)) - max((v[1] for v in outgoing), default=0))
                recvs.append(sum(map(sum, incoming)))
            bound = max(sends + recvs)
            for cover in complete_covers(4):
                value = exact_dependency(cover, costs)
                self.assertGreaterEqual(value, bound)
                floating = {p: tuple(map(float, v)) for p, v in costs.items()}
                self.assertEqual(float(value), dependency_bound(cover, floating))


if __name__ == '__main__':
    unittest.main()
