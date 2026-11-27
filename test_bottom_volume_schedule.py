import unittest,tempfile
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
import bottom_volume_schedule as s
from trial_signals import SLOTS5
class Tests(unittest.TestCase):
 def test_retry_failed_close_next_morning(self):
  r=dict(total=100,processed=100,failed=90,attempts=1,completed_at='2026-10-15T15:12:00')
  state={'rounds':{'20261015-close':r}}
  self.assertEqual(s.due(datetime(2026,10,16,11),state),('20261015','close'))
  self.assertIsNone(s.due(datetime(2026,10,15,15,20),state))
  r['attempts']=12
  self.assertIsNone(s.due(datetime(2026,10,16,11),state))
 def test_partial_round_not_published(self):
  r=dict(day='20261015',phase='close',total=100,processed=100,failed=6,items=[])
  self.assertEqual(s.formal_round({'rounds':{'x':r}})[0],{})
 def test_stale_primary_uses_whole_backup(self):
  from datetime import timedelta
  rows=[[(datetime(2026,7,1)+timedelta(days=i)).strftime('%Y%m%d'),10,10,11,9,100] for i in range(70)]
  rows[-1][0]='20261015'
  with patch.object(s.bv,'_fetch',return_value=[]),patch('swing_points._fetch_baidu',return_value=rows):
   self.assertEqual(s.daily_rows('600001','20261015'),rows)
 def test_formal_list_ignores_newer_noon(self):
  old=dict(day='20261012',phase='close',total=100,processed=100,failed=0,items=[{'code':'600001'}])
  noon=dict(day='20261013',phase='noon',total=100,processed=100,failed=0,items=[{'code':'600002','signal_date':'20261013'}])
  state={'latest':'20261013-noon','rounds':{'20261012-close':old,'20261013-noon':noon}}
  self.assertEqual(s.formal_round(state)[0],old)
  self.assertEqual(s.noon_reminders(state,'20261013')['items'][0]['code'],'600002')
  state['rounds']['20261013-close']=dict(noon,phase='close',failed=99)
  self.assertEqual(s.formal_round(state),(old,True))
  state['rounds']['20261013-close']=dict(noon,phase='close',items=[])
  self.assertEqual(s.formal_round(state)[0]['items'],[])
 def test_recovered_daily_survives_failed_close(self):
  recovered=dict(day='20261012',phase='daily_recovery',items=[{'code':'603170'}])
  state={'daily_recovery':recovered,'rounds':{'20261013-close':dict(day='20261013',phase='close',total=100,processed=100,failed=90,items=[])}}
  self.assertEqual(s.formal_round(state),(recovered,True))
  state['rounds']['20261014-close']=dict(day='20261014',phase='close',total=100,processed=100,failed=0,items=[{'code':'600001'}])
  self.assertEqual(s.formal_round(state)[0]['items'],[{'code':'600001'}])
 def test_schedule(self):
  self.assertIsNone(s.due(datetime(2026,10,12,11,34),{}))
  self.assertIsNone(s.due(datetime(2026,10,12,11,35),{}))
  self.assertEqual(s.due(datetime(2026,10,12,15,10),{}),('20261012','close'))
  self.assertIsNone(s.due(datetime(2026,10,11,16),{}))
  self.assertIsNone(s.due(datetime(2026,10,12,16),{'rounds':{'20261012-close':{'mode':'daily_pullback_v2','total':100,'processed':100,'failed':0}}}))
 def test_complete_morning(self):
  rows=[['20261012'+hm,10,10,11,9,100] for hm in SLOTS5]
  self.assertEqual(s.morning(rows,'20261012')[-1],2400)
  self.assertIsNone(s.morning(rows[1:],'20261012'))
 def test_full_scan_keeps_failures_distinct(self):
  with tempfile.TemporaryDirectory() as tmp,patch.object(s,'FILE',Path(tmp)/'rounds.json'),patch.object(s,'_state',{'rounds':{}}),patch('opportunity_service.universe',return_value=[{'code':str(i)} for i in range(200)]),patch.object(s,'evaluate',side_effect=lambda x,*args: (_ for _ in ()).throw(ValueError('missing')) if x['code']=='5' else None):
   s.run_round('20261012','noon');r=s.read()['rounds']['20261012-noon']
   self.assertEqual(r['processed'],200);self.assertEqual(r['failed'],1);self.assertEqual(r['items'],[])
 def test_current_not_historical(self):
  from datetime import datetime
  stamp=datetime.now().strftime('%Y%m%d%H%M%S')
  p=dict(stop=10,support=11,trigger=12,buy_state='历史突破')
  self.assertIn('回落',s.current_state(p,{'price':10.5,'updated_at':stamp})['current_status'])
  self.assertIn('待量价确认',s.current_state(p,{'price':12.5,'updated_at':stamp})['current_status'])
 def test_noon_volume_basis(self):
  from datetime import timedelta
  import bottom_volume as bv
  days=[];d=datetime(2026,6,1)
  while d<datetime(2026,10,12):
   if s.engine.is_trading_day(d):days.append(d.strftime('%Y%m%d'))
   d+=timedelta(days=1)
  daily=[[day,12,12,12.2,11.8,2400] if i<len(days)-21 else [day,10,10,10.2,9.8,2400] for i,day in enumerate(days)]
  minutes=[]
  for day in days[-5:]+['20261012']:
   for hm in SLOTS5:
    if hm<='1130':minutes.append([day+hm,10 if day!='20261012' else 10.1,10 if day!='20261012' else 10.5,10.2 if day!='20261012' else 10.6,9.8 if day!='20261012' else 10.1,100 if day!='20261012' else 350])
  with patch.object(bv,'_fetch',return_value=daily),patch('intraday_points._fetch_bars',return_value=minutes):
   item=s.evaluate({'code':'600001','name':'test'},'20261012','noon')
   self.assertEqual(item['volume_ratio'],3.5)
   self.assertEqual(item['round_phase'],'noon')
   self.assertIn('上午均量',item['volume_basis'])
 def test_close_rejects_old_daily(self):
  with patch.object(s,'daily_rows',return_value=[['20261009',10,10,11,9,100]]):
   with self.assertRaises(ValueError):s.evaluate({'code':'600001'},'20261012','close')

 def test_buy_before_weakness_does_not_trigger_reduce(self):
  import triple_volume_holdings as h
  lot=dict(date='20261012',signal_date='20260928',signal_low=10,initial_stop=10,stop=10,stop_basis='signal',analysis={})
  bars=[('20260928',11,12,10,11.5,100),('20260929',11,12,10,11.5,90),('20260930',11,12,10,11.5,80),('20261008',11,12,10,11,70),('20261009',11,12,10,10.8,60)]
  # Add older bars so the two-MA check is available; neither weak close is after entry.
  bars=[('20260924',11,12,10,11.5,100)]+bars
  result=h.analyze_lot(lot,bars,now=datetime(2026,10,12,12))
  self.assertEqual(result['status'],'持有跟踪')

if __name__=='__main__':unittest.main()
