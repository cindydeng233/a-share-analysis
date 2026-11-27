import unittest,tempfile
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime,timedelta
from unittest.mock import patch
from copy import deepcopy
import breakout_memory as bm
from signal_rules import meaningful,upward
import price_states
import strategy_store
from strategy_engine import VERSION
from intraday_trading import evaluate
class Breakouts(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,9,22,10,1)
  self.stock=SimpleNamespace(code='600001',price=10.2,updated_at='20260922100100',holding=True)
  self.e=dict(available=True,stamp='202609221000',open=9.98,close=10.2,previous_close=9.9,volume_ratio=1.5)
  self.m=dict(available=True,last_stamp='202609221000',rising=True,entry_evidence=self.e)
  self.signal=dict(strategy_features=dict(version=VERSION,bar_date='20260921',atr=.2),minute_resonance={'minute_resonance':{'m15':self.m}})
  self.action=dict(label='持有',levels=dict(breakout=10,reduce=11,stop=9),entry={'primary':{}},intraday={})
  self.tmp=tempfile.TemporaryDirectory();self.patch=patch.object(strategy_store,'DB_PATH',Path(self.tmp.name)/'test.sqlite3');self.patch.start()
 def tearDown(self):self.patch.stop();self.tmp.cleanup()
 def state(self):
  raw=price_states.evaluate(self.stock,self.signal,self.action,self.now)
  return bm.apply(self.stock,self.signal,self.action,raw,self.now)
 def advance(self,close,price=None):
  self.now+=timedelta(minutes=15);stamp=(self.now-timedelta(minutes=1)).strftime('%Y%m%d%H%M')
  self.stock.updated_at=self.now.strftime('%Y%m%d%H%M%S');self.stock.price=price if price is not None else close
  self.e.update(stamp=stamp,close=close,open=close+.01,volume_ratio=.4);self.m.update(last_stamp=stamp,rising=False)
 def test_confirm_hold_retest_fail_and_no_auto_revival(self):
  self.assertEqual(self.state()['breakout']['status'],'15分钟有效突破')
  self.advance(10.15);r=self.state()['breakout'];self.assertEqual(r['status'],'突破后保持');self.assertTrue(r['breakout_valid'])
  self.advance(10.01);self.assertEqual(self.state()['breakout']['status'],'突破回踩观察')
  self.advance(9.9);self.assertEqual(self.state()['breakout']['status'],'突破失效')
  self.advance(10.2);self.assertFalse(self.state()['breakout']['breakout_valid'])
  self.e.update(open=10,volume_ratio=1.5);self.m['rising']=True;self.assertTrue(self.state()['breakout']['breakout_valid'])
 def test_live_drop_waits_for_close(self):
  self.state();self.advance(10.2,9.9)
  self.assertEqual(self.state()['breakout']['status'],'跌回突破位·待确认')
 def test_stale_no_protection_and_no_state_write(self):
  self.state();self.advance(10.15);self.stock.updated_at='20260922093000'
  self.assertNotIn('breakout_valid',self.state()['breakout'])
  self.stock.updated_at=self.now.strftime('%Y%m%d%H%M%S');self.assertEqual(self.state()['breakout']['status'],'突破后保持')
 def test_anchor_and_day_isolation(self):
  self.state();self.advance(10.2);self.action['levels']['breakout']=10.05
  self.assertNotIn('breakout_valid',self.state()['breakout'])
  self.action['levels']['breakout']=10;self.now+=timedelta(days=1);self.signal['strategy_features']['bar_date']='20260922'
  stamp=(self.now-timedelta(minutes=1)).strftime('%Y%m%d%H%M');self.e['stamp']=stamp;self.m['last_stamp']=stamp;self.stock.updated_at=self.now.strftime('%Y%m%d%H%M%S')
  self.assertNotIn('breakout_valid',self.state()['breakout'])
 def test_hard_risk_overrides(self):
  self.state();self.advance(10.15);self.action['label']='退出风险'
  self.assertTrue(self.state()['breakout']['breakout_valid'])
  self.assertEqual(bm.operation(self.stock,self.action)['label'],'退出风险')
 def test_operation_context_and_strong_sell(self):
  self.action['price_states']=self.state();self.action['intraday']={'side':'sell','triggered':False}
  self.assertEqual(bm.operation(self.stock,self.action)['label'],'突破后持有观察')
  self.stock.holding=False;self.assertEqual(bm.operation(self.stock,self.action)['label'],'突破后观察')
  self.stock.holding=True;self.action['intraday']['triggered']=True
  self.assertEqual(bm.operation(self.stock,self.action)['label'],'日内减仓信号')
 def test_tiny_candle_cannot_confirm(self):
  self.e['open']=10.19
  self.assertFalse(meaningful(10.19,10.2))
  self.assertNotIn('有效突破',self.state()['breakout']['status'])
 def test_replayed_older_bar_does_not_rollback(self):
  self.state();old=(deepcopy(self.e),deepcopy(self.m),self.now)
  self.advance(9.9);self.state()
  self.e.clear();self.e.update(old[0]);self.m['last_stamp']=old[1]['last_stamp'];self.m['rising']=True;self.now=old[2];self.stock.updated_at='20260922100100';self.stock.price=10.2
  self.assertEqual(self.state()['breakout']['status'],'突破失效')
 def test_previous_wuxi_micro_pullback_no_sell(self):
  c=dict(stamp='202609221005',open=167.19,close=167.17,high=167.44,low=166.92,previous_close=167.19,previous_low=166.86,ma5=167.432,ma20=167.477,vwap=167.03,support=0,pressure=168.19,day_low=165.76)
  signal={'minute_resonance':{'minute_resonance':{'m5':{'available':True,'falling':True,'trade_context':c},'m15':{'available':True,'falling':True,'last_stamp':'202609221000'}}}}
  stock=SimpleNamespace(price=167.2,updated_at='20260922100700')
  result=evaluate(stock,signal,{'label':'持有','levels':{'stop':148.19}},datetime(2026,9,22,10,7))
  self.assertFalse(result['triggered'])
if __name__=='__main__':unittest.main()
