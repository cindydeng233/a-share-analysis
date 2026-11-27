import unittest
from unittest.mock import patch
from swing_watch_view import buy_watch_reference,trend_cell
class BuyReferenceTests(unittest.TestCase):
 def setUp(self):
  self.a={'divergence_alert':{'side':'buy','strengthened':True,'kind':'日线底背离＋金叉加强'},'position_trend':{'state':'holding','asof':'20261022'},'reference_current_price':43.07,'levels':{'stop':36.65},'price_states':{'structural':{'price':42.6},'add':{'price':41.35},'reduce':{'price':44.19}}}
  p=patch('swing_watch_view.daily_basis_note',return_value='依据10月22日收盘数据');p.start();self.addCleanup(p.stop)
 def test_nearest_support_not_current_price(self):
  r=buy_watch_reference(self.a);self.assertIn('42.60附近',r[0]);self.assertNotIn('买入参考',r[0]);self.assertIn('买入观察',trend_cell(self.a))
 def test_broken_support_not_reused(self):
  self.a['price_states']['structural']['status']='跌破·待确认'
  self.assertIn('41.35附近',buy_watch_reference(self.a)[0])
 def test_stop_wins(self):
  self.a['reference_current_price']=36
  self.assertIn('暂停入场',buy_watch_reference(self.a)[0])
 def test_effective_break_wins(self):
  self.a['price_states']['structural']['status']='有效跌破'
  self.assertIn('暂停入场',buy_watch_reference(self.a)[0])
 def test_range_requires_absorption_and_fresh_price(self):
  self.a.update(display_quote_fresh=True,volume_action={'side':'buy','label':'承接改善｜买入观察','lower':43,'upper':43.1})
  self.assertIn('买入参考：43.00～43.10',buy_watch_reference(self.a)[0])
  self.a['display_cached']=True
  self.assertNotIn('买入参考',buy_watch_reference(self.a)[0])
 def test_departed_range_not_chased(self):
  self.a.update(display_quote_fresh=True,volume_action={'side':'buy','label':'回踩转强｜买点确认','lower':42,'upper':42.2})
  self.assertNotIn('买入参考',buy_watch_reference(self.a)[0])
 def test_no_support_no_invented_price(self):
  self.a['price_states']={}
  self.assertIn('待形成',buy_watch_reference(self.a)[0])
 def test_stale_daily_no_price(self):
  with patch('swing_watch_view.daily_basis_note',return_value='收盘数据待补齐'):
   self.assertEqual(buy_watch_reference(self.a)[0],'入场位置待更新')
 def test_weak_intraday_does_not_promote_buy(self):
  self.a.update(display_quote_fresh=True,volume_action={'tone':'down','label':'日内偏弱'})
  self.assertIn('等待止跌',buy_watch_reference(self.a)[0])
if __name__=='__main__':unittest.main()
