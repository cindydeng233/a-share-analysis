import unittest
from datetime import datetime,timedelta
from copy import deepcopy
from unittest.mock import patch
import core233_pullback as p
import core233 as c
class Pullback(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,9,24,10,31)
  dates=[];d=datetime(2026,9,23)
  while len(dates)<30:
   if d.weekday()<5:dates.append(d.strftime('%Y%m%d'))
   d-=timedelta(days=1)
  self.rows=[[d,10,10,10.05,9.95,100] for d in reversed(dates)]
  self.rows[-3][1:]=[10.1,11,11,10.05,200]
  self.rows[-2][1:]=[10.95,10.8,10.98,10.6,90]
  self.rows[-1][1:]=[10.8,10.75,10.9,10.6,70]
  self.pool={self.rows[-3][0]:dict(items={'600001':dict(hs=12,lbc=1,zbc=0,p=11000)})}
  self.shape=p.setup('600001',self.rows,self.pool)
  self.stock=dict(code='600001',bar_date='20260923',ma5=10.5,atr=.5,pressure=13,pullback=self.shape)
  self.q=dict(price=11.10,updated_at='20260924103100',change_pct=4,low=10.7)
  self.sector=dict(confirmed=True,change=1)
  self.m=dict(available=True,stamp='202609241030',close=11.10,open=10.99,volume_ratio=1.3,rising=True)
  self.base=dict(action='观察',core_status='待确认',price=11.10,reason='base')
 def run_rule(self):return p.apply(self.base,self.stock,self.sector,self.q,self.m,{},self.now)
 def test_verified_setup(self):
  self.assertTrue(self.shape['ready']);self.assertEqual(self.shape['shrink_pct'],35);self.assertEqual(self.shape['breakout'],10.98)
 def test_unverified_large_candle(self):
  self.assertTrue(p.setup('600001',self.rows,{})['pending'])
 def test_reject_bad_turnover_one_word_repeated_break(self):
  for change in ({'hs':4},{'lbc':3},{'zbc':2}):
   pool=deepcopy(self.pool);pool[self.rows[-3][0]]['items']['600001'].update(change)
   self.assertFalse(p.setup('600001',self.rows,pool)['matched'])
  self.rows[-3][1:5]=[11,11,11,11];self.assertFalse(p.setup('600001',self.rows,self.pool)['matched'])
 def test_confirmed_buy(self):self.assertEqual(self.run_rule()['action'],'买入')
 def test_old_pressure_only_observation(self):
  self.stock['pressure']=10.9;r=self.run_rule();self.assertEqual(r['action'],'买入观察');self.assertIn('待评估',r['buy_status'])
 def test_stale_offhours_sector_and_volume(self):
  self.q['updated_at']='20260924093000';self.assertEqual(self.run_rule()['action'],'观察')
  self.q['updated_at']='20260924103100';self.sector['confirmed']=False;self.assertEqual(self.run_rule()['action'],'观察')
  self.sector['confirmed']=True;self.m['volume_ratio']=.5;self.assertEqual(self.run_rule()['action'],'观察')
  self.m['volume_ratio']=1.3;self.now=datetime(2026,9,24,16);self.assertEqual(self.run_rule()['action'],'观察')
 def test_stop_and_overextended(self):
  self.q['price']=12;self.assertEqual(self.run_rule()['buy_status'],'不追高')
  self.q['price']=10;self.assertEqual(self.run_rule()['action'],'回踩失效')
 def test_support_loss_precedes_unconfirmed_sector(self):
  self.sector['confirmed']=False;self.m['close']=10.3;self.q['price']=10.3
  self.assertEqual(self.run_rule()['action'],'回踩失效')
 def test_retest_is_observation_only(self):
  self.q['price']=10.57;self.m.update(close=10.57,open=10.56,volume_ratio=.9)
  m5=dict(available=True,stamp='202609241030',low=10.53,open=10.54,close=10.57,previous_close=10.55,volume_ratio=.9)
  r=p.apply(self.base,self.stock,self.sector,self.q,self.m,m5,self.now)
  self.assertEqual(r['action'],'买入观察');self.assertEqual(r['buy_status'],'回踩承接')
 def test_snapshot_removes_stale_range(self):
  item=dict(self.run_rule(),code='600001',quote_at='20260924103100')
  with patch.object(c,'_state',dict(updated_at='2026-09-24T10:31:00',sectors=[dict(picks=[item])])):
   r=c.snapshot(datetime(2026,9,24,11))['sectors'][0]['picks'][0]
   self.assertEqual(r['action'],'观察');self.assertNotIn('buy_min',r)
if __name__=='__main__':unittest.main()

class LimitSource(unittest.TestCase):
 def test_mismatched_date_and_partial_pool_not_verified(self):
  import tempfile,io,json
  from pathlib import Path
  for payload in ({'data':{'qdate':20260922,'pool':[]}}, {'data':{'qdate':20260923,'tc':2,'pool':[{'c':'600001'}]}}, {'data':None}):
   with tempfile.TemporaryDirectory() as td,patch.object(p,'ROOT',Path(td)),patch.object(p,'_retry',{}),patch.object(p,'urlopen',return_value=io.BytesIO(json.dumps(payload).encode())):
    self.assertEqual(p.pools(['20260923']),{})
    self.assertEqual(list(Path(td).glob('*.json')),[])
 def test_valid_pool_cached_and_no_refetch(self):
  import tempfile,io,json
  from pathlib import Path
  payload={'data':{'qdate':20260923,'tc':1,'pool':[{'c':'600001','hs':12,'lbc':1,'zbc':0,'p':11000}]}}
  with tempfile.TemporaryDirectory() as td,patch.object(p,'ROOT',Path(td)),patch.object(p,'_retry',{}),patch.object(p,'urlopen',return_value=io.BytesIO(json.dumps(payload).encode())) as fetch:
   self.assertIn('600001',p.pools(['20260923'])['20260923']['items'])
   self.assertIn('20260923',p.pools(['20260923']));self.assertEqual(fetch.call_count,1)

class HistoricalFallback(unittest.TestCase):
 def test_timestamp_checked_fallback(self):
  import io,json
  from datetime import timezone
  stamp=int(datetime(2026,9,23,10,tzinfo=timezone(timedelta(hours=8))).timestamp())
  second={'data':{'page':{'total':1},'info':[dict(code='600001',first_limit_up_time=str(stamp),high_days='2天2板',turnover_rate=12,open_num=0,latest=11)]}}
  first={'data':{'qdate':20260924,'pool':[]}}
  with patch.object(p,'urlopen',side_effect=[io.BytesIO(json.dumps(first).encode()),io.BytesIO(json.dumps(second).encode())]):
   r=p.limit_source('20260923');self.assertEqual(r['items']['600001']['lbc'],2)
  with patch.object(p,'urlopen',side_effect=[io.BytesIO(json.dumps(first).encode()),io.BytesIO(json.dumps(second).encode())]):
   self.assertIsNone(p.limit_source('20260922'))
