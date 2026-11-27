import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
from datetime import datetime
from rebound_state import evaluate,attach
from swing_stages import calculate
from test_swing_stages import StageTests
class ReboundTests(unittest.TestCase):
 def action(self):
  return {'position_trend':{'stages':{'version':2,'available':True,'asof':'20261030','stage':'反弹延续','tone':'up','operation':'持有观察','exit_level':0,'launch':{'date':'20261023','price':28.15,'protect':26,'protect_known':'20261030'}}},'reference_current_price':27.31,'display_quote_fresh':True,'rebound_minutes':{'recent_bars':[['202611021000',26,25.95,26,25.9,10],['202611021005',25.95,25.90,26,25.8,10]]}}
 def test_pullback_not_start(self):
  a=self.action();a['rebound_minutes']={}
  s=evaluate(a,datetime(2026,11,2,10,6));self.assertEqual(s['stage'],'启动后回落');self.assertEqual(s['exit_level'],1)
 def test_two_bar_exit_and_latch(self):
  a=self.action();now=datetime(2026,11,2,10,6)
  self.assertEqual(evaluate(a,now)['exit_level'],3)
  with tempfile.TemporaryDirectory() as folder,patch('rebound_state.FILE',Path(folder)/'exits.json'):
   attach(a,'002747',now);a['reference_current_price']=30;a['rebound_minutes']={}
   self.assertEqual(evaluate(a,now)['exit_level'],3)
 def test_stale_and_nonconsecutive_cannot_confirm(self):
  a=self.action();now=datetime(2026,11,2,10,6)
  a['display_quote_fresh']=False;self.assertEqual(evaluate(a,now)['exit_level'],0)
  a['display_quote_fresh']=True;a['rebound_minutes']['recent_bars'][0][0]='202611020955'
  self.assertLess(evaluate(a,now)['exit_level'],3)
 def test_protection_not_retroactive(self):
  a=self.action();a['position_trend']['stages']['launch']['protect_known']='20261102'
  self.assertLess(evaluate(a,datetime(2026,11,2,10,6))['exit_level'],3)
 def test_daily_exit_keeps_history(self):
  rows=StageTests().rows();rows[-1][2:]=[12,12.1,10,200]
  first=calculate(rows);stop=first['launch']['protect']
  rows.append(['20261029',11,stop-.5,11.1,stop-.6,200])
  r=calculate(rows);self.assertEqual(r['operation'],'清仓提醒');self.assertIsNotNone(r['last_exit'])
 def test_cost_does_not_affect_decision(self):
  a=self.action();b=self.action();a['cost']=50;b['cost']=10
  self.assertEqual(evaluate(a,datetime(2026,11,2,10,6)),evaluate(b,datetime(2026,11,2,10,6)))
if __name__=='__main__':unittest.main()
