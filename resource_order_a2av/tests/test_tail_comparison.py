import unittest
from pathlib import Path
from unittest.mock import patch
from revision_20261123.tail_comparison import account,rate_trace


class TailComparisonTests(unittest.TestCase):
    def test_slack_is_subtracted_not_added(self):
        before={(0,1):dict(bytes=10,data_release=3,data_ready=8),
                (2,3):dict(bytes=20,data_release=0,data_ready=10)}
        after={(0,1):dict(bytes=10,data_release=4,data_ready=12),
               (2,3):dict(bytes=20,data_release=0,data_ready=9)}
        self.assertEqual(account(before,after,(0,1)),dict(delta_start_ns=1,delta_duration_ns=3,
                                                         old_tail_slack_ns=2,collective_delta_ns=2))

    def test_rejects_non_tail_or_changed_size(self):
        data={(0,1):dict(bytes=10,data_release=3,data_ready=8),
              (2,3):dict(bytes=20,data_release=0,data_ready=10)}
        with self.assertRaises(ValueError):account(data,data,(0,1))
        other={**data,(2,3):dict(bytes=21,data_release=0,data_ready=10)}
        with self.assertRaises(ValueError):account(data,other,(2,3))

    def test_rate_log_uses_tagged_qp_size_not_fct_payload(self):
        rows=[dict(time='100',src='0',dst='1',size=str(size),curr_rate=str(rate))
              for size,rate in ((8,1000),(1000,20),(1008,40),(1008,30))]
        with patch('revision_20261123.tail_comparison.rows',return_value=iter(rows)):
            result=rate_trace(Path('/unused'),(0,1),1000,10)
        self.assertEqual(result,dict(samples=[dict(time_ns=90,rate_bps=40),dict(time_ns=90,rate_bps=30)],
                                     min_observed_bps=30))


if __name__=='__main__':unittest.main()
