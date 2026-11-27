import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from datetime import datetime
import strategy_store
from strategy_engine import VERSION
from observation_rules import apply,transition
from strategy_views import entry_explanation

class ObservationTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.patch=patch.object(strategy_store,'DB_PATH',Path(self.tmp.name)/'state.db');self.patch.start()
  self.now=datetime(2026,9,22,10,31)
  self.stock=SimpleNamespace(code='001258',price=10.05,holding=True,updated_at='20260922103100')
  self.c=dict(stamp='202609221030',open=10,close=10.05,high=10.07,low=9.99,previous_close=10.01,minute_atr=.1)
  self.m15=dict(available=True,last_stamp='202609221030',rising=False,falling=False)
  self.signal=dict(stage_code=2,strategy_features=dict(version=VERSION,bar_date='20260921'),minute_resonance={'minute_resonance':{'m5':dict(available=True,trade_context=self.c,entry_evidence=dict(available=True,stamp='202609221030',volume_ratio=.9)),'m15':self.m15}})
 def tearDown(self):self.patch.stop();self.tmp.cleanup()
 def action(self):return dict(label='持有',levels=dict(stop=9.8,reduce=10.8),entry={'primary':dict(lower=10,upper=10.1,actionable=False),'choices':[]},intraday={},operation_context={})
 def run_action(self,a):apply(self.stock,self.signal,a,self.now);return a['operation_context']
 def test_buy_observation_between_position_and_trigger(self):
  a=self.action();r=self.run_action(a)
  self.assertEqual(r['label'],'买入观察');self.assertIn('买入参考：10.00～10.10',entry_explanation(a));self.assertFalse(a['entry']['primary']['actionable'])
 def test_space_and_falling_and_low_volume_hide_range(self):
  a=self.action();a['levels']['reduce']=10.2;r=self.run_action(a)
  self.assertEqual(r['label'],'买入观察');self.assertEqual(r['lower'],10);self.assertEqual(r['space_hint'],'空间偏小，谨慎观察');self.assertIn('空间偏小，谨慎观察',entry_explanation(a))
  self.m15['falling']=True;self.assertEqual(self.run_action(self.action())['label'],'等待止跌')
  self.m15['falling']=False;self.signal['minute_resonance']['minute_resonance']['m5']['entry_evidence']['volume_ratio']=.7
  self.assertEqual(self.run_action(self.action())['label'],'等待止跌')
 def test_formal_and_risk_not_delayed(self):
  a=self.action();a['entry']['primary']['actionable']=True;self.assertEqual(self.run_action(a),{})
  a=self.action();a['operation_context']=dict(label='退出风险',note='失效',tone='down')
  self.assertEqual(self.run_action(a)['label'],'退出风险')
 def test_sell_requires_rejection_and_two_bars_when_fifteen_rises(self):
  a=self.action();a['intraday']=dict(side='sell',lower=10,upper=10.1);a['operation_context']=dict(label='减仓观察')
  self.assertEqual(self.run_action(a)['label'],'压力附近观察')
  self.c.update(open=10.09,close=10.05,previous_close=10.08,high=10.1,low=10.04)
  self.m15['rising']=True
  a['operation_context']=dict(label='减仓观察');self.assertEqual(self.run_action(a)['label'],'压力附近观察')
  self.c.update(previous_open=10.12,previous_high=10.13,previous_low=10.07,previous_previous_close=10.1)
  a['operation_context']=dict(label='减仓观察');self.now=datetime(2026,9,22,10,36);self.c['stamp']='202609221035';self.stock.updated_at='20260922103600'
  self.assertEqual(self.run_action(a)['label'],'减仓观察')
 def test_stale_suppresses_observation(self):
  self.stock.updated_at='20260922093000';r=self.run_action(self.action());self.assertEqual(r['label'],'等待确认');self.assertNotIn('lower',r)
 def test_reverse_requires_distinct_adjacent_bars_and_reset(self):
  state,ok=transition({},'sell','202609221000');self.assertTrue(ok)
  state,ok=transition(state,'buy','202609221005');self.assertFalse(ok)
  state,ok=transition(state,'buy','202609221005');self.assertFalse(ok)
  state,ok=transition(state,'buy','202609221010');self.assertTrue(ok)
  state,ok=transition(state,'sell','202609221020');self.assertFalse(ok)
  state,ok=transition(state,'','202609221025');self.assertFalse(ok)
  state,ok=transition(state,'sell','202609221030');self.assertFalse(ok)
  state,ok=transition(state,'sell','202609221030',True);self.assertTrue(ok)
 def test_persistence_and_day_isolation(self):
  from observation_rules import remember
  self.assertTrue(remember('x','2026-09-22','sell','202609221000'))
  self.assertFalse(remember('x','2026-09-22','buy','202609221005'))
  self.assertFalse(remember('x','2026-09-22','buy','202609221005'))
  self.assertTrue(remember('x','2026-09-22','buy','202609221010'))
  self.assertTrue(remember('x','2026-09-23','sell','202609230935'))

 def test_real_display_waits_two_new_bars_after_sell(self):
  from observation_rules import remember
  remember(self.stock.code,'2026-09-22','sell','202609221025')
  first=self.run_action(self.action());self.assertEqual(first['label'],'方向待确认');self.assertNotIn('lower',first)
  self.assertEqual(self.run_action(self.action())['label'],'方向待确认')
  self.now=datetime(2026,9,22,10,36);self.stock.updated_at='20260922103600';self.c['stamp']='202609221035'
  self.signal['minute_resonance']['minute_resonance']['m5']['entry_evidence']['stamp']='202609221035'
  self.assertEqual(self.run_action(self.action())['label'],'买入观察')

 def test_weak_trend_does_not_hide_independent_buy_observation(self):
  from breakout_memory import operation
  a=self.action();a['label']='趋势转弱';a['entry']['primary']={'actionable':False,'lower':0,'upper':0}
  a['intraday']={'side':'risk','note':'日线减仓风险优先，暂停日内买点'}
  a['intraday_observation']={'side':'buy','lower':10,'upper':10.1,'triggered':True}
  a['operation_context']=operation(self.stock,a)
  r=self.run_action(a)
  self.assertEqual(r['label'],'买入观察')
  self.assertEqual(a['label'],'趋势转弱')
  self.assertFalse(a['entry']['primary']['actionable'])
  self.assertEqual(a['intraday']['side'],'risk')
 def test_weak_trend_does_not_hide_sell_observation(self):
  from breakout_memory import operation
  a=self.action();a['label']='趋势转弱'
  a['intraday']={'side':'risk','note':'日线减仓风险优先，暂停日内买点'}
  a['intraday_observation']={'side':'sell','lower':10,'upper':10.1}
  self.c.update(open=10.09,close=10.05,previous_close=10.08,high=10.1,low=10.04)
  a['operation_context']=operation(self.stock,a)
  self.assertEqual(self.run_action(a)['label'],'减仓观察')
 def test_actual_stop_risk_still_blocks_independent_candidate(self):
  from breakout_memory import operation
  a=self.action();a['intraday']={'side':'risk','note':'今日分钟线曾跌破失效位，暂停低吸'}
  a['intraday_observation']={'side':'buy','lower':10,'upper':10.1}
  a['operation_context']=operation(self.stock,a)
  self.assertEqual(self.run_action(a)['label'],'风险观察')
 def test_weak_trend_keeps_breakout_failure_warning(self):
  from breakout_memory import operation
  a=self.action();a['label']='趋势转弱';a['intraday']={'side':'risk','note':'日线减仓风险优先，暂停日内买点'}
  a['breakout_warning']={'label':'压力位回落观察','tone':'neutral','summary':'暂停追入'}
  a['operation_context']=operation(self.stock,a)
  self.assertEqual(self.run_action(a)['label'],'压力位回落观察')

 def test_overhead_target_required_even_without_ratio_gate(self):
  for pressure in (0,9.9,10.1):
   a=self.action();a['levels']['reduce']=pressure
   r=self.run_action(a)
   self.assertEqual(r['label'],'买点待确认');self.assertNotIn('lower',r)
 def test_weak_momentum_explained_before_space(self):
  a=self.action();a['levels']['reduce']=10.2;self.m15['falling']=True
  r=self.run_action(a);self.assertEqual(r['label'],'等待止跌');self.assertIn('15分钟',r['summary']);self.assertNotIn('lower',r)
 def test_low_ratio_does_not_upgrade_to_formal_entry(self):
  from intraday_trading import display_priority
  a=self.action();a['levels']['reduce']=10.11
  r=self.run_action(a);self.assertEqual(r['label'],'买入观察')
  self.assertFalse(a['entry']['primary']['actionable']);self.assertEqual(display_priority(a),(0,1))
 def test_sufficient_space_does_not_show_warning(self):
  a=self.action();r=self.run_action(a);self.assertEqual(r['space_hint'],'')
  self.assertNotIn('空间偏小，谨慎观察',entry_explanation(a))
