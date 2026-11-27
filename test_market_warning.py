import unittest
from datetime import datetime,timedelta
from unittest.mock import patch
import market_warning as m
import market_warning_view as v

class MarketWarningTests(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,10,9,16,0);self.days=m.calendar_days('20261009',23)
 def data(self,direction):
  rows=[[d,100,100,101,99,10] for d in self.days]
  for r in rows[-2:]:r[2]=105 if direction>0 else 95;r[3]=max(101,r[2]);r[4]=min(99,r[2])
  return {'flow':[{'date':d,'net':100*direction} for d in self.days], 'breadth':{'stamp':'2026-10-09T15:00:00','up':80 if direction>0 else 10,'down':10 if direction>0 else 80,'flat':10},'indexes':{'sh000001':rows,'sz399001':rows}}
 def test_positive_and_negative_consensus(self):
  for direction,tone in [(1,'red'),(-1,'green')]:
   s=m.evaluate(self.data(direction),self.now);self.assertEqual(s['tone'],tone);self.assertTrue(s['confirmed']);self.assertEqual(s['count'],3);self.assertEqual(s['windows'][1]['net'],direction*2000)
 def test_repair_not_hidden_by_strong_thresholds(self):
  d=self.data(1)
  for row in d['flow'][:-3]:row['net']=-300
  for row in d['flow'][-3:]:row['net']=50
  d['breadth'].update(up=64,down=32,flat=4)
  rows=[[day,100,100,101,99,10] for day in self.days]
  d['indexes']={k:rows for k in ('sh000001','sz399001')}
  s=m.evaluate(d,self.now)
  self.assertEqual(s['title'],'市场修复｜反弹观察')
  self.assertEqual(s['count'],0);self.assertEqual(s['improving'],2)
  self.assertEqual(s['money']['label'],'资金回流｜力度一般')
  self.assertEqual(s['breadth']['label'],'上涨占优')
  self.assertLess(s['windows'][1]['net'],0)
  rows[-1][2]=100.5
  self.assertEqual(m.evaluate(d,self.now)['title'],'反弹启动观察')
 def test_index_breakdown_overrides_early_improvement(self):
  d=self.data(-1)
  for row in d['flow']:row['net']=50
  d['breadth'].update(up=64,down=32,flat=4)
  self.assertEqual(m.evaluate(d,self.now)['title'],'风险升温')
 def test_missing_day_no_false_cumulative(self):
  d=self.data(-1);d['flow'].pop(-4);s=m.evaluate(d,self.now);self.assertFalse(s['ready']);self.assertIsNone(s['windows'][0]['net']);self.assertEqual(s['tone'],'yellow')
 def test_stale_breadth_gates_alert(self):
  d=self.data(-1);d['breadth']['stamp']='2026-10-08T15:00:00';self.assertFalse(m.evaluate(d,self.now)['ready'])
 def test_intraday_flow_excluded(self):
  now=datetime(2026,10,9,14);r=m.closed_flow(self.data(1)['flow'],now);self.assertEqual(r[-1]['date'],'20261008')
 def test_invalid_numbers_not_zero(self):
  r=m.parse_flow({'data':{'klines':['2026-10-08,-','2026-10-09,nan','2026-09-30,100000000']}});self.assertEqual(r,[{'date':'20260930','net':1}])
 def test_single_market_does_not_confirm(self):
  d=self.data(1);del d['indexes']['sz399001'];self.assertFalse(m.evaluate(d,self.now)['ready'])
 def test_holidays_excluded(self):
  self.assertNotIn('20261001',self.days);self.assertNotIn('20260925',self.days)
 def test_view_empty_and_populated(self):
  for data in [{},self.data(1)]:
   text=v.render(m.evaluate(data,self.now));self.assertIn('市场风险与启动预警',text);self.assertNotIn('模拟',text);self.assertIn('/api/market-warning',text)
 def test_snapshot_has_no_network(self):
  with patch.object(m,'request',side_effect=AssertionError('network')):m.snapshot()

class CloseRetentionTests(MarketWarningTests):
 def test_saved_close_survives_next_close_missing(self):
  d=self.data(1);d['last_close']=m.evaluate(d,self.now)
  result=m.display_state(d,datetime(2026,10,12,16))
  self.assertEqual(result['display_mode'],'saved_close');self.assertEqual(result['asof'],'20261009');self.assertTrue(result['confirmed'])
 def test_old_close_not_used_as_live_signal(self):
  d=self.data(1);d['last_close']=m.evaluate(d,self.now)
  result=m.display_state(d,datetime(2026,10,12,10))
  self.assertNotEqual(result['display_mode'],'saved_close')
 def test_weekend_close_is_retained(self):
  self.assertTrue(m.display_state(self.data(1),datetime(2026,10,10,12))['confirmed'])
 def test_partial_close_keeps_real_windows(self):
  d=self.data(1);del d['indexes']['sz399001']
  result=m.display_state(d,self.now)
  self.assertEqual(result['title'],'收盘数据同步中');self.assertTrue(result['windows'][1]['ready']);self.assertFalse(result['confirmed'])
 def test_intraday_fetch_not_promoted_to_close(self):
  d=self.data(1);d['flow_checked']='2026-10-09T14:59:00'
  self.assertFalse(m.evaluate(d,self.now)['confirmed'])
 def test_intraday_index_cache_not_promoted_to_close(self):
  d=self.data(1);d['index_day']='20261008'
  self.assertFalse(m.evaluate(d,self.now)['confirmed'])

if __name__=='__main__':unittest.main()
