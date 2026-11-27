import unittest
from datetime import datetime,timedelta
from gold_market import parse_quote,parse_history,analyze,render

class GoldTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,15,17)
        self.q=dict(price=170.3,updated_at='2026-10-15 17:00:00',change_pct=1)
        self.rows=[dict(date=(datetime(2026,8,6)+timedelta(days=i)).strftime('%Y-%m-%d'),open=100+i,close=100+i,high=100.2+i,low=99.8+i) for i in range(70)]
    def test_parse_quote(self):
        q=parse_quote('var hq_str_hf_XAU="4144.20,4105.200,4144.20,4144.55,4161.68,4099.92,15:31:00,4105.20,4105.91,0,0,0,2026-10-15,name";')
        self.assertEqual(q['price'],4144.2);self.assertEqual(q['prev_close'],4105.2)
        with self.assertRaises(ValueError):parse_quote('')
    def test_history(self):
        self.assertEqual(len(parse_history('var _data=([{"date":"2026-10-14","open":"10","close":"11","high":"12","low":"9"}]);')),1)
    def test_stale_never_buy_or_sell(self):
        self.q['updated_at']='2026-10-15 09:00:00'
        self.assertEqual(analyze(self.q,self.rows,self.now)['tone'],'neutral')
    def test_support_breach(self):
        self.q['price']=160
        self.assertEqual(analyze(self.q,self.rows,self.now)['tone'],'down')
    def test_no_future_daily_data(self):
        a=analyze(self.q,self.rows,self.now)
        self.rows.append(dict(date='2026-10-15',open=100,high=900,low=90,close=800))
        self.assertEqual(analyze(self.q,self.rows,self.now),a)
    def test_overnight_unfinished_daily_excluded(self):
        self.now=datetime(2026,10,15,2)
        self.q['updated_at']='2026-10-15 02:00:00'
        self.assertLess(analyze(self.q,self.rows,self.now)['asof'],'2026-10-14')
    def test_bank_never_fake_quote(self):
        h=render(dict(quote=self.q,analysis=analyze(self.q,self.rows,self.now)))
        self.assertIn('不是浙商银行积存金成交价',h);self.assertIn('美元/盎司',h)

    def test_conversion_units_and_staleness(self):
        from gold_market import convert_cny,parse_fx
        fx=parse_fx('var hq_str_fx_susdcny="17:00:00,7,7.2,0,0,0,0,0,0,name,0,0,0,source,0,0,,2026-10-15";')
        q=dict(price=31.1034768,updated_at='2026-10-15 17:00:00')
        result=convert_cny(q,fx,self.now)
        self.assertEqual(result['price'],7.1)
        self.assertFalse(result['stale'])
        self.assertTrue(convert_cny(q,fx,self.now+timedelta(minutes=4))['stale'])
        self.assertEqual(convert_cny(q,{},self.now),{})
        with self.assertRaises(ValueError):parse_fx('var hq_str_fx_susdcny="17:00:00,NaN,7.2";')

if __name__=='__main__':unittest.main()
