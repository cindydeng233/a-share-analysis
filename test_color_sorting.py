import unittest
from intraday_trading import display_priority as rank
from strategy_views import entry_explanation
class ColorSorting(unittest.TestCase):
 def test_volume_no_signal_last_even_with_divergence(self):
  def row(label,tone='neutral',confirmed=False):return {'volume_action':dict(label=label,tone=tone,confirmed=confirmed)}
  no=row('暂无日内买卖信号');no['divergence_alert']={'side':'buy','strengthened':True}
  ordered=[row('回踩转强｜买点确认','up',True),row('承接改善｜买入观察','up'),row('支撑失守｜减仓确认','down',True),row('冲高回落｜减仓观察','down'),row('缩量回落｜止跌未确认（延迟参考）'),row('分钟线待更新'),no]
  self.assertEqual(sorted(reversed(ordered),key=rank),ordered)
  self.assertEqual(rank(no),rank(row('暂无日内买卖信号（延迟参考）')))
 def action(self,label):return {'operation_context':{'label':label,'tone':'neutral','lower':10,'upper':11},'entry':{'primary':{},'choices':[]}}
 def test_color_and_strength_order(self):
  a=[self.action(x) for x in ['买入','买入观察','日内减仓信号','减仓观察']]
  red={'price':11,'price_states':{'reduce':{'price':10}}}
  green={'price':9,'price_states':{'stop':{'price':10}}}
  self.assertEqual([rank(x) for x in [a[0],a[1],red,a[2],a[3],green,{}]],[(0,0),(0,1),(0,2),(1,0),(1,1),(1,2),(2,0)])
 def test_red_wins_simultaneous_green(self):
  a=self.action('日内减仓信号');a.update(price=11,price_states={'reduce':{'price':10},'stop':{'price':12}})
  self.assertEqual(rank(a),(0,2))
 def test_trends_and_stale_hidden_candidate_do_not_promote(self):
  a={'position_trend':{'tone':'up'},'short_trend':{'tone':'up'},'early_t':{'tone':'up'}}
  self.assertEqual(rank(a),(2,0))
  a['operation_context']={'label':'暂缓买入'};a['entry']={'primary':{'actionable':True,'lower':10,'upper':11}}
  self.assertEqual(rank(a),(2,0))
 def test_stable_equal_priority(self):
  a=[('z',self.action('买入观察')),('a',self.action('买入观察')),('b',{})]
  self.assertEqual([x[0] for x in sorted(a,key=lambda x:rank(x[1]))],['z','a','b'])
 def test_structural_support_and_color_text(self):
  self.assertEqual(rank({'price':9,'levels':{'add':10}}),(1,2))
  page=entry_explanation(self.action('买入观察'))
  self.assertIn("status-up'>买入</span><span class='status-neutral'>观察",page)
  self.assertIn('买入参考：10.00～11.00',page)
