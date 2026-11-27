import unittest
import tempfile
import uuid
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
import triple_volume_holdings as h
import triple_volume_holdings_view as v

NOW=datetime(2026,10,9,16)
PICK={'code':'600001','name':'<script>x</script>','signal_date':'20260928','signal_low':10}

def values(**kw):
    return dict(token=str(uuid.uuid4()),code='600001',signal_date='20260928',date='2026-09-29',price='11',qty='100',**kw)

class HoldingsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.patch=patch.object(h,'FILE',Path(self.temp.name)/'ledger.json'); self.patch.start()
    def tearDown(self):
        self.patch.stop();self.temp.cleanup()
    def add(self):
        h.transact('add',values(),pick=PICK,now=NOW)
        return h.snapshot()['lots'][0]
    def bars(self, lastclose=12):
        return [('20260928',10.1,12,10,11,100),('20260929',11,12,10.5,11.5,90),
                ('20260930',11.5,12,11,11.8,80),('20261008',11.8,13,11.5,12,70),
                ('20261009',12,13,min(9,lastclose),lastclose,60)]
    def test_empty(self):
        self.assertEqual(h.snapshot()['lots'],[])
        self.assertIn('triple-holdings',v.render())
    def test_idempotent_reload(self):
        form=values();h.transact('add',form,pick=PICK,now=NOW);h.transact('add',form,pick=PICK,now=NOW)
        self.assertEqual(len(h.snapshot()['lots']),1)
        self.assertEqual(h._read()['lots'][0]['qty'],100)
    def test_invalid_numbers(self):
        for x in ['nan','inf','0','-1']:
            for key in ['qty','price']:
                f=values();f[key]=x
                with self.assertRaises(ValueError): h.transact('add',f,pick=PICK,now=NOW)
        f=values();f['qty']='1.5'
        with self.assertRaises(ValueError):h.transact('add',f,pick=PICK,now=NOW)
    def test_dates(self):
        for day in ['2026-10-12','2026-10-10','2026-10-01','2026-09-28']:
            f=values();f['date']=day
            with self.assertRaises(ValueError):h.transact('add',f,pick=PICK,now=NOW)
    def test_partial_and_close(self):
        lot=self.add()
        f={'token':str(uuid.uuid4()),'id':lot['id'],'qty':'40','price':'12','date':'2026-09-30'}
        h.transact('sell',f,now=NOW);h.transact('sell',f,now=NOW)
        self.assertEqual(h.snapshot()['lots'][0]['qty'],60)
        f.update(token=str(uuid.uuid4()),qty='60',price='10',date='2026-10-09')
        h.transact('sell',f,now=NOW)
        got=h.snapshot()['lots'][0]
        self.assertTrue(got['closed']);self.assertEqual(sum(s['pnl'] for s in got['sales']),-20)
        self.assertIn('&lt;script&gt;',v.render());self.assertNotIn('<script>x',v.render())
    def test_sell_limits_t1(self):
        lot=self.add()
        for qty, day in [('101','2026-09-30'),('100','2026-09-29')]:
            with self.assertRaises(ValueError):h.transact('sell',dict(token=str(uuid.uuid4()),id=lot['id'],qty=qty,price='12',date=day),now=NOW)
    def test_off_list_tracks(self):
        lot=self.add()
        with patch('bottom_volume._closed_bars',return_value=self.bars()),patch('live_quotes.fetch_realtime_quotes',return_value={}),patch('concept_tags.fetch_concept_tags',return_value={}):
            h.refresh_once()
        self.assertTrue(h.snapshot()['lots'][0]['analysis'])
    def test_intraday_only_watch(self):
        lot=self.add()
        r=h.analyze_lot(lot,self.bars()[:-1],{'price':9,'updated_at':'20261009103000'},datetime(2026,10,9,10,30))
        self.assertEqual(r['status'],'跌破待确认')
        self.assertFalse(r['exit_date'])
    def test_minute_exit_sticky(self):
        lot=self.add();lot.update(stop=11.5,stop_basis='20261008 右侧突破日最低价')
        rows=[['202610091025',11.5,11.3,11.5,11.3,100]]
        now=datetime(2026,10,9,10,26)
        r=h.analyze_lot(lot,self.bars()[:-1],now=now,minute_rows=rows)
        self.assertEqual(r['exit_kind'],'快速破位')
        self.assertEqual(r['exit_stop'],11.5)
        h.merge_analysis(lot['id'],1,r)
        lot=h.snapshot()['lots'][0]
        r=h.analyze_lot(lot,self.bars()[:-1],dict(price=12,updated_at='20261009102600'),now)
        self.assertEqual(r['exit_time'],'2026-10-09 10:25')
        self.assertIn('清仓提醒',v.render({'lots':[dict(lot,analysis=r)]}))
    def test_today_ratchet_not_backdated(self):
        lot=self.add();lot.update(stop=11.5,stop_basis='20261009 更大量阳线低点')
        r=h.analyze_lot(lot,self.bars(),now=NOW,minute_rows=[['202610091500',11,11,11.5,10.8,100]])
        self.assertFalse(r['exit_date'])
    def test_close_exit_sticky(self):
        lot=self.add()
        r=h.analyze_lot(lot,self.bars(9),now=NOW)
        self.assertEqual(r['exit_date'],'20261009')
        h.merge_analysis(lot['id'],1,r)
        lot=h.snapshot()['lots'][0]
        self.assertEqual(h.analyze_lot(lot,self.bars(12),now=NOW)['exit_date'],'20261009')
        h.merge_analysis(lot['id'],1,h.analyze_lot(lot,[],now=NOW))
        self.assertEqual(h.snapshot()['lots'][0]['analysis']['exit_date'],'20261009')
    def test_monotonic_and_no_lookahead(self):
        lot=self.add();bars=self.bars()
        bars[2]=('20260930',11.5,13,11,12.5,200)
        r=h.analyze_lot(lot,bars,now=NOW)
        self.assertEqual(r['stop'],11)
        self.assertFalse(r['exit_date'])
        lot.update(stop=11,stop_basis=r['stop_basis'])
        self.assertEqual(h.analyze_lot(lot,self.bars(),now=NOW)['stop'],11.5)
        bars[-1]=('20261009',10.8,11,10,10.5,100)
        self.assertEqual(h.analyze_lot(lot,bars,now=NOW)['exit_date'],'20261009')
    def test_stale_and_adjustment(self):
        lot=self.add()
        r=h.analyze_lot(lot,self.bars()[:-1],now=NOW)
        self.assertEqual(r['status'],'数据待确认');self.assertEqual(r['stop'],10)
        b=self.bars();b[0]=('20260928',9.1,11,9,10,100)
        self.assertEqual(h.analyze_lot(lot,b,now=NOW)['status'],'数据待确认')
    def test_stale_quote_not_used(self):
        lot=self.add()
        r=h.analyze_lot(lot,self.bars(),{'price':1,'updated_at':'20261008103000'},NOW)
        self.assertEqual(r['price'],12)
    def test_concurrent_close_wins(self):
        lot=self.add();result=h.analyze_lot(lot,self.bars(),now=NOW)
        h.transact('sell',dict(token=str(uuid.uuid4()),id=lot['id'],qty='100',price='12',date='2026-10-09'),now=NOW)
        self.assertFalse(h.merge_analysis(lot['id'],1,result))
        self.assertTrue(h.snapshot()['lots'][0]['closed'])
    def test_corrupt_file_not_overwritten(self):
        h.FILE.write_text('{bad',encoding='utf8')
        with self.assertRaises(ValueError): self.add()
        self.assertEqual(h.FILE.read_text(),'{bad')

    def test_internal_daily_gap(self):
        lot=self.add()
        bars=self.bars();del bars[2]
        self.assertEqual(h.analyze_lot(lot,bars,now=NOW)['status'],'数据待确认')
    def test_http_lifecycle_separate_from_ordinary(self):
        import app
        import threading
        import json
        from urllib.request import urlopen,Request,build_opener,HTTPRedirectHandler
        from urllib.parse import urlencode
        from urllib.error import HTTPError
        class NoRedirect(HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):return None
        server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base='http://127.0.0.1:'+str(server.server_port)
        opener=build_opener(NoRedirect)
        def post(action,fields):
            try:
                opener.open(Request(base+'/api/triple-holdings/'+action,data=urlencode(fields).encode()),timeout=5)
            except HTTPError as e:
                self.assertEqual(e.code,303)
                self.assertEqual(e.headers['Location'],'/#triple-holdings')
        try:
            with patch.object(h,'candidate',return_value=PICK),patch.object(app,'load_stocks',side_effect=AssertionError('ordinary holdings accessed')):
                f=values();post('add',f);post('add',f)
                with urlopen(base+'/api/triple-holdings',timeout=5) as r:payload=json.load(r)
                self.assertEqual(len(payload['lots']),1)
                post('sell',dict(token=str(uuid.uuid4()),id=payload['lots'][0]['id'],date='2026-10-09',qty='100',price='12'))
                with urlopen(base+'/api/triple-holdings',timeout=5) as r:payload=json.load(r)
                self.assertTrue(payload['lots'][0]['closed'])
        finally:
            server.shutdown();server.server_close();thread.join(timeout=2)

if __name__=='__main__':unittest.main()
