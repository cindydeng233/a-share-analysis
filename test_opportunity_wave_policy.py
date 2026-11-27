import unittest
from datetime import date, timedelta
from holdings_exit_policy import apply


def bars(values):
    return [((date(2026, 9, 1)+timedelta(days=i)).strftime('%Y%m%d'), c+.05, c+.1, c-.1, c, 100) for i,c in enumerate(values)]


class WaveTests(unittest.TestCase):
    def lot(self, **kw):
        return dict(dict(strategy='setup', date='20260901', cost=8, qty=300, sales=[], analysis={}), **kw)

    def run_policy(self, values, **kw):
        return apply(self.lot(**kw), bars(values), dict(status='持有跟踪', price=values[-1], exit_date=''))

    def test_five_day_not_sell(self):
        r=self.run_policy([10]*20+[12,12,10.8])
        self.assertEqual(r['status'],'回调观察｜波段保护仍有效')
        self.assertFalse(r['exit_date'])

    def test_ten_day_confirmation_and_small_lot(self):
        v=[10]*21+[12,13,12,11,9.5,9]
        self.assertEqual(self.run_policy(v)['status'],'减仓观察')
        self.assertEqual(self.run_policy(v,qty=100)['status'],'转弱预警｜未到整笔退出条件')

    def test_cost_independent(self):
        v=[10]*21+[12,13,12,11,9.5,9]
        self.assertEqual(self.run_policy(v,cost=8)['status'],self.run_policy(v,cost=20)['status'])

    def test_exit_and_missing_keep_priority(self):
        for r in [dict(status='退出条件触发',exit_date='20261001'),dict(status='数据待确认')]:
            self.assertEqual(apply(self.lot(),bars([10]*30),dict(r)),r)

    def test_no_repeat_reduction(self):
        v=[10]*21+[12,13,12,11,9.5,9]
        r=self.run_policy(v)
        self.assertEqual(self.run_policy(v,sales=[dict(date=r['reduction_episode'])])['status'],'本轮已减仓，继续跟踪')

    def test_short_history_not_five_day_sell(self):
        self.assertEqual(self.run_policy([10]*10+[9,8])['status'],'波段数据待确认')

    def test_confirmed_trend_structure_exit(self):
        v=[10]*21+[12,13,11,13,14,15,16,14,16,17,18]
        r=self.run_policy(v)
        self.assertTrue(r['wave_trend'])
        self.assertFalse(r['exit_date'])
        r=self.run_policy(v+[13,12,11,10,9])
        self.assertTrue(r['exit_date'])
        self.assertEqual(r['exit_kind'],'波段结构退出')

    def test_one_close_below_wave_protection_not_exit(self):
        r=self.run_policy([10]*21+[12,13,11,13,14,15,16,14,16,17,18,13])
        self.assertTrue(r['wave_protection'])
        self.assertFalse(r['exit_date'])


if __name__=='__main__':unittest.main()
