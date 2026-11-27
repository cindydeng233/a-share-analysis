import unittest
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
from unittest.mock import patch
from quant_core import blank_stock
import strategy_store as store
from intraday_trading import evaluate, remember, attention_priority, context_from_bars
from strategy_views import stock_explanation

class IntradayTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,9,18,10,32)
        self.s=blank_stock('600001','测试','行业')
        self.s.price=10.02
        self.s.updated_at='20260918103200'
        self.c=dict(stamp='202609181030',open=9.98,close=10.02,high=10.03,low=9.98,
                    previous_close=9.99,previous_low=9.97,ma5=10,vwap=10,support=9.98,pressure=10.2,day_low=9.95)
        self.m5=dict(available=True,rising=True,falling=False,trade_context=self.c,entry_evidence=dict(available=True,stamp="202609181030",volume_ratio=1.3))
        self.m15=dict(available=True,rising=True,last_stamp='202609181030')
        self.signal={'minute_resonance':{'minute_resonance':{'m5':self.m5,'m15':self.m15}}}
        self.base=dict(label='持有',tier='支撑下方',levels={'stop':9.5,'add':10.5})
        self.tmp=tempfile.TemporaryDirectory()
        self.old=store.DB_PATH
        store.DB_PATH=Path(self.tmp.name)/'t.sqlite3'
    def tearDown(self):
        store.DB_PATH=self.old
        self.tmp.cleanup()
    def ev(self): return evaluate(self.s,self.signal,self.base,self.now)
    def test_buy_below_weekly_reference_for_both_watch_and_holding(self):
        for qty,cost in ((0,0),(100,10)):
            self.s.holding_qty=qty; self.s.holding_cost=cost
            self.assertEqual(self.ev()['status'],'买点触发')
        self.assertEqual(self.ev()['stabilization'],'企稳转强')
        self.assertTrue(self.ev().get('reference_locked'))
    def test_observation_before_confirmation(self):
        self.m15['rising']=False
        self.assertEqual(self.ev()['status'],'买点观察')
        self.assertEqual(self.ev()['stabilization'],'企稳观察')
    def test_volume_and_absorption_and_stop_falling_required(self):
        self.c.update(high=10.2)
        self.assertFalse(self.ev()['triggered'])
        self.m5['entry_evidence']=dict(available=True,stamp='202609181030',volume_ratio=1)
        self.assertFalse(self.ev()['triggered'])
        self.c['high']=10.03
        self.assertTrue(self.ev()['triggered'])
        self.c['low']=9.96
        self.assertFalse(self.ev()['triggered'])
    def test_stale_and_unfinished_bars_never_trigger(self):
        self.c['stamp']='202609181035'
        self.assertFalse(self.ev()['triggered'])
        self.c['stamp']='202609181030'
        self.m15['last_stamp']='202609181015'
        self.assertFalse(self.ev()['triggered'])
        self.s.updated_at='20260918102000'
        self.assertEqual(self.ev()['status'],'数据待更新')
    def test_stop_or_daily_sell_blocks_buy(self):
        self.base['label']='止损'
        self.assertEqual(self.ev()['side'],'risk')
        self.base['label']='减仓'
        self.assertNotEqual(self.ev()['side'],'buy')
        self.base['label']='持有'; self.c['day_low']=9.4
        self.assertEqual(self.ev()['side'],'risk')
    def test_sell_requires_position_and_weakening(self):
        self.s.price=10.18
        self.c.update(high=10.23,close=10.18,open=10.23,ma5=10.22,ma20=10.22,support=10.21)
        self.m5.update(rising=False,falling=True)
        self.m15.update(rising=False,falling=True)
        self.assertEqual(self.ev()['status'],'卖点触发')
        self.m5['falling']=False
        self.assertFalse(self.ev()['triggered'])
    def test_old_pressure_below_live_price_does_not_offer_sell_range(self):
        self.s.price=11.89
        self.c.update(pressure=11.55,high=11.9,close=11.88,open=11.8,ma5=11.8,ma20=11.6,vwap=11.5,support=11.4)
        self.assertNotEqual(self.ev()['side'],'sell')
    def test_ma_rejection_uses_close_not_distant_pressure(self):
        self.s.price=11.89
        self.c.update(pressure=11.55,high=12.12,close=11.89,open=11.95,ma5=11.95,ma20=12.1,vwap=11.5,support=11.4)
        r=self.ev()
        self.assertEqual(r['status'],'卖点观察')
        self.assertLessEqual(r['lower'],self.s.price);self.assertGreaterEqual(r['upper'],self.s.price)
        self.assertIn('均线',r['note'])
    def test_price_far_below_trigger_bar_does_not_reuse_sell_range(self):
        self.s.price=9.8
        self.c.update(high=10.23,close=10.18,open=10.23,ma5=10.22,ma20=10.22,support=10.21)
        self.m5.update(rising=False,falling=True);self.m15.update(rising=False,falling=True)
        self.assertFalse(self.ev()['triggered'])
    def test_lunch_and_closed_no_triggers(self):
        for h in (12,16):
            self.now=self.now.replace(hour=h)
            self.s.updated_at=self.now.strftime('%Y%m%d%H%M%S')
            self.assertFalse(self.ev()['triggered'])
    def test_history_dedup_persistence_and_invalidation(self):
        t=self.ev()
        a=remember(self.s.code,t,10.02,9.5,self.now)
        self.assertEqual(a[0]['validity'],'仍有效')
        self.assertEqual(len(remember(self.s.code,t,10.02,9.5,self.now)),1)
        idle=dict(status='等待',triggered=False,side='',stamp='')
        a=remember(self.s.code,idle,10.3,9.5,self.now)
        self.assertEqual(a[0]['validity'],'已离开买区')
        remember(self.s.code,idle,9.4,9.5,self.now)
        self.assertEqual(remember(self.s.code,t,10.02,9.5,self.now)[0]['validity'],'已失效')
        self.assertEqual(remember(self.s.code,idle,10,9.5,self.now+timedelta(days=1)),[])
    def test_risk_trigger_observation_then_quiet_sorting(self):
        quiet=dict(label='持有')
        observe=dict(label='持有',intraday=dict(status='买点观察'))
        trigger=dict(label='持有',intraday=self.ev())
        risk=dict(label='止损')
        self.assertLess(attention_priority(risk),attention_priority(trigger))
        self.assertLess(attention_priority(trigger),attention_priority(observe))
        self.assertLess(attention_priority(observe),attention_priority(quiet))
    def test_view_separates_daily_and_intraday(self):
        a=dict(self.base,intraday=self.ev())
        page=stock_explanation(True,{},a)
        self.assertIn('日内买卖：买点触发',page)
        self.assertIn('趋势：持有',page)
    def test_future_bars_do_not_change_context(self):
        rows=[('20260918'+s,10,10,10.1,9.9,100) for s in ('0935','0940','0945','0950','0955','1000')]
        now=datetime(2026,9,18,10,1)
        original=context_from_bars(rows,now)
        rows.append(('202609181005',1,100,100,1,1000000))
        self.assertEqual(context_from_bars(rows,now),original)

if __name__=='__main__': unittest.main()
