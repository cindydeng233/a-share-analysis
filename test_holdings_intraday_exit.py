import unittest
from datetime import datetime,timedelta
from holdings_intraday_exit import evaluate,html

class Tests(unittest.TestCase):
    def rows(self):
        t=datetime(2026,11,19,9,35)
        return [[(t+timedelta(minutes=5*i)).strftime('%Y%m%d%H%M'),10.1,10.1,10.2,10,100] for i in range(6)]
    def run_case(self,rows,price=9.85,**lot):
        now=datetime.strptime(rows[-1][0],'%Y%m%d%H%M')+timedelta(minutes=1)
        return evaluate(dict(date='20261118',qty=1000,**lot),rows,dict(price=price,updated_at=now.isoformat()),now)
    def test_failed_rebound(self):
        r=self.rows();r[-2][1:]=[10.1,9.95,10.1,9.9,100];r[-1][1:]=[9.95,9.85,10,9.8,150]
        a=self.run_case(r);self.assertEqual(a['level'],2);self.assertEqual(a['reference'],10)
        self.assertEqual(self.run_case(r,cost=30)['level'],2)
    def test_stall(self):
        r=self.rows();r[-1][1:]=[10.1,10.05,10.5,10,180]
        self.assertEqual(self.run_case(r,10.05)['level'],1)
    def test_normal_pullback(self):
        self.assertEqual(self.run_case(self.rows(),10.1)['level'],0)
    def test_recovery(self):
        r=self.rows();r[-2][1:]=[10.1,9.95,10.1,9.9,100];r[-1][1:]=[9.95,9.85,10,9.8,150]
        self.assertEqual(self.run_case(r,10.1)['level'],0)
        r.extend([['202611191005',10,10.1,10.15,10,100],['202611191010',10.1,10.12,10.15,10.08,100]])
        a=self.run_case(r,10.12);self.assertIn('已修复',a['status']);self.assertTrue(a['history'])
    def test_stale_and_gap(self):
        r=self.rows();now=datetime(2026,11,19,11)
        self.assertEqual(evaluate({},r,{'price':10,'updated_at':now.isoformat()},now)['status'],'日内数据待更新')
        r[-2][0]='202611190940';self.assertEqual(self.run_case(r)['level'],0)
    def test_t1(self):
        r=self.rows();r[-1][1:]=[10.1,10.05,10.5,10,180];now=datetime(2026,11,19,10,1)
        a=evaluate(dict(date='20261119',created_at='2026-11-19T09:30:00',qty=200),r,dict(price=10.05,updated_at=now.isoformat()),now)
        self.assertIn('不可卖',a['status']);self.assertEqual(a['level'],0)
    def test_stale_view(self):
        a=self.run_case(self.rows(),10.1)
        self.assertIn('上次日内',html(dict(intraday_exit=a,stale=True)))
    def test_provider_timestamp(self):
        now=datetime(2026,11,19,10,1)
        a=evaluate({},self.rows(),dict(price=10.1,updated_at='20261119100100'),now)
        self.assertEqual(a['status'],'日内暂无减仓信号')

if __name__=='__main__':unittest.main()
