import unittest
from resource_order.cover import initial_cover,exchange,alternating_cycles
from resource_order.cover_trajectory import at_steps


class TrajectoryTests(unittest.TestCase):
    def test_pending_last_move_is_not_applied_and_snapshot_must_match(self):
        c=initial_cover(range(4));cycle=alternating_cycles(c[0],c[1])[0]
        move=dict(a=0,b=1,cycle=cycle);changed=exchange(c,0,1,cycle)
        state=dict(rank_order=list(range(4)),cover=changed,history=[dict(iteration=i,move=move) for i in range(2)])
        self.assertEqual(at_steps(state,[0,1]),{0:c,1:changed})
        with self.assertRaises(ValueError):at_steps(state,[2])
        state['cover']=c
        with self.assertRaises(ValueError):at_steps(state,[0])
