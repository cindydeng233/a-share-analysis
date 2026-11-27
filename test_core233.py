import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
import core233 as c

class Rules(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,9,21,10,31)
        self.p={'code':'002281','name':'测试','bar_date':'20260918','price':10.1,'ma5':9.8,'breakout':10,'atr':.5,'stop':9.8,'pressure':12}
        self.q={'price':10.1,'updated_at':'20260921103100','change_pct':4}
        self.sector={'confirmed':True,'change':1,'reason':'方向确认'}
        self.minute={'available':True,'stamp':'202609211030','close':10.12,'open':10,'volume_ratio':1.5,'rising':True}
    def decide(self):return c.decide(self.p,self.sector,self.q,self.minute,self.now)
    def test_buy_requires_all_confirmations(self):self.assertEqual(self.decide()['action'],'买入')
    def test_auction_never_buys(self):
        self.now=self.now.replace(hour=9,minute=26);self.assertEqual(self.decide()['action'],'观察')
    def test_lunch_close_weekend_never_buy(self):
        for dt in (datetime(2026,9,21,12),datetime(2026,9,21,15,5),datetime(2026,9,20,10,31)):
            self.now=dt;self.assertEqual(self.decide()['action'],'观察')
    def test_stale_quote(self):
        self.q['updated_at']='20260921100000';self.assertEqual(self.decide()['action'],'观察')
    def test_stale_daily(self):
        self.p['bar_date']='20260917';self.assertEqual(self.decide()['action'],'观察')
    def test_weak_sector_revokes_buy(self):
        self.sector['confirmed']=False;self.assertEqual(self.decide()['action'],'观察')
    def test_missing_minute(self):
        self.minute={};self.assertEqual(self.decide()['action'],'观察')
    def test_stale_completed_minute(self):
        self.minute['stamp']='202609211015';self.assertEqual(self.decide()['action'],'观察')
    def test_insufficient_volume(self):
        self.minute['volume_ratio']=1.1;self.assertEqual(self.decide()['action'],'观察')
    def test_core_does_not_mean_buy(self):
        self.q['price']=10.6;r=self.decide();self.assertEqual(r['core_status'],'核心条件满足');self.assertEqual(r['action'],'观察')
    def test_pressure_below_price_no_buy(self):
        self.p['pressure']=10;self.assertEqual(self.decide()['action'],'观察')
    def test_no_history_sector_not_confirmed(self):
        b={'members':[{'changePct':2,'turnoverYuan':100}]*10,'change':2,'complete':True,'source_stale':False,'quote_at':'2026-09-21T10:31:00'}
        self.assertFalse(c.sector_decision(b,{},self.now)['confirmed'])
    def test_sector_needs_distinct_observations(self):
        b={'members':[{'changePct':2,'turnoverYuan':100}]*10,'change':2,'complete':True,'source_stale':False,'quote_at':'2026-09-21T10:31:00'}
        history={f'2026-09-{d}T10:31':{'amount':500} for d in (16,17,18)}
        for m in range(25,31):history[f'2026-09-21T10:{m}']={'change':2,'breadth':90,'stamp':'same'}
        b['activity']={'available':True,'ratio':2}
        self.assertFalse(c.sector_decision(b,history,self.now)['confirmed'])
        for m in range(25,31):history[f'2026-09-21T10:{m}']['stamp']=f'2026-09-21T10:{m}:00'
        self.assertTrue(c.sector_decision(b,history,self.now)['confirmed'])
        b['source_stale']=True;self.assertFalse(c.sector_decision(b,history,self.now)['confirmed'])
    def test_partial_membership_not_confirmed(self):
        b={'members':[{'changePct':2}],'complete':False,'source_stale':False,'quote_at':'2026-09-21T10:31:00'}
        self.assertFalse(c.sector_decision(b,{},self.now)['confirmed'])
    def test_checkpoint_on_time_late_and_restart(self):
        checks,due=c.checkpoint_plan(datetime(2026,9,21,10,30,6),{})
        self.assertIn('2026-09-21 10:30',due);self.assertEqual(checks['2026-09-21 09:25']['status'],'错过该时点')
        checks,due=c.checkpoint_plan(datetime(2026,9,21,10,34),{})
        self.assertFalse(due);self.assertEqual(checks['2026-09-21 10:30']['status'],'错过该时点')
        saved={'2026-09-21 10:30':{'status':'已检查','label':'10:30'}}
        checks,_=c.checkpoint_plan(datetime(2026,9,21,11),saved);self.assertEqual(checks['2026-09-21 10:30']['status'],'已检查')
    def test_checkpoint_does_not_carry_across_days(self):
        checks,_=c.checkpoint_plan(datetime(2026,9,22,9),{'2026-09-21 10:30':{'status':'已检查'}})
        self.assertEqual(checks['2026-09-22 10:30']['status'],'等待检查')
    def test_served_snapshot_revokes_cached_buy(self):
        p=self.decide()
        with patch.object(c,'_state',{'updated_at':'2026-09-21T10:31:00','sectors':[{'status':'方向确认','confirmed':True,'picks':[p]}]}):
            r=c.snapshot(datetime(2026,9,21,10,40));self.assertEqual(r['sectors'][0]['picks'][0]['action'],'观察')
    def test_sector_members_dedup_and_st_exclusion(self):
        payload={'data':{'items':[{'code':'002281.SZ','name':'光迅科技','price':10}]*2+[{'code':'000001.SZ','name':'ST测试','price':2}], 'itemsMeta':{'total':3}},'snapshotTsMs':1789973806000}
        with patch.object(c,'fetch_json',return_value=payload):
            b=c.board_data(c.SECTORS[0]);self.assertEqual(len(b['members']),1)

class MarketScope(unittest.TestCase):
    def test_members_only_mainboard(self):
        accepted=['600001','601001','603001','605001','000001','001001','002001','003001']
        rejected=['300001','301001','688001','689001','920001','830001','900001','200001']
        rows=[{'code':code,'name':'测试','price':10} for code in accepted+rejected]
        with patch.object(c,'fetch_json',return_value={'data':{'items':rows,'itemsMeta':{'total':len(rows)}}}):
            self.assertEqual([r['code'] for r in c.board_data(c.SECTORS[0])['members']],accepted)
    def test_old_cached_picks_also_filtered(self):
        with patch.object(c,'_state',{'sectors':[{'picks':[{'code':code} for code in ['300001','688001','920001','600001']]}]}):
            self.assertEqual([p['code'] for p in c.snapshot()['sectors'][0]['picks']],['600001'])

class Pagination(unittest.TestCase):
    def test_all_pages_and_consistency(self):
        def page(offset):
            return {'data':{'items':[{'code':str(600001+offset)+'.SH','name':'测试','price':10}], 'itemsMeta':{'total':3,'hasMore':offset<2,'nextOffset':offset+1}},'snapshotTsMs':1789973806000,'stale':False}
        with patch.object(c,'fetch_json',side_effect=[page(0),page(1),page(2)]):
            result=c.board_data(c.SECTORS[0]);self.assertTrue(result['complete']);self.assertEqual(len(result['members']),3)
        second=page(1);second['snapshotTsMs']+=60000
        with patch.object(c,'fetch_json',side_effect=[page(0),second,page(2)]):
            self.assertFalse(c.board_data(c.SECTORS[0])['complete'])

if __name__=='__main__':unittest.main()
