import unittest
from datetime import datetime
from test_swing_stages import StageTests
from swing_stages import calculate
from rebound_state import evaluate
class ExitHistoryTests(unittest.TestCase):
 def test_old_exit_does_not_cover_new_structure(self):
  b=StageTests().rows();b[-1][2:]=[12,12.1,10,200]
  stop=calculate(b)['launch']['protect']
  b += [['20261026',11,stop-.5,11.1,stop-.6,200]]
  self.assertEqual(calculate(b)['exit_level'],3)
  b += [['20261027',9,9.1,9.2,8.9,100],['20261028',9.1,9.2,9.3,9,90],['20261029',9.2,9.3,9.4,9.1,80]]
  s=calculate(b);self.assertIsNotNone(s['last_exit']);self.assertEqual(s['exit_level'],0);self.assertNotEqual(s['stage'],'反弹结束')
 def test_prior_intraday_exit_archived_without_reviving_launch(self):
  a={'rebound_exit':{'stamp':'202610301005','reason':'5分钟有效跌破'},'position_trend':{'stages':{'available':True,'version':2,'lifecycle_revision':3,'asof':'20261030','launch':{'date':'20261023'},'observation_stage':'止跌观察','observation_tone':'neutral'}}}
  s=evaluate(a,datetime(2026,11,2,10));self.assertIsNone(s['launch']);self.assertEqual(s['stage'],'止跌观察');self.assertEqual(s['exit_level'],0)
if __name__=='__main__':unittest.main()
