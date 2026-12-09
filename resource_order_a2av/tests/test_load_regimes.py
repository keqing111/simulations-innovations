import unittest
from resource_order.cover import initial_cover,dependency_bound,isolated_costs,exchange,alternating_cycles
from resource_order.diagnostics import demand_bounds
from resource_order.experiments import demand
from resource_order.topology import build_topology
from tests.analyze_load_regimes import exact_dependency_certificate


class LoadRegimeTests(unittest.TestCase):
    def test_exact_lower_bound_and_float_replay(self):
        net=build_topology('tree',racks=2,servers_per_rack=1,gpus_per_server=2)
        for seed in (3,7,19):
            flows=demand(4,1048576,'zipf',seed)
            initial=initial_cover(range(4));covers=[initial]
            for a in range(3):
                for b in range(a+1,3):
                    covers += [exchange(initial,a,b,c) for c in alternating_cycles(initial[a],initial[b])]
            lower=demand_bounds(flows,net)
            for cover in covers:
                result=exact_dependency_certificate(flows,cover,net)
                self.assertAlmostEqual(result['dependency_us'],dependency_bound(cover,isolated_costs(flows,net)),places=9)
                self.assertAlmostEqual(result['endpoint_lower_us'],max(lower['sender_us'],lower['receiver_us']),places=9)
                self.assertGreaterEqual(result['dependency_us'],result['endpoint_lower_us'])

    def test_single_message_reaches_proxy_lower_bound(self):
        net=build_topology('tree',racks=2,servers_per_rack=1,gpus_per_server=1)
        flows=demand(2,1024,'balanced',1)[:1]
        result=exact_dependency_certificate(flows,initial_cover(range(2)),net)
        self.assertEqual(result['exact_gap'],'0')
        self.assertTrue(result['proxy_optimal'])


if __name__=='__main__':unittest.main()
