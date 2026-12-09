import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'revision_20261123'))
from refinement_gate import select_record, source_method


class RefinementGateTests(unittest.TestCase):
    def test_rule_depends_only_on_slot_count(self):
        self.assertEqual(source_method(1), 'leximax')
        for slots in (2, 4, 8, 16):
            self.assertEqual(source_method(slots), 'cover-joint')
        for invalid in (0, -1, True, 2.0):
            with self.assertRaises(ValueError):
                source_method(invalid)

    def test_never_cherry_picks_faster_or_successful_alternative(self):
        rows = [dict(topology='tree', seed=97, slots=4, method='cover-joint',
                     status='failed', delivery_ns=None),
                dict(topology='tree', seed=97, slots=4, method='leximax',
                     status='success', delivery_ns=1)]
        self.assertIs(select_record(rows, topology='tree', seed=97, endpoint_slots=4), rows[0])
        self.assertIsNone(select_record(rows[1:], topology='tree', seed=97, endpoint_slots=4))
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            select_record(rows+rows, topology='tree', seed=97, endpoint_slots=4)


if __name__ == '__main__':
    unittest.main()
