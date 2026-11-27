import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from datetime import datetime
import strategy_store
from strategy_engine import VERSION
from early_t import evaluate,transition
from strategy_views import entry_explanation

class EarlyTTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.patch=patch.object(strategy_store,'DB_PATH',Path(self.tmp.name)/'test.db');self.patch.start()
  self.now=datetime(2026,9,23,9,46);self.stock=SimpleNamespace(code='600001',holding=True,price=10.1,updated_at='20260923094600')
  self.c=dict(stamp='202609230945',open=10,close=10.1,high=10.15,low=9.98,previous_low=9.95,previous_high=10.3,vwap=10.02,previous_vwap=10,opening_high=10.4,opening_low=9.7)
  self.m5=dict(available=True,rising=True,falling=False,trade_context=self.c,entry_evidence=dict(available=True,stamp='202609230945',volume_ratio=1.3))
  self.m15=dict(available=True,rising=True,falling=False,last_stamp='202609230945')
  self.signal=dict(strategy_features=dict(version=VERSION,bar_date='20260922'),minute_resonance={'minute_resonance':{'m5':self.m5,'m15':self.m15}})
  self.a=dict(label='趋势转弱',levels=dict(stop=9,reduce=10.5,add=9.6),entry={'primary':{'actionable':False},'choices':[]},operation_context={})
 def tearDown(self):self.patch.stop();self.tmp.cleanup()
 def test_positive_independent_of_trend(self):
  r=evaluate(self.stock,self.signal,self.a,self.now);self.assertEqual(r['direction'],'positive');self.assertFalse(self.a['entry']['primary']['actionable'])
 def test_reverse(self):
  self.stock.price=10.15;self.c.update(open=10.25,close=10.15,high=10.28,vwap=10.22,previous_vwap=10.25)
  self.m5.update(rising=False,falling=True);self.m15.update(rising=False,falling=True)
  self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now)['direction'],'reverse')
 def test_strong_then_risk_pauses(self):
  self.stock.price=10.45;self.c.update(close=10.44,high=10.46)
  self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now)['direction'],'strong')
  self.a['breakout_warning']={'label':'突破回落观察'}
  self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now)['direction'],'wait')
 def test_no_space(self):
  self.a['levels']['reduce']=10.15
  self.assertIn('不足1%',evaluate(self.stock,self.signal,self.a,self.now)['reason'])
 def test_stale_before_open_and_nonholding(self):
  self.assertEqual(evaluate(self.stock,self.signal,self.a,datetime(2026,9,23,9,40))['phase'],'等待首轮数据')
  self.stock.updated_at='20260923093000';self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now)['phase'],'数据待更新')
  self.stock.holding=False;self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now),{})
 def test_lunch_and_future_bars(self):
  self.assertEqual(evaluate(self.stock,self.signal,self.a,datetime(2026,9,23,12)),{})
  self.c['stamp']='202609230950';self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now)['direction'],'wait')
 def test_no_duplicate_bar_reversal(self):
  s,d,_=transition({},'positive','202609230945')
  s,d,_=transition(s,'reverse','202609230950');self.assertEqual(d,'wait')
  s,d,_=transition(s,'reverse','202609230950');self.assertEqual(d,'wait')
  s,d,_=transition(s,'reverse','202609230955');self.assertEqual(d,'reverse')
  _,d,_=transition(s,'positive','202609230950');self.assertEqual(d,'wait')
 def test_missing_opening_and_sell_protection(self):
  self.c['opening_high']=0;self.assertEqual(evaluate(self.stock,self.signal,self.a,self.now)['phase'],'依据不足')
  self.c['opening_high']=10.4;self.a['operation_context']={'label':'日内减仓信号','tone':'down','lower':10,'upper':10.2}
  self.a['early_t']=evaluate(self.stock,self.signal,self.a,self.now)
  page=entry_explanation(self.a);self.assertIn('日内减仓信号',page);self.assertIn('10.00～10.20',page);self.assertEqual(self.a['early_t']['direction'],'wait')
 def test_buy_observation_keeps_price(self):
  self.a['operation_context']={'label':'买入观察','tone':'neutral','lower':10,'upper':10.2}
  self.a['early_t']=evaluate(self.stock,self.signal,self.a,self.now)
  page=entry_explanation(self.a);self.assertIn('正T优先',page);self.assertIn('买入参考：10.00～10.20',page)

 def test_specific_waiting_reasons(self):
  cases=[('flat',lambda:self.c.update(previous_vwap=self.c['vwap']),'均价线走平'),
         ('volume',lambda:self.m5['entry_evidence'].update(volume_ratio=.5),'量比不足0.8'),
         ('conflict',lambda:self.m15.update(rising=False,falling=True),'方向相反'),
         ('low',lambda:self.c.update(low=9.90),'低点仍在降低'),
         ('candle',lambda:self.c.update(open=10.1),'未收阳'),
         ('vwap',lambda:self.c.update(previous_vwap=10.03),'均价线仍向下')]
  from copy import deepcopy
  original_c=deepcopy(self.c);original5=deepcopy(self.m5);original15=deepcopy(self.m15)
  for name,mutate,expected in cases:
   with self.subTest(name=name):
    self.c.clear();self.c.update(original_c)
    self.m5.clear();self.m5.update(deepcopy(original5));self.m5['trade_context']=self.c
    self.m15.clear();self.m15.update(original15)
    mutate();r=evaluate(self.stock,self.signal,self.a,self.now)
    self.assertEqual(r['direction'],'wait');self.assertIn(expected,r['reason'])
    self.a['early_t']=r
    self.assertIn(expected,entry_explanation(self.a))
 def test_waiting_detail_lists_additional_failures(self):
  self.m15.update(rising=False,falling=True)
  self.m5['entry_evidence']['volume_ratio']=.5
  r=evaluate(self.stock,self.signal,self.a,self.now)
  self.assertIn('方向相反',r['reason']);self.assertIn('量比不足0.8',r['note'])
