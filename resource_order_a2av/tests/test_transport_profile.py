import unittest
from tests.check_simai_rng import transport_inputs


class TransportInputTest(unittest.TestCase):
    config='RP_TIMER 900\nKMIN_MAP 1 400000000000 800\nKMAX_MAP 1 400000000000 3200\nPMAX_MAP 1 400000000000 0.2\n'
    topology='5 2 1 2 4 A100\n2 3 4\n0 2 3478Gbps 0.1us 0\n1 2 3478Gbps 0.1us 0\n2 3 400Gbps 0.7us 0\n3 4 800Gbps 0.7us 0\n'

    def test_default_unchanged(self):
        self.assertEqual(transport_inputs(self.config,self.topology),(self.config,self.topology))

    def test_timer_only(self):
        config,topology=transport_inputs(self.config,self.topology,rp_timer_us=300)
        self.assertEqual(config,self.config.replace('RP_TIMER 900','RP_TIMER 300'))
        self.assertEqual(topology,self.topology)

    def test_gpu_links_only(self):
        config,topology=transport_inputs(self.config,self.topology,gpu_link_gbps=400)
        self.assertEqual(config,self.config)
        self.assertEqual(topology,self.topology.replace('3478Gbps','400Gbps'))

    def test_invalid_controls(self):
        for options in (dict(rp_timer_us=0),dict(gpu_link_gbps=800),dict(gpu_link_gbps=-1)):
            with self.assertRaises(ValueError):transport_inputs(self.config,self.topology,**options)
        with self.assertRaises(ValueError):
            transport_inputs('RP_TIMER 900\nRP_TIMER 900\n',self.topology,rp_timer_us=300)
