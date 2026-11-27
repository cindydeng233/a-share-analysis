import unittest,tempfile
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
import display_last_good as d
class Tests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.p=patch.object(d,'FILE',Path(self.tmp.name)/'cache.json');self.p.start();self.addCleanup(self.p.stop)
  self.q=patch.object(d,'_state',None);self.q.start();self.addCleanup(self.q.stop)
 def test_close_retains_and_reopen_rejects(self):
  good={'status':'买入观察','price':10,'reason':'承接确认'}
  d.preserve('a',good,datetime(2026,10,13,14,55))
  bad={'status':'数据待确认','reason':'日线缺口'}
  r=d.preserve('a',bad,datetime(2026,10,13,15,30))
  self.assertTrue(r['display_cached']);self.assertEqual(r['price'],10)
  self.assertIn('2026-10-13T14:55',r['reason'])
  self.assertEqual(d.preserve('a',bad,datetime(2026,10,14,9,30)),bad)
 def test_missing_without_cache_not_fabricated(self):
  bad={'status':'数据待确认'}
  self.assertEqual(d.preserve('new',bad,datetime(2026,10,13,16)),bad)
 def test_complete_close_replaces(self):
  d.preserve('a',{'status':'买入观察'},datetime(2026,10,13,14,55))
  good={'status':'退出条件触发','reason':'收盘失效'}
  self.assertEqual(d.preserve('a',good,datetime(2026,10,13,16)),good)
  self.assertEqual(d.preserve('a',{'status':'数据不足'},datetime(2026,10,13,17))['status'],'退出条件触发')
 def test_restart_preserves_timestamp(self):
  d.preserve('a',{'status':'持有跟踪'},datetime(2026,10,13,14,55));d._state=None
  self.assertEqual(d.preserve('a',{'status':'数据不足'},datetime(2026,10,13,16))['display_asof'],'2026-10-13T14:55:00')
if __name__=='__main__':unittest.main()
