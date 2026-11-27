import unittest
from datetime import datetime,timedelta
from types import SimpleNamespace
from unittest.mock import patch
from wave_focus import calculate,select
from strategy_engine import is_trading_day


class FocusTests(unittest.TestCase):
    def bars(self,tail):
        values=[10]*65+tail;day=datetime(2026,6,1);rows=[]
        for c in values:
            while not is_trading_day(day):day+=timedelta(days=1)
            rows.append([day.strftime('%Y%m%d'),c,c,c+.1,c-.1,100])
            day+=timedelta(days=1)
        return rows,day

    def test_flat_not_signal(self):
        b,n=self.bars([10]*10)
        self.assertEqual(calculate(b,n)['events'],[])

    def test_rising_low_breakout_requires_volume(self):
        b,n=self.bars([9,8,9,10,11,10,9,10,11,12])
        self.assertFalse(any(e['kind']=='低点抬高＋突破前高' for e in calculate(b,n)['events']))
        b[-1][5]=160
        self.assertTrue(any(e['kind']=='低点抬高＋突破前高' for e in calculate(b,n)['events']))

    def test_unclosed_bar_excluded(self):
        b,n=self.bars([10]*10)
        today=n.strftime('%Y%m%d');b.append([today,11,15,15,11,1000])
        self.assertNotEqual(calculate(b,n.replace(hour=10))['asof'],today)

    def test_gap_rejected(self):
        b,n=self.bars([10]*10);del b[-4]
        self.assertFalse(calculate(b,n)['available'])

    def test_stale_and_invalid(self):
        now=datetime(2026,11,9,10)
        stock=SimpleNamespace(price=9,updated_at='20261109095900')
        signal={'wave_focus':dict(version=2,available=True,asof='20261106',events=[dict(side='buy',date='20261106',kind='底背离＋金叉',invalid=10,age=0)])}
        with patch('daily_divergence.evaluate',return_value={}):
            self.assertEqual(select(stock,signal,now)[0],[])
            stock.price=11
            self.assertEqual(len(select(stock,signal,now)[0]),1)
            stock.updated_at='20261106095900'
            self.assertTrue(select(stock,signal,now)[1])

    def test_only_strengthened_divergence(self):
        now=datetime(2026,11,9,10);stock=SimpleNamespace(price=10,updated_at='20261109095900')
        s={'wave_focus':dict(version=2,available=True,asof='20261106',events=[])}
        with patch('daily_divergence.evaluate',return_value={'strengthened':False}):self.assertFalse(select(stock,s,now)[0])


if __name__=='__main__':unittest.main()
