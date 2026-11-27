import unittest
from unittest.mock import patch
from datetime import datetime
from swing_operation_plan import build,render

class PlanTests(unittest.TestCase):
 def state(self,**kw):
  return dict(dict(available=True,asof='20261109',stage='企稳确认',anchor={'low':10},trigger_confirm=12,exit_level=0),**kw)
 def action(self,**kw):
  return dict(dict(reference_current_price=10.5,display_quote_fresh=True,volume_action={}),**kw)
 def run_plan(self,s,a,holding=False):
  with patch('swing_operation_plan.evaluate',return_value=s):return build(a,datetime(2026,11,10,10),holding)
 def test_stable_alone_not_entry(self):
  r=self.run_plan(self.state(),self.action());self.assertEqual(r['rows'][0]['status'],'等待回踩承接');self.assertTrue(all(x['tone']!='up' for x in r['rows']))
 def test_absorption_range(self):
  r=self.run_plan(self.state(),self.action(volume_action=dict(side='buy',label='承接改善',lower=10.4,upper=10.6)))
  self.assertEqual(r['rows'][0]['tone'],'up');self.assertEqual(r['rows'][0]['reference'],'10.40～10.60')
 def test_stale_suppresses(self):
  r=self.run_plan(self.state(asof='20261106'),self.action());self.assertTrue(all(x['status']=='日线待更新' for x in r['rows']))
 def test_confirmed_exit_blocks_all(self):
  r=self.run_plan(self.state(exit_level=3),self.action(),True);self.assertEqual(r['exit'],'清仓提醒');self.assertTrue(all(x['tone']=='down' for x in r['rows']))
 def test_chase_and_retest(self):
  s=self.state(launch=dict(price=12,confirmed_price=12.1,protect=10))
  r=self.run_plan(s,self.action(reference_current_price=14));self.assertEqual(r['rows'][1]['status'],'偏离触发位｜不追高')
  r=self.run_plan(s,self.action(reference_current_price=12.05,volume_action=dict(side='buy',label='回踩守住',lower=12,upper=12.1)))
  self.assertEqual(r['rows'][2]['tone'],'neutral')
 def test_retest_requires_current_completed_bars_and_confirmed_volume(self):
  s=self.state(launch=dict(price=12,confirmed_price=12.1,protect=10))
  a=self.action(reference_current_price=12.05,volume_action=dict(side='buy',label='回踩转强｜买点确认',confirmed=True,lower=12,upper=12.1),
   rebound_minutes=dict(stamp='202611100955',recent_bars=[['202611100945',12,12.01,12.1,11.99,100],['202611100950',12,12.02,12.1,12,80],['202611100955',12,12.05,12.06,12,150]]))
  self.assertEqual(self.run_plan(s,a)['rows'][2]['status'],'回踩转强｜加仓观察')
  a['volume_action']['confirmed']=False
  self.assertEqual(self.run_plan(s,a)['rows'][2]['status'],'跌破已收回｜等待守住转强')
  a['volume_action']['confirmed']=True
  a['rebound_minutes']['stamp']='202611100950'
  self.assertNotEqual(self.run_plan(s,a)['rows'][2]['tone'],'up')
 def test_below_breakout_never_add_even_with_absorption(self):
  s=self.state(launch=dict(price=12,confirmed_price=12.1,protect=10))
  a=self.action(reference_current_price=11.99,volume_action=dict(side='buy',label='回踩转强',confirmed=True,lower=11.9,upper=12.1))
  r=self.run_plan(s,a,True)
  self.assertEqual(r['rows'][2]['status'],'原突破位失守｜暂停加仓')
  self.assertNotEqual(r['rows'][2]['tone'],'up')
  self.assertNotEqual(r['exit'],'清仓提醒')
  a['volume_action']['tone']='down'
  self.assertEqual(self.run_plan(s,a)['rows'][2]['status'],'原突破位失守｜暂停加仓')
 def test_price_touch_without_absorption(self):
  s=self.state(launch=dict(price=12,confirmed_price=12.1,protect=10))
  r=self.run_plan(s,self.action(reference_current_price=12));self.assertEqual(r['rows'][2]['tone'],'neutral')

if __name__=='__main__':unittest.main()
