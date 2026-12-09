import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from resource_order import cover_transfer
from resource_order.cover import initial_cover,cover_plan
from resource_order.experiments import demand
from resource_order.topology import build_topology


class CoverTransferTests(unittest.TestCase):
    def test_frozen_cover_is_reused_with_new_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'template';source.mkdir();out=Path(folder)/'output'
            (source/'manifest.json').write_text(json.dumps(dict(topology='tree',scale='32',profile='heterogeneous')))
            state=dict(status='proxy_stationary',cover=initial_cover(range(32)),rank_order=list(range(32)),
                       planning_s=999,history=[dict(move=None)])
            (source/'planning.json').write_text(json.dumps(state));seen=[]
            def fake_run(plan,net,dest,binary):
                seen.append(plan);dest.mkdir();return dict(status='success',delivery_ns=123)
            argv=['transfer','--template',str(source),'--output',str(out),'--seeds','47','59','--kib','1']
            with patch('sys.argv',argv),patch.object(cover_transfer,'run',side_effect=fake_run):
                self.assertEqual(cover_transfer.main(),0)
            self.assertEqual(len(seen),8)
            for i,seed in enumerate((47,59)):
                expected=cover_plan(demand(32,1024,'zipf',seed),state['cover'],state['rank_order'])
                self.assertEqual(seen[i*4],expected)
                for plan in seen[i*4:i*4+4]:self.assertEqual(plan.messages,expected.messages)
            with (out/'summary.csv').open() as f:rows=list(csv.DictReader(f))
            self.assertEqual(len(rows),8)
            state['cover']=[list(row) for row in state['cover']];state['cover'][0][0]=0
            (source/'planning.json').write_text(json.dumps(state))
            with self.assertRaises(ValueError):cover_transfer.load_template(source)
