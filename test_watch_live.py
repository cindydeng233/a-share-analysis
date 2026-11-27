import unittest,time
from unittest.mock import patch
from datetime import datetime
import page_runtime as page
import watch_live as live
class LiveTests(unittest.TestCase):
 def test_old_cached_page_attaches_cells(self):
  html="<head></head><tr><td><input class='select-stock' value='600001'></td><td><div class='stock-explanation'><div class='operation-compact'>old</div></div></td></tr>"
  with patch.multiple(page,_page=html,_stamp='2026-10-22 14:00:00',_running=True):
   result=page.get(lambda: self.fail('must not render synchronously'))
  self.assertIn("data-live-operation='600001'",result)
 def test_error_cannot_reuse_old_signal(self):
  with patch.object(live,'start'),patch.object(live,'_state',{'600001':{'error':'TimeoutError','quote':{'price':10}}}):
   row=live.snapshot()['rows']['600001']
  self.assertEqual(row['label'],'分钟数据连接失败')
  self.assertFalse(row['confirmed'])
 def test_m15_failure_keeps_m5(self):
  with patch.object(live,'_fetch_bars',side_effect=[[['202610210935',10,10,10,10,100]],TimeoutError()]),patch.object(live,'_macd_frame',return_value={}),patch.object(live,'context_from_bars',return_value={}),patch.object(live,'minute_evidence',return_value={}):
   frames=live.fetch_signal('600001')['minute_resonance']['minute_resonance']
  self.assertIn('trade_context',frames['m5'])
  self.assertFalse(frames['m15']['available'])
 def test_m5_empty_is_failure(self):
  with patch.object(live,'_fetch_bars',return_value=[]):
   with self.assertRaises(ValueError):live.fetch_signal('600001')
if __name__=='__main__':unittest.main()
