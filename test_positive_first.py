import unittest
from unittest.mock import patch
from intraday_trading import display_priority
class PositiveFirstTests(unittest.TestCase):
 def action(self):
  return {'divergence_alert':{'side':'buy','strengthened':True},'position_trend':{'asof':'20261022'},'price':43.07,'levels':{'stop':36.65},'price_states':{'structural':{'price':42.6}},'volume_action':{'label':'暂无日内买卖信号','tone':'neutral'}}
 def test_daily_setup_first_even_without_intraday_signal(self):
  with patch('swing_watch_view.daily_basis_note',return_value='依据最新收盘'):
   a=self.action();buy={'volume_action':{'label':'买点确认','tone':'up','confirmed':True}}
   self.assertLess(display_priority(a),display_priority(buy))
 def test_risk_not_promoted(self):
  with patch('swing_watch_view.daily_basis_note',return_value='依据最新收盘'):
   for update in ({'label':'退出风险'},{'price':35},{'price_states':{'structural':{'price':42.6,'status':'有效跌破'}}}):
    a=self.action();a.update(update);self.assertGreaterEqual(display_priority(a)[0],0)
 def test_stale_daily_not_promoted(self):
  with patch('swing_watch_view.daily_basis_note',return_value='收盘数据待补齐'):
   self.assertGreaterEqual(display_priority(self.action())[0],0)
if __name__=='__main__':unittest.main()
