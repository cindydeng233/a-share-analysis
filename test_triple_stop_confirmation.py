import unittest
from datetime import datetime
from triple_stop_confirmation import confirm,repair

def bar(t,c):return ['20261015'+t,13.6,c,max(13.6,c),min(13.4,c),100]
class Tests(unittest.TestCase):
 def test_repair_preserves_event_and_requires_followthrough(self):
  rows=[bar('1000',13.51),bar('1005',13.48),bar('1010',13.55),bar('1015',13.56),bar('1020',13.65)]
  e=confirm(rows,13.53,datetime(2026,10,15,10,21));e['reclaim_high']=13.6
  self.assertTrue(e['confirmed'])
  self.assertTrue(repair(e,13.53,13.65,True,e['exit_time']).startswith('破位后修复确认'))
  self.assertTrue(repair(e,13.53,13.54,True,e['exit_time']).startswith('保护位已收回'))
  self.assertTrue(repair(e,13.53,13.50,True,e['exit_time']).startswith('保护位仍失守'))
  self.assertEqual(repair(e,13.53,13.65,False,e['exit_time']),'修复数据待更新')
 def test_pair(self):
  r=confirm([bar('1000',13.51),bar('1005',13.48)],13.53,datetime(2026,10,15,10,6));self.assertTrue(r['confirmed']);self.assertEqual(r['exit_time'],'2026-10-15 10:05')
 def test_fast(self):self.assertTrue(confirm([bar('1005',13.32)],13.53,datetime(2026,10,15,10,6))['confirmed'])
 def test_buffer(self):self.assertFalse(confirm([bar('1000',13.52),bar('1005',13.51)],13.53,datetime(2026,10,15,10,6))['confirmed'])
 def test_unfinished(self):self.assertFalse(confirm([bar('1005',13.0)],13.53,datetime(2026,10,15,10,5))['available'])
 def test_gap(self):self.assertFalse(confirm([bar('0955',13.5),bar('1005',13.48)],13.53,datetime(2026,10,15,10,6))['confirmed'])
 def test_stale(self):self.assertFalse(confirm([bar('1005',13)],13.53,datetime(2026,10,15,11))['available'])
 def test_rebound(self):self.assertTrue(confirm([bar('1000',13.51),bar('1005',13.56)],13.53,datetime(2026,10,15,10,6))['recovered'])
 def test_after_entry(self):self.assertFalse(confirm([bar('1005',13)],13.53,datetime(2026,10,15,10,6),'2026-10-15T10:04:00','20261015')['available'])
 def test_no_prior_day(self):self.assertFalse(confirm([bar('1005',13)],13.53,datetime(2026,10,16,10,6))['available'])
if __name__=='__main__':unittest.main()
