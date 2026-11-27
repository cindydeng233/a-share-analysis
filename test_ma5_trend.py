import unittest
from datetime import datetime,timedelta
from types import SimpleNamespace
from ma5_trend import calculate,display
from strategy_views import short_trend_cell

def rows(prices):
    end=datetime(2026,9,22);days=[]
    while len(days)<len(prices):
        if end.weekday()<5:days.append(end.strftime('%Y%m%d'))
        end-=timedelta(days=1)
    return [[d,p,p,p+.1,p-.1,100] for d,p in zip(reversed(days),prices)]

class MA5Tests(unittest.TestCase):
 def setUp(self):self.now=datetime(2026,9,23,10);self.stock=SimpleNamespace(price=9,updated_at='20260923100000')
 def calc(self,p):return calculate(rows(p),self.now)
 def test_three_above_and_continuation(self):
  r=self.calc([10]*4+[11,12,13]);self.assertEqual((r['label'],r['count']),('短线转强',3))
  r=self.calc([10]*4+[11,12,13,14]);self.assertEqual((r['label'],r['count']),('趋势仍在',4))
 def test_three_below(self):
  r=self.calc([10]*4+[9,8,7]);self.assertEqual((r['label'],r['count']),('短线转弱预警',3))
 def test_recovery_and_equal_reset(self):
  r=self.calc([10]*4+[9,8,12]);self.assertEqual((r['label'],r['count']),('修复观察',1))
  r=self.calc([10]*4+[11,12,10.75]);self.assertEqual((r['label'],r['count']),('贴线待确认',0))
 def test_one_two_below(self):
  self.assertEqual(self.calc([10]*4+[11,12,9])['count'],1)
  self.assertEqual(self.calc([10]*4+[11,9,8])['count'],2)
 def test_own_daily_average_not_latest_average(self):
  self.assertEqual(self.calc([10]*4+[11,12,13])['count'],3)
 def test_unfinished_today_does_not_count(self):
  data=rows([10]*4+[11,12,13])+[['20260923',5,5,5.1,4.9,100]]
  self.assertEqual(calculate(data,self.now)['count'],3)
  self.assertEqual(calculate(data,datetime(2026,9,23,15,5))['count'],1)
 def test_live_drop_does_not_change_confirmed_trend(self):
  r=display(self.stock,{'ma5_trend':self.calc([10]*4+[11,12,13])},self.now)
  self.assertEqual(r['label'],'短线转强');self.assertEqual(r['count'],3);self.assertIn('盘中在线下',r['intraday'])
  self.assertAlmostEqual(r['live_ma5'],11)
 def test_stale_daily_and_quote(self):
  r=self.calc([10]*4+[11,12,13]);r['asof']='20260921'
  self.assertEqual(display(self.stock,{'ma5_trend':r},self.now)['label'],'数据待确认')
  r['asof']='20260922';self.stock.updated_at='20260923093000'
  self.assertEqual(display(self.stock,{'ma5_trend':r},self.now)['intraday'],'')
 def test_missing_and_weekly_separate(self):
  self.assertFalse(self.calc([10]*6)['available'])
  t=display(self.stock,{'ma5_trend':self.calc([10]*4+[11,12,13])},self.now)
  page=short_trend_cell({'short_trend':t,'label':'趋势转弱'},'第四阶段 下跌','falling')
  self.assertIn('盘中转弱，待收盘',page);self.assertIn('底仓：数据待确认',page);self.assertNotIn('周线 第四阶段 下跌',page);self.assertNotIn('趋势转弱',page)


 def test_live_recovery_title_and_history(self):
  original=self.calc([10]*4+[9,8,7]);self.stock.price=10
  r=display(self.stock,{'ma5_trend':original},self.now)
  self.assertEqual(r['label'],'短线转弱预警');self.assertEqual(r['count'],3)
  self.assertEqual(r['display_label'],'盘中修复，待收盘')
  page=short_trend_cell({'short_trend':r},'','')
  self.assertIn('短线趋势：盘中修复，待收盘',page)
  self.assertIn('今日动态5日线：8.80',page)
  self.assertIn('上次收盘：连续线下3天',page)
  self.assertNotIn('短线趋势：短线转弱预警',page)
  self.assertNotIn('display_label',original)
 def test_redrop_restores_confirmed_warning(self):
  original=self.calc([10]*4+[9,8,7]);self.stock.price=10
  self.assertIn('display_label',display(self.stock,{'ma5_trend':original},self.now))
  self.stock.price=8
  r=display(self.stock,{'ma5_trend':original},self.now)
  self.assertNotIn('display_label',r)
  self.assertIn('短线趋势：短线转弱预警',short_trend_cell({'short_trend':r},'',''))
 def test_stale_quote_never_claims_live_repair(self):
  self.stock.price=10;self.stock.updated_at='20260923093000'
  r=display(self.stock,{'ma5_trend':self.calc([10]*4+[9,8,7])},self.now)
  self.assertNotIn('display_label',r)
 def test_close_repair_resets_historical_below_count(self):
  data=rows([10]*4+[9,8,7])+[['20260923',9,10,10,9,100]]
  now=datetime(2026,9,23,15,5)
  r=display(self.stock,{'ma5_trend':calculate(data,now)},now)
  self.assertEqual(r['label'],'修复观察');self.assertEqual(r['count'],1)
  self.assertNotIn('display_label',r)

 def test_live_weakening_title_preserves_history(self):
  original=self.calc([10]*4+[11,12,13])
  r=display(self.stock,{'ma5_trend':original},self.now)
  self.assertEqual(r['display_label'],'盘中转弱，待收盘')
  self.assertEqual(r['label'],'短线转强');self.assertEqual(r['count'],3)
  page=short_trend_cell({'short_trend':r},'','')
  self.assertIn('短线趋势：盘中转弱，待收盘',page)
  self.assertIn('今日动态5日线：11.00',page)
  self.assertIn('上次收盘：连续线上3天',page)
  self.assertNotIn('短线趋势：短线转强',page)
  self.assertNotIn('display_label',original)
 def test_price_reclaim_clears_live_weakening(self):
  original=self.calc([10]*4+[11,12,13])
  self.assertIn('display_label',display(self.stock,{'ma5_trend':original},self.now))
  self.stock.price=14
  r=display(self.stock,{'ma5_trend':original},self.now)
  self.assertNotIn('display_label',r)
  self.assertEqual(r['label'],'短线转强')
 def test_close_below_is_first_confirmed_day(self):
  data=rows([10]*4+[11,12,13])+[['20260923',9,9,10,8,100]]
  now=datetime(2026,9,23,15,5)
  r=display(self.stock,{'ma5_trend':calculate(data,now)},now)
  self.assertEqual(r['label'],'趋势待确认');self.assertEqual(r['count'],1)
  self.assertNotIn('display_label',r)
 def test_stale_quote_no_live_weakening(self):
  self.stock.updated_at='20260923093000'
  r=display(self.stock,{'ma5_trend':self.calc([10]*4+[11,12,13])},self.now)
  self.assertNotIn('display_label',r)
