import unittest
from types import SimpleNamespace
from datetime import datetime
from copy import deepcopy
import early_warning as w
from strategy_engine import VERSION
from strategy_views import entry_explanation
class Preview(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,9,22,9,36)
  self.stock=SimpleNamespace(price=10.04,updated_at='20260922093600')
  self.e=dict(available=True,stamp='202609220935',open=9.95,close=10.04,low=9.94,high=10.06,day_low=9.94,volume_ratio=1.3)
  self.m=dict(rising=True,entry_evidence=self.e)
  self.f=dict(version=VERSION,bar_date='20260921',contract=True,trend='上升')
  self.signal=dict(stage_code=2,position_trend=dict(version=1,available=True,asof="20260921",state="holding"),strategy_features=self.f,minute_resonance={'minute_resonance':{'m5':self.m}})
  self.a=dict(label='持有',levels=dict(stop=9.5,reduce=12,breakout=10,entry_max=10.1),entry={'primary':{'actionable':False}},intraday={})
 def run_rule(self):return w.evaluate(self.stock,self.signal,self.a,self.now)
 def test_first_bar_warns_without_15m(self):
  r=self.run_rule();self.assertTrue(r['active']);self.assertEqual(r['label'],'买入预警');self.assertNotIn('actionable',r)
 def test_not_before_936(self):
  self.now=self.now.replace(minute=35);self.assertFalse(self.run_rule()['active'])
 def test_next_bar_must_requalify(self):
  self.now=self.now.replace(minute=41);self.stock.updated_at='20260922094100'
  self.assertFalse(self.run_rule()['active'])
  self.e['stamp']='202609220940';self.assertTrue(self.run_rule()['active'])
  self.e['close']=9.99;self.assertFalse(self.run_rule()['active'])
 def test_risk_filters(self):
  for kind in ['weekly','stop','quote','daily','volume','space','chase','lunch','risk']:
   self.setUp()
   if kind=='weekly':self.signal['position_trend']['state']='repair'
   if kind=='stop':self.e['day_low']=9.4
   if kind=='quote':self.stock.updated_at='20260922093000'
   if kind=='daily':self.f['bar_date']='20260918'
   if kind=='volume':self.e['volume_ratio']=1.1
   if kind=='space':self.a['levels']['reduce']=10.2
   if kind=='chase':self.stock.price=10.5
   if kind=='lunch':self.now=self.now.replace(hour=12)
   if kind=='risk':self.a['label']='回避'
   with self.subTest(kind=kind):self.assertFalse(self.run_rule()['active'])
 def test_confirmed_has_priority(self):
  self.a['entry']['primary']['actionable']=True;self.assertFalse(self.run_rule()['active'])
 def test_pressure_rejection_sell_preview(self):
  self.a['levels']['reduce']=10.1;self.e.update(high=10.15,open=10.12,close=10.04);self.m.update(rising=False,falling=True)
  self.assertEqual(self.run_rule()['label'],'卖出预警')
 def test_render_distinct_and_existing_confirmed(self):
  self.a['early_warning']=self.run_rule();s=entry_explanation(self.a);self.assertIn('买入预警',__import__('re').sub('<[^>]+>','',s));self.assertIn('10.00～10.10',s)
  self.a['entry']['primary']['actionable']=True;s=entry_explanation(self.a);self.assertIn('>买入</p>',s);self.assertNotIn('>买入预警</p>',s)
 def test_daily_support_pullback(self):
  self.f['contract']=False;self.a['levels']['add']=10
  self.e.update(open=9.97,low=9.96,high=10.05,close=10.04)
  self.assertEqual(self.run_rule().get('kind'),'pullback')
 def test_left_support_recovery(self):
  self.f.update(contract=False,shrink=True,pullback_structure={'version':4,'source':'确认前低','price':10})
  self.e.update(open=9.97,low=9.96,high=10.05,close=10.04)
  self.assertEqual(self.run_rule().get('kind'),'left')
if __name__=='__main__':unittest.main()
