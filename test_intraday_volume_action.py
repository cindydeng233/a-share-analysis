import unittest
from datetime import datetime
from types import SimpleNamespace
from intraday_volume_action import evaluate,render
class Tests(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,10,20,10,1)
  self.stock=SimpleNamespace(price=10.06,updated_at='20261020100100')
  self.bars=[['202610200950',10,10,10.1,9.95,100],['202610200955',10,10.02,10.03,9.98,60],['202610201000',10.02,10.06,10.07,10,150]]
  self.c=dict(stamp='202610201000',recent_bars=self.bars,minute_atr=.1,support=9.98,opening_low=9.9,opening_high=10.5,vwap=9.98)
  self.f=dict(trade_context=self.c,entry_evidence=dict(available=True,stamp='202610201000',volume_ratio=1.4))
  self.s=dict(minute_resonance=dict(minute_resonance=dict(m5=self.f,m15={})))
 def run_signal(self):return evaluate(self.stock,self.s,self.now)
 def test_rebound_confirm(self):self.assertEqual(self.run_signal()['label'],'回踩转强｜试仓观察')
 def test_no_confirmation_with_missing_volume(self):
  self.f['entry_evidence']={}
  self.assertFalse(self.run_signal()['confirmed'])
  self.assertNotIn('lower',self.run_signal())
 def test_stale_quote(self):
  self.stock.updated_at='20261020095000'
  self.assertEqual(self.run_signal()['label'],'报价延迟')
 def test_stale_bar(self):
  self.c['stamp']='202610200945'
  self.assertEqual(self.run_signal()['label'],'分钟线待更新')
 def test_gap(self):
  self.bars[-2][0]='202610200945'
  self.assertEqual(self.run_signal()['label'],'分钟线不连续')
 def test_departed(self):
  self.stock.price=11
  self.assertNotIn('lower',self.run_signal())
  self.assertFalse(self.run_signal()['confirmed'])
 def test_weak_background_only_observation(self):
  self.s['minute_resonance']['minute_resonance']['m15']=dict(available=True,last_stamp='202610201000',falling=True)
  self.assertFalse(self.run_signal()['confirmed'])
  self.assertNotIn('lower',self.run_signal())
 def test_stall(self):
  self.c.update(support=9,opening_high=12,vwap=9)
  self.bars[-1]=['202610201000',10.03,10.02,10.2,10,200]
  self.stock.price=10.02
  self.assertEqual(self.run_signal()['label'],'放量滞涨｜回落预警')
 def test_failed_breakout(self):
  self.c.update(support=9,opening_high=10,vwap=9)
  self.bars[-1]=['202610201000',10.02,9.95,10.03,9.94,150]
  self.stock.price=9.95
  self.assertEqual(self.run_signal()['label'],'冲高回落｜减仓观察')
 def test_support_failure(self):
  self.c.update(support=10.1)
  self.bars[-1]=['202610201000',10.02,9.99,10.09,9.98,150]
  self.stock.price=9.99
  self.assertEqual(self.run_signal()['label'],'支撑失守｜减仓确认')
 def test_breakout_retest(self):
  self.c.update(opening_high=10,support=9,vwap=10.05)
  self.bars[:]=[['202610200950',10,10.1,10.12,10,100],['202610200955',10.08,10.03,10.09,10,60],['202610201000',10.03,10.12,10.13,10.02,150]]
  self.stock.price=10.12
  self.assertEqual(self.run_signal()['label'],'回踩守住｜试仓观察')
 def test_volume_breakout(self):
  self.c.update(support=9,vwap=9.9,opening_high=10.5)
  self.bars[-1]=['202610201000',10.02,10.13,10.14,10,180]
  self.stock.price=10.13
  self.assertEqual(self.run_signal()['label'],'放量上攻｜等待回踩')
  self.assertNotIn('lower',self.run_signal())
 def test_impulse_never_supplies_buy_price(self):
  self.bars[-1]=['202610201000',10.02,10.4,10.41,10,250]
  self.stock.price=10.4
  self.assertEqual(self.run_signal()['label'],'急拉偏离｜等待消化')
  self.assertNotIn('lower',self.run_signal())
 def test_range_anchored_to_structure(self):
  a=self.run_signal()
  self.assertTrue(a['confirmed'])
  self.assertEqual((a['lower'],a['upper']),(10.05,10.07))
  self.stock.price=10.07
  b=self.run_signal()
  self.assertEqual((a['lower'],a['upper']),(b['lower'],b['upper']))
  self.stock.price=10.09
  self.assertNotIn('lower',self.run_signal())
 def test_quiet_platform_rebreak(self):
  self.c.update(support=9.8,opening_high=11,vwap=10.03)
  self.bars[:]=[['202610200935',9.9,9.98,10,9.9,100],
   ['202610200940',9.98,10.08,10.1,9.98,200],
   ['202610200945',10.08,10.06,10.09,10.03,70],
   ['202610200950',10.06,10.07,10.09,10.04,70],
   ['202610200955',10.07,10.06,10.09,10.04,70],
   ['202610201000',10.06,10.12,10.13,10.06,180]]
  self.stock.price=10.12
  r=self.run_signal()
  self.assertEqual(r['label'],'平台再突破｜试仓观察')
  self.assertEqual((r['lower'],r['upper']),(10.11,10.13))
 def test_no_positive_on_shrinking_decline(self):
  self.c.update(support=9,vwap=9)
  self.bars[-1]=['202610201000',10.02,9.98,10.03,9.97,30]
  self.stock.price=9.98
  self.assertEqual(self.run_signal()['label'],'缩量回落｜止跌未确认')
 def test_one_bar_delay_never_confirms_or_prices(self):
  from datetime import timedelta
  self.now+=timedelta(minutes=5)
  self.stock.updated_at='20261020100600'
  r=self.run_signal()
  self.assertIn('延迟参考',r['label'])
  self.assertFalse(r['confirmed'])
  self.assertNotIn('lower',r)
 def test_early_strength_without_volume_is_not_buy(self):
  self.f['entry_evidence']={}
  self.c.update(support=8,vwap=9,opening_high=12)
  r=self.run_signal()
  self.assertEqual(r['label'],'上攻增强｜提前关注')
  self.assertFalse(r['confirmed']);self.assertEqual(r['side'],'');self.assertNotIn('lower',r)
 def test_early_weakness_without_volume(self):
  self.f['entry_evidence']={};self.c.update(support=8,vwap=11,opening_high=12)
  self.bars[:]=[['202610200950',10.2,10.1,10.3,10,100],['202610200955',10.1,10,10.2,9.9,100],['202610201000',10,9.9,10.1,9.8,100]]
  self.stock.price=9.9
  r=self.run_signal();self.assertEqual(r['label'],'日内偏弱｜下行延续');self.assertFalse(r['confirmed']);self.assertNotIn('lower',r)
if __name__=='__main__':unittest.main()


