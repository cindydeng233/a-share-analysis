import unittest
import tempfile
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
import bottom_volume_resonance as r


class ResonanceTests(unittest.TestCase):
 def pick(self,**e):
  return dict(code='600001',latest_date='20261110',score=1,resonance_evidence=dict(dict(day='20261110',valid=True,version=2,pre_percentile=20,current_percentile=30,held=True),**e))
 def flow(self,**kw):
  return dict(dict(dates=['20261106','20261109','20261110'],net=100,days=2,latest_net=20),**kw)
 def test_tiers(self):
  for evidence,tier in [({'turned':True},0),({},1),({'turned':True,'extended':True,'rising':True},2)]:
   self.assertEqual(r.classify(self.pick(**evidence),self.flow(),'20261110')['resonance_tier'],tier)
 def test_low_position_and_unretested_are_not_main_recommendations(self):
  for values in [dict(pre_percentile=36),dict(current_percentile=67),dict(pre_percentile=None)]:
   self.assertIsNone(r.classify(self.pick(**values),self.flow(),'20261110'))
  p=r.classify(self.pick(held=False),self.flow(),'20261110')
  self.assertEqual(p['resonance_tier'],2);self.assertEqual(r.select([p]),[])
 def test_failure_overrides_funds_and_rank(self):
  p=r.classify(self.pick(turned=True),self.flow(),'20261110')
  p['trial_state']={'tone':'down','label':'有效跌破｜本次计划失效'}
  self.assertEqual(r.select([p]),[])
 def test_missing_outflow_or_stale_not_selected(self):
  for flow in [None,self.flow(latest_net=-1),self.flow(days=1),self.flow(net=-1),self.flow(dates=['20261109'])]:
   self.assertIsNone(r.classify(self.pick(),flow,'20261110'))
  self.assertIsNone(r.classify(self.pick(extended=True,rising=False),self.flow(),'20261110'))
  p=self.pick();p['resonance_evidence']['valid']=False
  self.assertIsNone(r.classify(p,self.flow(),'20261110'))
 def test_order_cap_dedup_no_filler(self):
  items=[dict(self.pick(),code=str(i),resonance_tier=i%3,score=i) for i in range(12)]
  selected=r.select(items+items+[{'code':'invalid','score':999}])
  self.assertEqual(len(selected),5)
  self.assertEqual([p['resonance_tier'] for p in selected],[0,0,0,0,1])
  self.assertEqual(len(r.select(items[:2])),2)
  self.assertEqual(r.select([]),[])
 def test_old_day_retained_with_explicit_label(self):
  with patch.object(r,'read',return_value={'day':'20261109','items':[dict(self.pick(),code='600001',resonance_tier=0)]}):
   self.assertTrue(r.display(datetime(2026,11,10,16))[0]['resonance_historical'])
   self.assertEqual(len(r.display(datetime(2026,11,10,10))),1)
 def test_turn_requires_shrink_hold_and_volume(self):
  bars=[(f'2026110{i}',10,10.3,10,10.2,100) for i in range(1,7)]
  bars += [('20261109',10.2,10.25,10,10.1,70),('20261110',10.1,10.5,10,10.4,150)]
  p=dict(signal_date='20261101',box_high=10,stop=9,signal_high=10.3,signal_close=10.2)
  self.assertTrue(r.evidence(p,bars)['turned'])
  self.assertFalse(r.evidence(p,bars[:-1]+[('20261110',10.1,10.5,10,10.4,90)])['turned'])
  self.assertFalse(r.evidence(p,bars[:-1]+[('20261110',10.1,10.5,9.8,9.9,150)])['valid'])
 def test_full_pool_verified_before_limit_and_frozen(self):
  candidates=[dict(self.pick(turned=i>=5),code=str(i),strategy='bottom_volume') for i in range(8)]
  round_=dict(day='20261110',phase='close',total=100,processed=100,failed=0,completed_at='done',items=candidates)
  with tempfile.TemporaryDirectory() as d,patch.object(r,'FILE',Path(d)/'state.json'),patch('bottom_volume_schedule.read',return_value={'rounds':{'x':round_}}),patch.object(r.engine,'expected_bar_date',return_value='20261110'),patch('capital_flow_board.days',return_value=self.flow()['dates']),patch('capital_flow_board.history',return_value=(self.flow(),'test')) as fetch:
   r.refresh()
   self.assertEqual(fetch.call_count,8)
   self.assertEqual([p['code'] for p in r.display()][:3],['5','6','7'])
   self.assertEqual(len(r.display()),5)
   r.refresh()
   self.assertEqual(fetch.call_count,8)

 def test_partial_scan_can_publish_and_failure_keeps_old(self):
  candidates=[dict(self.pick(turned=True),code='600001',strategy='bottom_volume')]
  partial=dict(day='20261110',phase='close',total=100,processed=10,failed=90,items=candidates)
  oldpick=dict(self.pick(),code='600002',latest_date='20261109',resonance_day='20261109',resonance_tier=1,resonance_label='old')
  oldpick['resonance_evidence']['day']='20261109'
  with tempfile.TemporaryDirectory() as d,patch.object(r,'FILE',Path(d)/'state.json'),patch('bottom_volume_schedule.read',return_value={'rounds':{'x':partial}}),patch.object(r.engine,'expected_bar_date',return_value='20261110'),patch('capital_flow_board.days',return_value=self.flow()['dates']),patch('capital_flow_board.history',return_value=(self.flow(),'test')),patch('bottom_volume_schedule.evaluate',side_effect=ValueError('missing')):
   r.write(dict(day='20261109',items=[oldpick]))
   r.refresh()
   picks=r.display()
   self.assertEqual([x['code'] for x in picks],['600001','600002'])
   self.assertFalse(picks[0]['resonance_historical'])
   self.assertTrue(picks[1]['resonance_historical'])

 def test_confirmed_invalid_removed_even_if_funds_missing(self):
  p=dict(self.pick(),resonance_day='20261109',resonance_tier=0)
  p['latest_date']='20261109'
  with tempfile.TemporaryDirectory() as d,patch.object(r,'FILE',Path(d)/'state.json'),patch('bottom_volume_schedule.read',return_value={}),patch.object(r.engine,'expected_bar_date',return_value='20261110'),patch('capital_flow_board.days',return_value=self.flow()['dates']),patch('bottom_volume_schedule.evaluate',return_value=None),patch('capital_flow_board.history') as fetch:
   r.write(dict(day='20261109',items=[p]));r.refresh()
   self.assertEqual(r.display(),[])
   fetch.assert_not_called()


if __name__=='__main__':unittest.main()
