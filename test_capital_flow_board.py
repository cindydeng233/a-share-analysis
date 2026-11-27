import unittest,tempfile,json
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
from dataclasses import asdict
import capital_flow_board as b
from capital_rank import CapitalFlow
from capital_flow_view import state,render
class FlowTests(unittest.TestCase):
 def row(self):return CapitalFlow(1,'600001','示例',10,1,-100,0,0,'',2,history_dates='20261008,20261009,20261012',history_source='东方财富',flow_version=2,current_net=10,current_ratio=1,current_at='2026-10-13 10:00:00')
 def test_signed_sum(self):
  r=b.summarize([('2026-10-08',-10),('20261009',20),('20261012',-30)],['20261008','20261009','20261012'],'outflow')
  self.assertEqual(r,{'net':-20,'days':2})
 def test_opposite_total_excluded(self):
  self.assertEqual(b.summarize([('a',-1),('b',10),('c',-1)],['a','b','c'],'outflow'),{})
 def test_missing_and_nan(self):
  self.assertIsNone(b.summarize([('a',1)],['a','b','c'],'inflow'))
  self.assertIsNone(b.summarize([('a','nan'),('b',1),('c',1)],['a','b','c'],'inflow'))
 def test_window_excludes_intraday(self):
  self.assertEqual(b.days(datetime(2026,10,13,10)),['20261008','20261009','20261012'])
 def test_labels(self):
  p=self.row();self.assertEqual(state(p,datetime(2026,10,13,10,5))[0],'历史流出，当日回流')
  p.current_net=-10;self.assertEqual(state(p,datetime(2026,10,13,10,5))[0],'流出延续')
  p.history_source='新浪';self.assertIn('待确认',state(p,datetime(2026,10,13,10,5))[0])
 def test_legacy_not_relabelled(self):
  p=self.row();p.flow_version=0;p.current_net=None
  h=render([],[p]);self.assertIn('待核验',h);self.assertNotIn('-0.00亿',h)
 def test_same_window_frozen(self):
  p=self.row()
  with tempfile.TemporaryDirectory() as t,patch.object(b,'ROOT',Path(t)),patch.object(b,'_cache',{}),patch.object(b,'days',return_value=p.history_dates.split(',')),patch.object(b,'get',side_effect=AssertionError('must not rebuild')),patch.object(b,'overlay',side_effect=lambda items:items):
   Path(t,'capital_signed_outflow.json').write_text(json.dumps({'dates':p.history_dates.split(','),'items':[asdict(p)]}),encoding='utf8')
   self.assertEqual(b.fetch(flow='outflow')[0].code,p.code)
 def test_valid_empty_not_filled(self):
  with tempfile.TemporaryDirectory() as t,patch.object(b,'ROOT',Path(t)),patch.object(b,'_cache',{}),patch.object(b,'days',return_value=['a','b','c']),patch.object(b,'get',side_effect=AssertionError('must not fill')),patch.object(b,'overlay',side_effect=lambda items:items):
   Path(t,'capital_signed_outflow.json').write_text(json.dumps({'dates':['a','b','c'],'items':[]}),encoding='utf8')
   self.assertEqual(b.fetch(flow='outflow'),[])
if __name__=='__main__':unittest.main()
