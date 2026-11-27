import unittest
from datetime import datetime,timedelta
from wave_cycle import calculate
from wave_focus import select
from types import SimpleNamespace
from unittest.mock import patch
from strategy_engine import is_trading_day

class CycleTests(unittest.TestCase):
    def bars(self,tail):
        day=datetime(2026,6,1);rows=[]
        for c,v in [(10,100)]*65+tail:
            while not is_trading_day(day):day+=timedelta(days=1)
            rows.append([day.strftime('%Y%m%d'),c-.05,c,c+.1,c-.1,v]);day+=timedelta(days=1)
        return rows,datetime.strptime(rows[-1][0],'%Y%m%d').replace(hour=16)
    def test_no_start_no_end(self):
        b,n=self.bars([(9-i*.1,100) for i in range(10)])
        self.assertIsNone(calculate(b,n)['last_exit'])
    def test_end_pair_with_start(self):
        b,n=self.bars([(12,200),(11,100),(10,100)])
        r=calculate(b,n)
        self.assertEqual(r['state'],'近期反弹结束')
        self.assertLess(r['cycle']['start'],r['cycle']['end'])
    def test_old_exit_not_current(self):
        b,n=self.bars([(12,200),(11,100)]+[(10,100)]*6)
        self.assertEqual(calculate(b,n)['state'],'等待新一轮')
    def test_unclosed_bar(self):
        b,n=self.bars([(12,200)])
        self.assertNotEqual(calculate(b,n.replace(hour=10)).get('asof'),b[-1][0])
    def test_stale_risk_not_suppress_observation(self):
        stock=SimpleNamespace(price=11,updated_at='20261109100000',holding=True)
        signal={'wave_focus':{'version':2,'available':True,'asof':'20261106','events':[{'kind':'old','side':'sell','age':10}]},'position_trend':{'stages':{'asof':'20261106','stage':'企稳确认','anchor':{'low':9},'trigger_confirm':12}}}
        with patch('daily_divergence.evaluate',return_value={}):
            events,error=select(stock,signal,datetime(2026,11,9,10))
        self.assertFalse(error);self.assertEqual(events[0]['tier'],1)

if __name__=='__main__':unittest.main()
