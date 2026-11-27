import unittest
from unittest.mock import patch
import bottom_volume as b
class CausalTests(unittest.TestCase):
 def test_later_breakout_cannot_change_earlier_support(self):
  rows=[('0',10,11,9,10.5,100),('1',10.5,10.8,10.1,10.3,40),('2',10.3,10.8,10.1,10.6,40),('3',11.8,12.5,11.5,12,200)]
  with patch.object(b,'_is_shrink',return_value=True),patch.object(b,'_stabilized',return_value=True):
   first=b.pullback_confirmation(rows[:3],0,10,9,11)
   later=b.pullback_confirmation(rows,0,10,9,11)
  self.assertEqual(first,later);self.assertEqual(first,(True,'2',10,'1'))
 def test_next_day_required(self):
  rows=[('0',10,11,9,10.5,100),('1',10.5,10.8,10.1,10.3,40)]
  with patch.object(b,'_is_shrink',return_value=True),patch.object(b,'_stabilized',return_value=True):
   self.assertFalse(b.pullback_confirmation(rows,0,10,9,11)[0])
 def test_shrink_and_support_required(self):
  rows=[('0',10,11,9,10.5,100),('1',10.5,10.8,9.9,10.3,40),('2',10.3,10.8,10.1,10.6,40)]
  with patch.object(b,'_is_shrink',return_value=True),patch.object(b,'_stabilized',return_value=True):
   self.assertFalse(b.pullback_confirmation(rows,0,10,9,11)[0])
if __name__=='__main__':unittest.main()
