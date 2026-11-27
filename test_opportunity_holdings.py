import unittest,tempfile,uuid,json
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
import opportunity_holdings as h
import opportunity_holdings_view as v
NOW=datetime(2026,10,12,10)
PICK=dict(code='600001',name='<test>',strategy='setup',signal_date='20261009',close=11,stop=10,support=10.5,trigger=11.5,pressure=12)
def form(**kw):
 d=dict(token=str(uuid.uuid4()),code='600001',strategy='setup',signal_date='20261009',date='2026-10-12',qty='100',price='11');d.update(kw);return d
class Tests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.p=patch.object(h,'FILE',Path(self.temp.name)/'holdings.json');self.p.start()
 def tearDown(self):self.p.stop();self.temp.cleanup()
 def add(self):
  h.transact('add',form(),PICK,NOW);return h.snapshot()['lots'][0]
 def test_empty(self):self.assertEqual(h.snapshot()['lots'],[]);self.assertIn('opportunity-holdings',v.render())
 def test_strategy_frozen_and_reload(self):
  lot=self.add();self.assertEqual(lot['strategy'],'setup');self.assertEqual(h._read()['lots'][0]['stop'],10)
  self.assertIn('&lt;test&gt;',v.render());self.assertNotIn('<test>',v.render())
 def test_separate_strategy_lots(self):
  self.add();h.transact('add',form(strategy='reversal'),dict(PICK,strategy='reversal'),NOW)
  self.assertEqual(len(h.snapshot()['lots']),2)
 def test_duplicate_request(self):
  f=form();h.transact('add',f,PICK,NOW);h.transact('add',f,PICK,NOW);self.assertEqual(len(h.snapshot()['lots']),1)
 def test_validation(self):
  for change in [dict(price='nan'),dict(qty='inf'),dict(qty='1.5'),dict(date='2026-10-13'),dict(strategy='bottom_volume')]:
   with self.assertRaises(ValueError):h.transact('add',form(**change),PICK,NOW)
 def test_minute_exit_rebound(self):
  lot=self.add();bars=[('20261009',10,12,9.8,11,100)]
  r=h.analyze_lot(lot,bars,now=datetime(2026,10,13,10,6),minute_rows=[])
  # Complete daily history through the preceding session.
  bars.append(('20261012',11,12,10.5,11.5,100))
  r=h.analyze_lot(lot,bars,now=datetime(2026,10,13,10,6),minute_rows=[['202610131005',10,9.8,10,9.8,100]])
  self.assertEqual(r['exit_kind'],'快速破位')
  h.merge_analysis(lot['id'],1,r)
  lot=h.snapshot()['lots'][0]
  r=h.analyze_lot(lot,bars,quote={'price':12,'updated_at':'20261013100600'},now=datetime(2026,10,13,10,6))
  self.assertEqual(r['exit_time'],'2026-10-13 10:05')
  self.assertIn('清仓提醒',v.render({'lots':[dict(lot,analysis=r)]}))
 def test_candidate_server_selection(self):
  with patch('opportunity_service.snapshot',return_value={'picks':[dict(PICK,bar_date='20261009')]}):
   self.assertEqual(h.candidate('600001','20261009','setup')['stop'],10)
   with self.assertRaises(ValueError):h.candidate('600001','20261009','reversal')
 def test_partial_close_and_race(self):
  lot=self.add();sale=dict(token=str(uuid.uuid4()),id=lot['id'],date='2026-10-13',qty='40',price='12')
  h.transact('sell',sale,now=datetime(2026,10,13,16));self.assertEqual(h.snapshot()['lots'][0]['qty'],60)
  self.assertFalse(h.merge_analysis(lot['id'],1,{}))
  sale.update(token=str(uuid.uuid4()),qty='60');h.transact('sell',sale,now=datetime(2026,10,13,16))
  self.assertTrue(h.snapshot()['lots'][0]['closed'])
 def test_t1(self):
  lot=self.add()
  with self.assertRaises(ValueError):h.transact('sell',dict(token=str(uuid.uuid4()),id=lot['id'],date='2026-10-12',qty='100',price='12'),now=NOW)
 def test_intraday_watch_and_close_exit(self):
  lot=self.add();bars=[('20261009',10,12,9.8,11,100)]
  a=h.analyze_lot(lot,bars,dict(price=9,updated_at='20261012100000'),NOW)
  self.assertEqual(a['status'],'跌破待确认');self.assertEqual(a['stop'],10)
  bars.append(('20261012',11,11.5,9,9.5,150))
  a=h.analyze_lot(lot,bars,now=datetime(2026,10,12,16));self.assertEqual(a['exit_date'],'20261012')
  h.merge_analysis(lot['id'],1,a);h.merge_analysis(lot['id'],1,h.analyze_lot(lot,[],now=NOW))
  self.assertEqual(h.snapshot()['lots'][0]['analysis']['exit_date'],'20261012')
 def test_adjustment_and_missing_pause(self):
  lot=self.add();bars=[('20261009',10,12,9,10,100)]
  self.assertEqual(h.analyze_lot(lot,bars,now=NOW)['status'],'数据待确认')
 def test_removed_pick_still_tracks(self):
  lot=self.add()
  with patch('bottom_volume._closed_bars',return_value=[('20261009',10,12,9,11,100)]),patch('live_quotes.fetch_realtime_quotes',return_value={}),patch('concept_tags.fetch_concept_tags',return_value={}):h.refresh_once()
  self.assertTrue(h.snapshot()['lots'][0]['analysis'])
 def test_form_routes(self):
  s=v.add_form(dict(PICK,bar_date='20261009'));self.assertIn('/api/opportunity-holdings/add',s);self.assertIn("name='strategy' value='setup'",s)
 def test_http_save_and_archive(self):
  import app,threading
  from urllib.request import urlopen,Request,build_opener,HTTPRedirectHandler
  from urllib.parse import urlencode
  from urllib.error import HTTPError
  class NoRedirect(HTTPRedirectHandler):
   def redirect_request(self,*args,**kwargs):return None
  server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
  worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
  base='http://127.0.0.1:'+str(server.server_port);opener=build_opener(NoRedirect)
  def post(action,fields):
   try:opener.open(Request(base+'/api/opportunity-holdings/'+action,data=urlencode(fields).encode()),timeout=5)
   except HTTPError as exc:
    self.assertEqual(exc.code,303);self.assertEqual(exc.headers['Location'],'/#opportunity-holdings')
  try:
   with patch.object(h,'candidate',return_value=PICK),patch.object(h,'now_local',return_value=datetime(2026,10,13,16)),patch.object(app,'load_stocks',side_effect=AssertionError('ordinary ledger accessed')):
    post('add',form())
    with urlopen(base+'/api/opportunity-holdings',timeout=5) as r:lot=json.load(r)['lots'][0]
    post('sell',dict(token=str(uuid.uuid4()),id=lot['id'],date='2026-10-13',price='12',qty='100'))
    with urlopen(base+'/api/opportunity-holdings',timeout=5) as r:self.assertTrue(json.load(r)['lots'][0]['closed'])
  finally:server.shutdown();server.server_close();worker.join(timeout=2)

class RecordingDates(Tests):
 def test_same_day_actual_trade(self):
  h.transact('add',form(date='2026-10-09'),PICK,NOW)
  lot=h.snapshot()['lots'][0]
  self.assertEqual(lot['date'],'20261009')
  self.assertIn('同日',lot['entry_timing'])
 def test_earlier_actual_trade(self):
  h.transact('add',form(date='2026-10-08'),PICK,NOW)
  lot=h.snapshot()['lots'][0]
  self.assertEqual(lot['date'],'20261008')
  self.assertEqual(lot['tracking_start'],'20261009')
  bars=[('20261008',9,10,8,9,100),('20261009',10,12,9.8,11,100)]
  result=h.analyze_lot(lot,bars,now=NOW)
  self.assertEqual(result['exit_date'],'')
if __name__=='__main__':unittest.main()
