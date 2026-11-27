import unittest
from test_observation_rules import ObservationTests
from breakout_memory import operation
from strategy_views import entry_explanation
from intraday_trading import display_priority

class Handoff(ObservationTests):
 def breakout(self):
  a=self.action();a['levels'].update(breakout=10,entry_max=10.2,reduce=9.99)
  a['price_states']={'breakout':dict(price=10,breakout_valid=True,status='突破后保持')}
  a['entry']['primary']={}
  self.c['day_low']=9.95
  a['operation_context']=operation(self.stock,a)
  return a
 def test_retest_both_lists(self):
  for holding in (True,False):
   self.stock.holding=holding;a=self.breakout();r=self.run_action(a)
   self.assertEqual(r['label'],'买入观察');self.assertIn('回踩承接',r['space_hint'])
   self.assertIn('上方空间待评估',entry_explanation(a));self.assertEqual(display_priority(a),(0,1))
 def test_follow_without_retest(self):
  self.c.update(low=10.03,open=10.04);self.m15['rising']=True
  r=self.run_action(self.breakout());self.assertEqual(r['label'],'买入观察');self.assertIn('突破跟随',r['space_hint'])
 def test_specific_reasons(self):
  self.stock.price=10.3
  self.assertEqual(self.run_action(self.breakout())['summary'],'偏离较大，等待整理')
  self.stock.price=10.05;self.m15['falling']=True
  self.assertIn('15分钟动能回落',self.run_action(self.breakout())['summary'])
  self.m15['falling']=False;self.signal['minute_resonance']['minute_resonance']['m5']['entry_evidence']['volume_ratio']=.4
  self.assertIn('量能不足',self.run_action(self.breakout())['summary'])
 def test_stale_breakout_no_prices(self):
  self.stock.updated_at='20260922093000';r=self.run_action(self.breakout())
  self.assertIn('待更新',r['summary']);self.assertNotIn('lower',r)
 def test_formal_buy_not_hidden(self):
  a=self.breakout();a['intraday']=dict(side='buy',triggered=True,lower=10,upper=10.2)
  a['operation_context']=operation(self.stock,a);r=self.run_action(a)
  self.assertEqual(r['label'],'买入');self.assertIn('买入参考',entry_explanation(a));self.assertEqual(display_priority(a),(0,0))
 def test_risks_stay_visible(self):
  for key in ('warning','support','sell'):
   a=self.breakout()
   if key=='warning':a['breakout_warning']=dict(label='突破回落观察',tone='neutral',summary='暂停追入')
   if key=='support':a['price_states']['add']=dict(status='15分钟确认跌破')
   if key=='sell':a['intraday']=dict(side='sell',triggered=True,lower=10,upper=10.1)
   a['operation_context']=operation(self.stock,a);r=self.run_action(a)
   self.assertNotEqual(r['label'],'买入观察')

if __name__=='__main__':unittest.main()
