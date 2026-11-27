import unittest
from datetime import datetime, timedelta
from unittest.mock import patch
import trial_signals as trial


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,9,17,10,32)
        self.p = dict(code='600001',name='测试',bar_date='20260916',stop=9.8,pressure=10.8,
                      support=10,trigger=10.5,trend='上升',slope60=.01,dif=.1,dea=.05,
                      contract=True,shrink=True,rising=True,relative_percentile=80)
        self.q = dict(price=10.05,low=10,updated_at='20260917103200')
        self.m = dict(available=True,stamp='202609171030',close=10.05,open=10,
                      previous_high=10.1,previous_close=10.01,day_low=10,
                      volume_ratio=1.3,volume_days=5,rising=True)

    def evaluate(self):
        with patch.object(trial,'minute_evidence',return_value=self.m):
            return trial.evaluate(self.p,self.q,[],self.now)

    def test_exchange_holiday_is_not_trading(self):
        self.assertFalse(trial.trading(datetime(2026,9,25,10,0)))

    def test_positive_signal_has_prices_and_risk(self):
        r=self.evaluate()
        self.assertTrue(r['actionable'])
        self.assertLessEqual(r['buy_min'],self.q['price'])
        self.assertGreaterEqual(r['buy_max'],self.q['price'])
        self.assertGreaterEqual(r['reward_risk'],2)

    def test_downtrend_never_promotes(self):
        self.p['trend']='下降'
        self.assertFalse(self.evaluate()['actionable'])

    def test_relaxed_strength_and_one_setup_condition(self):
        self.p.update(relative_percentile=50,contract=False,shrink=True)
        self.assertTrue(self.evaluate()['actionable'])
        self.p['relative_percentile']=49
        self.assertFalse(self.evaluate()['actionable'])
        self.p.update(relative_percentile=55,shrink=False)
        self.assertFalse(self.evaluate()['actionable'])

    def test_premarket_plan_is_not_buy_and_requires_risk(self):
        self.p['close']=10.05
        self.p['pressure']=11.2
        now=datetime(2026,9,17,9,23)
        t=trial.evaluate(self.p,now=now)
        plan=trial.pending_plan(self.p,t,now=now)
        self.assertIsNotNone(plan)
        self.assertFalse(plan['actionable'])
        self.p['pressure']=10.3
        self.assertIsNone(trial.pending_plan(self.p,t,now=now))

    def test_touching_trigger_without_minute_confirmation_is_not_buy(self):
        self.m['rising']=False
        self.assertFalse(self.evaluate()['actionable'])

    def test_stale_quote_blocked(self):
        self.q['updated_at']='20260917100000'
        self.assertFalse(self.evaluate()['actionable'])

    def test_stale_daily_blocked(self):
        self.p['bar_date']='20260915'
        self.assertFalse(self.evaluate()['actionable'])

    def test_intraday_stop_breach_cannot_recover(self):
        self.q['low']=9.7
        self.assertEqual(self.evaluate()['status'],'计划取消·破位')

    def test_missing_low_blocked(self):
        self.q.pop('low')
        self.assertFalse(self.evaluate()['actionable'])

    def test_absent_pressure_is_not_infinite_upside(self):
        self.p['pressure']=0
        self.assertEqual(self.evaluate()['status'],'暂缓·上方空间不足')

    def test_broad_stop_blocked(self):
        self.p['stop']=9
        self.assertEqual(self.evaluate()['status'],'暂缓·止损距离不合适')

    def test_outside_price_zone_blocked(self):
        self.q['price']=10.3
        self.assertFalse(self.evaluate()['actionable'])

    def test_closed_lunch_and_weekend_never_actionable(self):
        for dt in [datetime(2026,9,17,15,1),datetime(2026,9,17,12),datetime(2026,9,19,10,32)]:
            self.now=dt
            self.assertFalse(self.evaluate()['actionable'])

    def test_volume_must_confirm(self):
        self.m['volume_ratio']=.9
        self.assertFalse(self.evaluate()['actionable'])

    def raw(self):
        rows=[]
        for d in range(16):
            day=datetime(2026,9,1)+timedelta(days=d)
            if day.weekday()>=5:
                continue
            for s in trial.SLOTS:
                rows.append([day.strftime('%Y%m%d')+s,10,10.01,10.02,9.99,100])
        rows.append(['202609171030',10,10.05,10.06,10,150])
        return rows

    def test_unfinished_and_future_minutes_do_not_leak(self):
        rows=self.raw()
        before=trial.minute_evidence(rows,self.now)
        rows.append(['202609171130',99,100,101,98,999999])
        self.assertEqual(before,trial.minute_evidence(rows,self.now))
        self.assertTrue(before['available'])
        self.assertEqual(before['volume_ratio'],1.5)
        self.assertFalse(trial.minute_evidence(rows,datetime(2026,9,17,10,30))['available'])

    def test_fifteen_minute_completion_and_same_slot_volume(self):
        rows=[]
        for day in ('20260910','20260911','20260914','20260915','20260916'):
            for slot in trial.SLOTS15:
                rows.append([day+slot,10,10.01,10.02,9.99,100 if slot=='0945' else 10000])
        rows.append(['202609170945',10,10.05,10.06,10,150])
        self.assertFalse(trial.minute_evidence(rows,datetime(2026,9,17,9,45),15)['available'])
        evidence=trial.minute_evidence(rows,datetime(2026,9,17,9,46),15)
        self.assertTrue(evidence['available'])
        self.assertEqual(evidence['volume_ratio'],1.5)
        self.assertEqual(evidence['volume_days'],5)
        rows.append(['202609171000',99,100,101,98,999999])
        self.assertEqual(evidence,trial.minute_evidence(rows,datetime(2026,9,17,9,46),15))
        self.assertFalse(trial.minute_evidence(rows,datetime(2026,9,17,10,16),15)['available'])

    def test_missing_latest_slot_blocks(self):
        self.assertFalse(trial.minute_evidence(self.raw(),datetime(2026,9,17,14,2))['available'])

    def test_minute_missing_blocks(self):
        self.assertFalse(trial.evaluate(self.p,self.q,[],self.now)['actionable'])



if __name__=='__main__':
    unittest.main()
