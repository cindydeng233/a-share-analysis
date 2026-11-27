import copy
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import strategy_engine as engine
import strategy_store as store
from strategy_backtest import replay_trade
from trade_plans import action, portfolio_risk
from quant_core import blank_stock


def bars(count=180):
    rows = []
    day = datetime(2025, 1, 1)
    for i in range(count):
        c = 10+i*0.015
        rows.append([(day+timedelta(days=i)).strftime('%Y%m%d'), c-0.02, c, c+0.06, c-0.06, 100000])
    return rows


class RulesTests(unittest.TestCase):
    def test_future_prices_do_not_change_past_signal(self):
        rows = bars()
        prefix = engine.prepare(rows[:150])
        full = engine.prepare(rows)
        self.assertEqual(engine.features(prefix), engine.features(full,149))
        self.assertEqual(engine.candidates_at(prefix), engine.candidates_at(full,149))
        for row in rows[150:]:
            row[1:5] = [100,101,102,99]
        self.assertEqual(engine.features(prefix),engine.features(engine.prepare(rows),149))

    def test_exchange_holiday_is_not_expected_daily_bar(self):
        self.assertEqual(engine.expected_bar_date(datetime(2026,9,28,13,0)), "20260924")
        self.assertFalse(engine.is_trading_day(datetime(2026,9,25)))

    def test_daily_open_bar_not_used(self):
        rows = [['20260917',10,10,11,9,100]]
        self.assertEqual(engine.closed_rows(rows,datetime(2026,9,17,14)),[])
        self.assertEqual(len(engine.closed_rows(rows,datetime(2026,9,17,15,5))),1)

    def test_invalid_prices_filtered(self):
        self.assertEqual(engine.normalize([['20260917',10,10,9,11,1]]),[])

    def test_timestamp_age_not_fetch_time(self):
        now = datetime(2026,9,17,10,30)
        self.assertFalse(engine.quote_fresh('20260916103000',now))
        self.assertTrue(engine.quote_fresh('20260917102900',now))
        self.assertTrue(engine.quote_fresh('202609171000',now,4200))

    def test_stale_candidate_not_upgraded(self):
        p = dict(close=10,bar_date='20260915',stage='蓄势观察',stop=9,trigger=10,entry_max=10.3)
        live = dict(price=10.1,updated_at='20260917102900')
        self.assertEqual(engine.candidate_state(p,live,datetime(2026,9,17,10,30))['stage'],'日线待更新')

    def test_broken_candidate_flagged(self):
        p = dict(close=10,bar_date='20260916',stage='蓄势观察',stop=9,trigger=10,entry_max=10.3)
        live = dict(price=8.9,updated_at='20260917102900')
        self.assertEqual(engine.candidate_state(p,live,datetime(2026,9,17,10,30))['stage'],'盘中失效')

    def test_confirmed_breakout_cannot_hide_overextended_price(self):
        p=dict(close=10.6,bar_date='20260917',stage='收盘确认',stop=9,trigger=10,entry_max=10.3)
        self.assertEqual(engine.candidate_state(p,None,datetime(2026,9,17,20))['stage'],'已远离买区')


class PlansTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = store.DB_PATH
        store.DB_PATH = Path(self.tmp.name)/'test.sqlite3'
        self.stock = blank_stock('600001','测试','行业A')
        self.stock.price = 10
        self.stock.updated_at = '20260917100000'
        self.signal = dict(available=True, ma20=9.7, ma60=9.5, ma30_week=9.8, strategy_features=dict(pullback_structure=dict(price=9.8,source='确认前低',anchor_date='20260915',version=4),support=9.8,trigger=10.5,pressure=11,stop=9,
                            trend='上升',bar_date='20260916',close=10,atr=0.3,rising=True,volume_ratio=1,version=engine.VERSION),
                           stabilize_score=3,stabilize_missing=[],volume_ratio=1)
        self.now = datetime(2026,9,17,10)
        self.signal.update(weekly_close=9.8,ma30_week=9.8/1.02,stage_code=1,weekly_asof='2026-09-11')

    def tearDown(self):
        store.DB_PATH = self.old
        self.tmp.cleanup()

    def test_price_drop_crosses_original_stop(self):
        first = action(self.stock,self.signal,self.now)
        self.stock.price = 8.8
        second = action(self.stock,self.signal,self.now)
        self.assertEqual(first['levels'],second['levels'])
        self.assertEqual(second['label'],'回避')
        self.assertEqual(second['tier'],'盘中破位')
        self.assertNotIn('收盘',second['note'])

    def test_structure_replaces_weekly_close_without_price_clamp(self):
        from trade_plans import structural_levels
        self.signal['weekly_close']=99
        self.assertEqual(structural_levels(self.signal)['add'],9.8)
        self.signal['strategy_features']['pullback_structure']={}
        self.assertEqual(structural_levels(self.signal)['add'],0)

    def test_below_weekly_support_not_pullback_buy(self):
        self.stock.price=9.75
        result=action(self.stock,self.signal,self.now)
        self.assertEqual(result['tier'],'支撑下方')
        self.assertNotEqual(result['label'],'买入条件')

    def test_intraday_entry_requires_completed_volume_evidence(self):
        self.now=datetime(2026,9,17,10,32)
        self.stock.updated_at='20260917103200'
        self.stock.price=9.9
        first=action(self.stock,self.signal,self.now)
        self.assertEqual(first['tier'],'盘中条件触发')
        self.assertEqual(first['label'],'观望')
        e=dict(available=True,stamp='202609171030',close=9.9,open=9.8,
               rising=True,volume_ratio=1.3,day_low=9.8,previous_close=9.85)
        self.signal['minute_resonance']={'minute_resonance':{'m15':{'entry_evidence':e}}}
        second=action(self.stock,self.signal,self.now)
        self.assertEqual(second['tier'],'盘中买入条件成立')
        self.assertEqual(second['label'],'买入条件')
        e['volume_ratio']=.9
        self.assertEqual(action(self.stock,self.signal,self.now)['label'],'观望')
        e.update(volume_ratio=1.3,stamp='202609161030')
        self.assertEqual(action(self.stock,self.signal,self.now)['label'],'观望')

    def evidence15(self, **changes):
        self.now=datetime(2026,9,17,10,32)
        self.stock.updated_at='20260917103200'
        e=dict(available=True,stamp='202609171030',close=9.9,open=9.8,
               rising=True,volume_ratio=1.0,day_low=9.8,previous_close=9.85)
        e.update(changes)
        self.signal['minute_resonance']={'minute_resonance':{'m15':{'entry_evidence':e}}}
        return e

    def test_pullback_confirms_at_one_but_breakout_needs_one_point_two(self):
        self.stock.price=9.9
        e=self.evidence15()
        self.assertEqual(action(self.stock,self.signal,self.now)['label'],'买入条件')
        self.stock.price=10.55
        e.update(close=10.55,open=10.4,previous_close=10.4)
        self.assertEqual(action(self.stock,self.signal,self.now)['tier'],'盘中条件触发')
        e['volume_ratio']=1.2
        self.assertEqual(action(self.stock,self.signal,self.now)['label'],'买入条件')

    def test_legacy_daily_buy_can_confirm_in_repair_above_ma60(self):
        self.stock.price=10.2
        self.signal['signal']='buy'
        self.signal['strategy_features']['trend']='修复'
        self.evidence15(close=10.2,open=10.1,previous_close=10.1)
        self.assertEqual(action(self.stock,self.signal,self.now)['label'],'买入条件')
        self.signal['ma60']=11
        self.assertNotEqual(action(self.stock,self.signal,self.now)['label'],'买入条件')

    def test_stop_needs_no_minute_confirmation(self):
        self.stock.holding_qty=100
        self.stock.holding_cost=10
        self.stock.price=8.8
        self.assertEqual(action(self.stock,self.signal,self.now)['label'],'止损')

    def test_pressure_and_legacy_sell_precede_buy(self):
        self.stock.holding_qty=100
        self.stock.holding_cost=10
        self.stock.price=11
        self.assertEqual(action(self.stock,self.signal,self.now)['tier'],'压力减仓')
        self.signal['signal']='sell'
        self.stock.price=9.9
        self.assertEqual(action(self.stock,self.signal,self.now)['tier'],'反弹减')
        self.stock.price=9.6
        self.assertEqual(action(self.stock,self.signal,self.now)['tier'],'立即减')

    def test_stabilization_requires_holding_low_and_one_other_condition(self):
        self.stock.price=9.9
        self.evidence15()
        self.signal.update(stabilize_score=2,stabilize_missing=['缩量'])
        self.assertEqual(action(self.stock,self.signal,self.now)['label'],'买入条件')
        self.signal['stabilize_missing']=['止跌']
        self.assertEqual(action(self.stock,self.signal,self.now)['tier'],'等企稳')
        self.signal.update(stabilize_confirmed=True,stabilize_day={'low':10})
        self.assertEqual(action(self.stock,self.signal,self.now)['tier'],'企稳破位')

    def test_lunch_and_old_or_unfinished_evidence_never_confirm(self):
        self.stock.price=9.9
        e=self.evidence15()
        for stamp in ('202609171015','202609171045'):
            e['stamp']=stamp
            self.assertEqual(action(self.stock,self.signal,self.now)['tier'],'盘中条件触发')
        self.now=datetime(2026,9,17,12)
        self.stock.updated_at='20260917120000'
        e['stamp']='202609171130'
        self.assertEqual(action(self.stock,self.signal,self.now)['tier'],'等待确认')

    def test_intraday_sell_resonance_must_be_fresh(self):
        self.stock.holding_qty=100
        self.stock.holding_cost=10
        self.signal['minute_resonance']={'minute_resonance':{
            'm15':dict(available=True,falling=True,bearish_divergence=True,last_stamp='202609170945'),
            'm5':dict(available=True,death_cross=True,last_stamp='202609170955')}}
        self.assertEqual(action(self.stock,self.signal,self.now)['tier'],'盘中卖出条件成立')
        self.signal['minute_resonance']['minute_resonance']['m5']['last_stamp']='202609160955'
        self.assertNotEqual(action(self.stock,self.signal,self.now)['tier'],'盘中卖出条件成立')

    def test_pressure_does_not_move_above_price(self):
        action(self.stock,self.signal,self.now)
        self.stock.price = 11.1
        second = action(self.stock,self.signal,self.now)
        self.assertEqual(second['levels']['reduce'],11)
        self.assertEqual(second['label'],'不追高')

    def test_stale_input_not_locked_as_daily_plan(self):
        self.signal['strategy_features']['bar_date']='20260915'
        action(self.stock,self.signal,self.now)
        with store.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM plans').fetchone()[0],0)

    def test_holding_stop_cannot_fall_next_day(self):
        first = store.daily_plan('600001','2026-09-17',{'stop':9},True)
        second = store.daily_plan('600001','2026-09-18',{'stop':8},True)
        self.assertEqual(second['stop'],first['stop'])

    def test_identical_refresh_not_duplicate_event(self):
        action(self.stock,self.signal,self.now)
        initial = len(store.history())
        action(self.stock,self.signal,self.now)
        self.assertEqual(len(store.history()),initial)

    def test_rule_upgrade_keeps_holding_protection(self):
        store.daily_plan('600001','2026-09-17',{'stop':9,'version':1},True)
        p=store.daily_plan('600001','2026-09-17',{'stop':8,'version':2},True)
        self.assertEqual(p['stop'],9)

    def test_weekly_string_volume_summed_numerically(self):
        from swing_points import _to_weekly
        rows=[['2026-09-14','10','11','12','9','100'],['2026-09-15','11','12','13','10','200']]
        weekly=_to_weekly(rows)
        self.assertEqual(weekly[0][5],300)
        self.assertEqual(weekly[0][3],13)

    def test_risk_weights_are_recorded_holdings_only(self):
        self.stock.holding_qty=100
        self.stock.holding_cost=8
        r=portfolio_risk([self.stock],{'600001':{'levels':{'stop':9}}})
        self.assertEqual(r['market_value'],1000)
        self.assertEqual(r['to_stop_loss'],100)
        self.assertEqual(r['weights']['600001'],100)


class ReplayTests(unittest.TestCase):
    def setup_bars(self):
        rows = [['20260101',10,10,10.2,9.8,100] for _ in range(70)]
        rows[25]=['20260201',10,10.5,10.6,9.9,200]
        rows[26]=['20260202',10.5,10.6,10.7,8.9,100]
        return rows,dict(trigger=10.4,stop=9,entry_max=10.8)

    def test_entry_day_stop_waits_for_t_plus_one(self):
        rows,p=self.setup_bars()
        t=replay_trade(rows,25,p)
        self.assertEqual(t['entry_index'],26)
        self.assertEqual(t['exit_index'],27)

    def test_limit_up_skips_entry(self):
        rows,p=self.setup_bars()
        rows[26]=['20260202',11.55,11.55,11.55,11.55,100]
        self.assertIsNone(replay_trade(rows,25,p))

    def test_limit_down_defers_exit(self):
        rows,p=self.setup_bars()
        rows[27]=['20260203',9.54,9.54,9.54,9.54,100]
        t=replay_trade(rows,25,p)
        self.assertEqual(t['exit_index'],28)

    def test_gap_above_entry_zone_skipped(self):
        rows,p=self.setup_bars()
        rows[26]=['20260202',10.9,10.9,11,10.8,100]
        self.assertIsNone(replay_trade(rows,25,p))


if __name__=='__main__':
    unittest.main()
