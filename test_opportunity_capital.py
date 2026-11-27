import unittest
from unittest.mock import patch
from datetime import datetime
import capital_flow_board as b
import opportunity_capital as c
from capital_rank import CapitalFlow
class CandidateFlowTests(unittest.TestCase):
 def test_all_keeps_nonranking_stock(self):
  self.assertEqual(b.summarize([('a',10),('b',-2),('c',-3)],['a','b','c'],'all'),{'net':5,'days':1})
 def test_unknown_not_zero(self):
  self.assertIn('资金待更新',c.cell(None))
  self.assertNotIn('+0',c.cell(None))
 def test_signed_and_timestamp(self):
  p=CapitalFlow(0,'002415','测试',0,0,-100000000,0,0,'',2,history_dates='20261009,20261012,20261013',history_source='东方财富',flow_version=2,current_net=10000000,current_ratio=2,current_at='2026-10-14 10:00:00')
  with patch('opportunity_capital.state',return_value=('历史流出，当日回流','up')):
   h=c.cell(p)
  self.assertIn('近3日 -1.00亿',h);self.assertIn('流出 2/3日',h);self.assertIn('历史流出，当日回流',h);self.assertIn('2026-10-14 10:00:00',h)
 def test_one_inflow_day_not_continuous(self):
  p=CapitalFlow(0,'600867','测试',0,0,10,0,0,'',1,flow_version=2)
  with patch('opportunity_capital.state',return_value=('流入延续','up')):
   h=c.cell(p)
  self.assertIn('当日流入',h);self.assertNotIn('持续流入',h)
 def test_history_unknown_not_displayed_as_zero(self):
  p=CapitalFlow(0,'600867','测试',0,0,0,0,0,'')
  h=c.cell(p)
  self.assertIn('近3日 待更新',h);self.assertNotIn('流入 0/3',h)
if __name__=='__main__':unittest.main()
