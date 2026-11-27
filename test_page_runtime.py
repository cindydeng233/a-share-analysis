import unittest
from datetime import datetime
from page_runtime import session_safe
class Tests(unittest.TestCase):
 def test_yesterday_hidden_during_trading(self):
  p="<div class='operation-compact' title='x'><p>休市参考</p><p>等待下一交易时段</p></div>"
  h=session_safe(p,'2026-10-21 15:18:07',datetime(2026,10,22,10))
  self.assertIn('盘中数据同步中',h);self.assertNotIn('休市参考',h)
 def test_old_buy_hidden(self):
  p="<div class='operation-compact'><p>买点确认</p></div>"
  self.assertNotIn('买点确认',session_safe(p,'2026-10-22 09:30:00',datetime(2026,10,22,10)))
 def test_current_and_closed_retained(self):
  p="<div class='operation-compact'><p>上攻增强</p></div>"
  self.assertEqual(session_safe(p,'2026-10-22 09:59:00',datetime(2026,10,22,10)),p)
  self.assertEqual(session_safe(p,'2026-10-21 15:18:00',datetime(2026,10,22,16)),p)
if __name__=='__main__':unittest.main()
