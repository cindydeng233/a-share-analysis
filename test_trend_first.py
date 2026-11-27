import unittest
from unittest.mock import patch
from intraday_trading import display_priority as rank
class TrendFirstTests(unittest.TestCase):
 def action(self,stage='反弹启动'):
  return {'position_trend':{'stages':{'available':True,'stage':stage,'tone':'up','asof':'20261030'}},'volume_action':{'label':'冲高乏力｜回落预警','tone':'neutral'}}
 def test_red_stages_before_intraday(self):
  with patch('swing_watch_view.daily_basis_note',return_value='依据最新收盘'):
   for label in ['反弹启动','企稳确认','波段转强']:
    self.assertLess(rank(self.action(label)),rank({'volume_action':{'label':'买点确认','tone':'up','confirmed':True}}))
 def test_risk_suppresses_red_rank(self):
  with patch('swing_watch_view.daily_basis_note',return_value='依据最新收盘'):
   for change in [{'label':'退出风险'},{'price_states':{'structural':{'status':'有效跌破'}}}]:
    a=self.action();a.update(change);self.assertGreaterEqual(rank(a)[0],0)
 def test_stale_not_promoted(self):
  with patch('swing_watch_view.daily_basis_note',return_value='待补齐'):
   self.assertGreaterEqual(rank(self.action())[0],0)
 def test_stable_order(self):
  with patch('swing_watch_view.daily_basis_note',return_value='依据最新收盘'):
   rows=[('b',self.action()),('a',self.action())]
   self.assertEqual(sorted(rows,key=lambda r:rank(r[1])),rows)
if __name__=='__main__':unittest.main()
