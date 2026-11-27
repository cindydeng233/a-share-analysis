import unittest
from datetime import datetime
from test_ma5_trend import rows
from position_trend import calculate,current,entry_allowed
from test_entry_methods import EntryTests

class PositionTests(unittest.TestCase):
 def setUp(self):self.now=datetime(2026,9,23,10)
 def calc(self,prices):return calculate(rows(prices),self.now)
 def test_up_down_and_sideways(self):
  self.assertEqual(self.calc(list(range(1,41)))['state'],'holding')
  r=self.calc(list(range(50,10,-1)));self.assertEqual(r['state'],'weak');self.assertGreaterEqual(r['below_days'],3)
  self.assertEqual(self.calc([10]*30)['state'],'uncertain')
 def test_repair_and_pullback(self):
  self.assertEqual(self.calc(list(range(60,20,-1))+[33])['state'],'repair')
  self.assertEqual(self.calc(list(range(1,41))+[29])['state'],'pullback')
 def test_freshness_and_no_weekly_fallback(self):
  signal={'stage_code':2};self.assertFalse(entry_allowed(signal,self.now))
  signal['position_trend']=self.calc(list(range(1,41)));signal['stage_code']=4
  self.assertTrue(entry_allowed(signal,self.now))
  signal['position_trend']['asof']='20260921';self.assertFalse(entry_allowed(signal,self.now))
 def test_intraday_does_not_change_count(self):
  data=rows(list(range(1,41)))+[['20260923',1,1,2,.5,10]]
  self.assertEqual(calculate(data,self.now)['state'],'holding')
 def test_weekly_down_does_not_block_confirmed_entry(self):
  fixture=EntryTests();fixture.setUp();fixture.signal['stage_code']=4;fixture.f['trend']='下降'
  self.assertTrue(fixture.get()['primary']['actionable'])
  fixture.signal['position_trend']['state']='repair';self.assertFalse(fixture.get()['primary']['actionable'])
