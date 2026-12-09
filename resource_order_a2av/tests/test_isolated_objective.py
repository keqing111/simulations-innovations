import unittest
from resource_order.cover import initial_cover, alternating_cycles, exchange, cover_plan
from resource_order.experiments import demand
from resource_order.isolated_objective import minimize_isolated, weights_for, objective
from resource_order.topology import build_topology


class IsolatedObjectiveTests(unittest.TestCase):
    def test_matches_full_neighborhood_and_preserves_messages(self):
        net=build_topology('tree',racks=2,servers_per_rack=2,gpus_per_server=2)
        for seed in (3,7,19):
            messages=demand(8,1048576,'zipf',seed)
            initial=initial_cover(range(8)); weights=weights_for(messages,net)
            final,history=minimize_isolated(messages,initial,net)
            direct,slow=minimize_isolated(messages,initial,net,cache_pairs=False)
            self.assertEqual((final,history),(direct,slow))
            current=initial
            for record in history:
                candidates=[]
                score=objective(current,weights)
                for a in range(7):
                    for b in range(a+1,7):
                        for cycle in alternating_cycles(current[a],current[b]):
                            changed=exchange(current,a,b,cycle)
                            gain=score-objective(changed,weights)
                            if gain>0:candidates.append((-gain,a,b,cycle))
                best=min(candidates,default=None)
                if best is None:
                    self.assertIsNone(record['move'])
                else:
                    move=record['move']
                    self.assertEqual((-move['gain_ps'],move['a'],move['b'],move['cycle']),best)
                    current=exchange(current,*best[1:])
                plan=cover_plan(messages,current,range(8))
                self.assertEqual(set(plan.order),{m.id for m in messages})
                self.assertEqual(plan.messages,tuple(messages))
            self.assertEqual(current,final)

    def test_no_payload_no_improvement(self):
        net=build_topology('tree',racks=2,servers_per_rack=1,gpus_per_server=1)
        initial=initial_cover(range(2))
        final,history=minimize_isolated([],initial,net)
        self.assertEqual(final,initial)
        self.assertEqual(history[0]['objective_ps'],0)
        self.assertIsNone(history[0]['move'])


if __name__=='__main__':unittest.main()
