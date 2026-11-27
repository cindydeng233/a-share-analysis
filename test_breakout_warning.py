import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
from datetime import datetime
from types import SimpleNamespace
import strategy_store
from strategy_engine import VERSION
from breakout_warning import step,evaluate
from breakout_memory import operation
from strategy_views import entry_explanation

class Warnings(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.patch=patch.object(strategy_store,'DB_PATH',Path(self.tmp.name)/'test.db');self.patch.start()
  self.now=datetime(2026,9,22,10,6);self.stock=SimpleNamespace(code='600487',holding=False,price=9.94,updated_at='20260922100600')
  self.c=dict(stamp='202609221005',open=10.08,close=9.94,high=10.12,low=9.92,previous_close=10.08,minute_atr=.1)
  self.signal=dict(strategy_features=dict(version=VERSION,bar_date='20260921',atr=.2),minute_resonance={'minute_resonance':{'m5':dict(available=True,trade_context=self.c)}})
  self.a=dict(label='持有',entry={'primary':{'actionable':True},'choices':[]},price_states={'breakout':{'price':10,'status':'跌破·待确认'},'reduce':{'price':10,'status':''}})
 def tearDown(self):self.patch.stop();self.tmp.cleanup()
 def test_warning_not_buy_and_visible_price(self):
  self.a['breakout_warning']=evaluate(self.stock,self.signal,self.a,self.now)
  self.a['operation_context']=operation(self.stock,self.a)
  self.assertEqual(self.a['operation_context']['label'],'突破回落观察')
  self.assertIn('已跌回压力价及突破价，暂停追入</p>',entry_explanation(self.a))
  self.assertNotIn('lower',self.a['operation_context'])
 def test_no_crossing_no_warning_and_shallow_pullback_safe(self):
  c=dict(self.c,high=9.98,previous_close=9.97,open=9.98)
  self.assertIsNone(step({},10,.2,9.94,c)[1])
  self.assertIsNone(step({'crossed':True},10,.2,10.01,dict(self.c,close=10.01))[1])
 def test_live_drop_then_closed_warning_then_recovery(self):
  state,event=step({'crossed':True},10,.2,9.94,dict(self.c,close=10.08))
  self.assertEqual(event[0],'突破回落观察')
  state,event=step(state,10,.2,9.94,self.c);self.assertEqual(event[0],'突破回落预警')
  state,event=step(state,10,.2,10.05,self.c);self.assertEqual(event[0],'突破回落观察')
  c=dict(self.c,stamp='202609221010',open=9.96,close=10.05,high=10.06,low=9.95)
  state,event=step(state,10,.2,10.05,c);self.assertEqual(event[0],'收回观察')
  self.assertEqual(step(state,10,.2,10.05,c)[1][0],'收回观察')
 def test_stale_and_future_and_offhours(self):
  self.stock.updated_at='20260922093000';self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now),{})
  self.stock.updated_at='20260922100600';self.c['stamp']='202609221010';self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now),{})
  self.assertEqual(evaluate(self.stock,self.signal,self.a,datetime(2026,9,22,16)),{})
 def test_stronger_risk_and_sell_priority(self):
  self.a['breakout_warning']=evaluate(self.stock,self.signal,self.a,self.now)
  self.a['label']='退出风险';self.assertEqual(operation(self.stock,self.a)['label'],'停止入场')
  self.a['label']='持有';self.stock.holding=True;self.a['intraday']={'side':'sell','triggered':True}
  self.assertEqual(operation(self.stock,self.a)['label'],'日内减仓信号')
 def test_persistence_and_changed_anchor_isolation(self):
  self.stock.price=10.1;self.c.update(open=10.05,close=10.1,high=10.12,low=10.04)
  self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now),{})
  self.now=datetime(2026,9,22,10,11);self.stock.updated_at='20260922101100';self.stock.price=9.94
  self.c.update(stamp='202609221010',open=9.98,close=9.94,high=9.99,low=9.93,previous_close=9.99)
  self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now)['label'],'突破回落观察')
  self.a['price_states']={'breakout':{'price':11,'status':''}}
  self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now),{})
 def test_fifteen_failure_not_downgraded(self):
  self.a['price_states']={'breakout':{'price':10,'status':'突破失效'}}
  self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now),{})
  self.assertEqual(self.a['price_states']['breakout']['status'],'突破失效')

 def test_pressure_only_and_both_price_annotations(self):
  self.a['price_states']={'reduce':{'price':10,'status':''}}
  event=evaluate(self.stock,self.signal,self.a,self.now)
  self.assertEqual(event['label'],'压力位回落观察')
  self.assertIn('回落',self.a['price_states']['reduce']['status'])
 def test_same_bar_redrop_overrides_recovered(self):
  c=dict(self.c,stamp='202609221010',open=9.96,close=10.05,high=10.06,low=9.95)
  state,event=step({'crossed':True,'warned':True},10,.2,10.05,c)
  self.assertEqual(event[0],'收回观察')
  state,event=step(state,10,.2,9.94,c)
  self.assertEqual(event[0],'突破回落观察')
  self.assertTrue(state['warned'])
 def test_failed_pressure_blocks_actionable_buy(self):
  self.a['price_states']={'reduce':{'price':10,'status':'突破失效'}}
  self.assertEqual(operation(self.stock,self.a)['label'],'突破失败，暂停买入')
 def test_formal_sell_overrides_confirmed_breakout_failure(self):
  self.stock.holding=True
  self.a['price_states']['breakout']['status']='突破失效'
  self.a['intraday']={'side':'sell','triggered':True,'lower':9.90,'upper':10.02}
  context=operation(self.stock,self.a)
  self.assertEqual(context['label'],'日内减仓信号')
  self.assertEqual(context['lower'],9.90)

 def test_recovery_waits_beyond_one_five_minute_bar(self):
  c=dict(self.c,stamp='202609221010',open=9.96,close=10.05,high=10.06,low=9.95)
  state,event=step({'crossed':True,'warned':True},10,.2,10.05,c)
  c['stamp']='202609221015'
  state,event=step(state,10,.2,10.05,c)
  self.assertEqual(event[0],'收回观察')

 def test_recovered_hold_clears_old_warning_after_later_fifteen_close(self):
  evaluate(self.stock,self.signal,self.a,self.now)
  self.now=datetime(2026,9,22,10,11);self.stock.updated_at='20260922101100';self.stock.price=10.05
  self.c.update(stamp='202609221010',open=9.96,close=10.05,high=10.06,low=9.95)
  self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now)['label'],'收回观察')
  self.now=datetime(2026,9,22,10,16);self.stock.updated_at='20260922101600';self.c['stamp']='202609221015'
  self.signal['minute_resonance']['minute_resonance']['m15']=dict(available=True,last_stamp='202609221015',entry_evidence=dict(available=True,stamp='202609221015',close=10.05))
  for v in self.a['price_states'].values():v.update(status='突破后保持',breakout_valid=True)
  self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now),{})
  self.assertEqual(self.a['price_states']['breakout']['status'],'重新站稳')
