import unittest
from datetime import datetime,timedelta
from swing_stages import calculate
class StageTests(unittest.TestCase):
 def rows(self):
  return [[(datetime(2026,7,1)+timedelta(days=i)).strftime('%Y%m%d'),10,10,10.2,9.8,100] for i in range(40)]
 def test_unclosed_bar_does_not_change_result(self):
  rows=self.rows();now=datetime(2026,11,2,10)
  self.assertEqual(calculate(rows,now),calculate(rows+[['20261102',10,100,101,9,9999]],now))
 def test_no_volume_does_not_confirm_launch(self):
  rows=self.rows();rows[-1][2:]=[12,12.1,10,100]
  self.assertNotEqual(calculate(rows)['stage'],'反弹启动')
 def test_breakout_can_skip_stabilization(self):
  rows=self.rows();rows[-1][2:]=[12,12.1,10,200]
  self.assertEqual(calculate(rows)['stage'],'反弹启动')
 def test_fixed_anchor_and_failure(self):
  rows=self.rows();rows[-3]=[rows[-3][0],9.7,10,10.1,9.5,100]
  r=calculate(rows);self.assertEqual(r['anchor']['low'],9.5)
  rows[-1]=[rows[-1][0],9.4,9,9.5,8.9,200]
  self.assertEqual(calculate(rows)['stage'],'企稳失效')
 def test_insufficient_data(self):self.assertFalse(calculate(self.rows()[:10])['available'])
 def test_uptrend_requires_higher_pullback_and_volume(self):
  b=self.rows()
  for k,(c,v) in enumerate([(12,200),(13,100),(12.5,90),(11.8,70),(12.4,80),(12.8,90),(14,220)]):
   b.append([(datetime(2026,8,10)+timedelta(days=k)).strftime('%Y%m%d'),c-.1,c,c+.1,c-.2,v])
  b[-7][4]=10
  self.assertEqual(calculate(b)['stage'],'上升趋势确认')
  self.assertTrue(calculate(b)['uptrend'])
  b[-1][5]=90
  self.assertNotEqual(calculate(b)['stage'],'上升趋势确认')
if __name__=='__main__':unittest.main()
