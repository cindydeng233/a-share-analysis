import unittest
from sustained_strength import analyze

def fixture():
    a=[]
    from datetime import date,timedelta
    for i in range(100):
        c=10 if i<70 else 11+(i-70)*.15
        a.append([(date(2026,1,1)+timedelta(days=i)).strftime('%Y%m%d'),c,c,c+.05,c-.05,300 if i in (70,80) else 100])
    bm=[[r[0],100,100,100,100,100] for r in a]
    return a,bm

class StrengthTests(unittest.TestCase):
    def test_high_position_and_old_signal_stay(self):
        a,b=fixture();p=analyze(a,b)
        self.assertEqual(p['signal_date'],a[70][0])
        self.assertGreater(p['age'],8)
        self.assertIn(p['state'],('持续走强','加速偏离'))
        self.assertEqual(analyze(a,b,p)['signal_date'],p['signal_date'])
    def test_breakdown_and_missing_benchmark(self):
        a,b=fixture();p=analyze(a,b)
        self.assertEqual(analyze(a,[])['state'],'启动待确认')
        for r in a[-2:]:r[1:5]=[9,9,9.1,8.9]
        self.assertEqual(analyze(a,b,p)['state'],'趋势转弱')
    def test_prefix_is_causal(self):
        a,b=fixture()
        p=analyze(a[:85],b[:85]);a[-1][2]=1000
        self.assertEqual(p,analyze(a[:85],b[:85]))

if __name__=='__main__':unittest.main()
