import unittest
from datetime import datetime
from types import SimpleNamespace
from daily_divergence import detect,evaluate,calculate
from intraday_trading import display_priority
from strategy_views import entry_explanation
class DivergenceTests(unittest.TestCase):
 def bars(self,sell=False):
  lows=[12,11,10,8,10,11,12,11,10,9,7,9,10]
  if sell:return [[f'202609{i+1:02}',20-v,20-v,21-v,19-v,100] for i,v in enumerate(lows)]
  return [[f'202609{i+1:02}',v+1,v+1,v+2,v,100] for i,v in enumerate(lows)]
 def event(self):
  dif=[0]*13;dif[3]=-3;dif[10]=-2
  return detect(self.bars(),dif)[0]
 def test_bottom_confirmation_not_backdated(self):
  e=self.event();self.assertEqual(e['side'],'buy');self.assertEqual(e['pivot_date'],'20260911');self.assertEqual(e['confirmed_date'],'20260913')
  self.assertEqual(detect(self.bars()[:-1],[0]*12),[])
 def test_top(self):
  dif=[0]*13;dif[3]=3;dif[10]=2
  self.assertEqual(detect(self.bars(True),dif)[0]['side'],'sell')
 def test_invalidated_and_expired(self):
  b=self.bars();dif=[0]*13;dif[3]=-3;dif[10]=-2
  self.assertEqual(detect(b+[['20260914',7,7,8,6,100]],dif+[0]),[])
  self.assertEqual(detect(b+[[f'202609{i}',15,15,16,14,100] for i in range(14,20)],dif+[0]*6),[])
 def test_no_divergence_and_insufficient_history(self):
  self.assertEqual(detect(self.bars(),[0]*13),[])
  self.assertFalse(calculate(self.bars(),datetime(2026,9,24))['available'])
 def test_live_invalidation_and_stale(self):
  event=self.event();signal={'daily_divergence':dict(version=3,available=True,asof='20260923',events=[event])}
  stock=SimpleNamespace(price=10,updated_at='20260924100000');now=datetime(2026,9,24,10)
  self.assertEqual(evaluate(stock,signal,{},now)['label'],'底背离预警')
  stock.price=6;self.assertEqual(evaluate(stock,signal,{},now),{})
  stock.price=10;stock.updated_at='20260924093000';self.assertEqual(evaluate(stock,signal,{},now),{})
 def test_sort_and_risk_still_visible(self):
  a={'entry':{'primary':{},'choices':[]},'operation_context':{'label':'退出风险','tone':'down','summary':'已触及失效价'},'divergence_alert':dict(self.event(),label='强买入信号',kind='日线底背离',tone='up',note='测试形态')}
  page=entry_explanation(a)
  self.assertLess(page.index('强买入信号'),page.index('>退出风险'))
  self.assertIn('已触及失效价',page);self.assertEqual(display_priority(a),(-1,0,1))
  a['divergence_alert']['side']='sell';self.assertEqual(display_priority(a),(-1,1,1))
  self.assertLess(display_priority(a),display_priority({'entry':{'primary':{'actionable':True}}}))

 def test_cross_must_follow_confirmation_and_can_revoke(self):
  from daily_divergence import strengthen
  event=dict(side='buy',confirmed_date='20260913')
  bars=[[f'202609{i}'] for i in range(12,17)]
  r=strengthen([event],bars,[0,1,2,3,4],[.5]*5)[0]
  self.assertFalse(r['strengthened'])
  r=strengthen([event],bars,[-1,-1,1,2,3],[0]*5)[0]
  self.assertTrue(r['strengthened']);self.assertEqual(r['cross_date'],'20260914')
  r=strengthen([event],bars,[-1,-1,1,2,-1],[0]*5)[0]
  self.assertFalse(r['strengthened'])
  event['side']='sell'
  r=strengthen([event],bars,[1,1,-1,-2,-3],[0]*5)[0]
  self.assertTrue(r['strengthened']);self.assertEqual(r['cross_kind'],'死叉')
 def test_strengthened_render_and_same_color_priority(self):
  e=dict(self.event(),strengthened=True,cross_kind='金叉',cross_date='20260915')
  signal={'daily_divergence':dict(version=3,available=True,asof='20260923',events=[e])}
  stock=SimpleNamespace(price=10,updated_at='20260924100000')
  r=evaluate(stock,signal,{},datetime(2026,9,24,10))
  self.assertEqual(r['label'],'强买入信号');self.assertIn('金叉加强',r['kind'])
  a={'entry':{'primary':{},'choices':[]},'divergence_alert':r}
  self.assertIn('金叉 20260915',entry_explanation(a))
  self.assertLess(display_priority(a),display_priority({'divergence_alert':{'side':'buy'}}))

 def test_cross_during_right_confirmation_window(self):
  from daily_divergence import strengthen
  event=dict(side='buy',pivot_date='20261103',confirmed_date='20261105')
  bars=[['20261103'],['20261104'],['20261105'],['20261106']]
  e=strengthen([event],bars,[-1,1,2,3],[0]*4)[0]
  self.assertTrue(e['strengthened'])
  self.assertEqual(e['cross_date'],'20261104')
  self.assertEqual(e['signal_date'],'20261105')
  self.assertFalse(strengthen([event],bars,[-1,1,2,-1],[0]*4)[0]['strengthened'])
