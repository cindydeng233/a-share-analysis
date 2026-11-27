import unittest
from types import SimpleNamespace
from breakout_memory import operation
from strategy_views import entry_explanation

class SupportOperation(unittest.TestCase):
    def action(self, status='15分钟确认跌破'):
        return dict(label='持有',price_states={'add':{'status':status}},entry={'primary':{'actionable':True,'kind':'left'},'choices':[]},intraday={})
    def test_hold_watch_and_visible_reason(self):
        a=self.action();a['operation_context']=operation(SimpleNamespace(holding=True),a)
        self.assertEqual(a['operation_context']['label'],'支撑破位观察')
        self.assertIn('近端支撑已确认跌破',entry_explanation(a))
    def test_watchlist_blocks_buy_and_structure_has_priority(self):
        a=self.action();a['price_states']['structural']={'status':'15分钟确认跌破'}
        r=operation(SimpleNamespace(holding=False),a)
        self.assertEqual(r['label'],'暂缓买入');self.assertEqual(r['summary'],'结构支撑已确认跌破')
    def test_hard_exit_and_stronger_sell_preserved(self):
        a=self.action();a['label']='退出风险'
        self.assertEqual(operation(SimpleNamespace(holding=True),a)['label'],'退出风险')
        a['label']='持有';a['intraday']={'side':'sell','triggered':True,'lower':10,'upper':11}
        r=operation(SimpleNamespace(holding=True),a)
        self.assertEqual(r['label'],'日内减仓信号');self.assertEqual(r['lower'],10)
    def test_pending_recovered_and_missing_do_not_confirm(self):
        for status in ('跌破·待确认','已收回·跌破未确认',''):
            a=self.action(status);a['entry']['primary']={}
            self.assertEqual(operation(SimpleNamespace(holding=True),a),{})

class PositiveSorting(unittest.TestCase):
    def test_buy_breakout_watch_sell_and_quiet_order(self):
        from intraday_trading import display_priority as rank
        buy={'entry':{'primary':{'lower':10,'upper':11,'actionable':True}}}
        watch={'entry':{'primary':{'lower':10,'upper':11,'actionable':False}}}
        positive={'operation_context':{'label':'突破后观察'},'price_states':{'breakout':{'breakout_valid':True,'status':'突破后保持','tone':'up'}}}
        self.assertLess(rank(buy),rank(positive));self.assertLess(rank(watch),rank(positive))
        for label in ('突破后持有观察','突破回踩观察'):
            positive['operation_context']['label']=label
            self.assertLess(rank(watch),rank(positive))
        for status in ('突破失效','跌回突破位·待确认'):
            positive['price_states']['breakout']['status']=status
            positive['price_states']['breakout']['tone']='neutral'
            self.assertGreater(rank(positive),rank(watch))
        buy['operation_context']={'label':'暂缓买入'}
        self.assertGreater(rank(buy),rank(watch))

class UpwardObservation(unittest.TestCase):
    def make(self):
        return {'label':'持有','entry':{'primary':{},'choices':[]},'price_states':{'breakout':{'price':72.22,'status':'越过·待确认'},'reduce':{'price':72.21,'status':'越过·待确认'}}}
    def test_nearby_levels_are_one_observation(self):
        a=self.make();r=operation(SimpleNamespace(holding=False),a)
        self.assertEqual(r['label'],'向上突破观察')
        a['operation_context']=r
        self.assertIn('已越过突破区域，等待确认</p>',entry_explanation(a))
    def test_pressure_only_and_pending(self):
        a=self.make();a['price_states']['breakout']={'price':65.91,'status':''}
        a['price_states']['reduce']={'price':62.23,'status':'突破后保持','breakout_valid':True}
        r=operation(SimpleNamespace(holding=False),a)
        self.assertEqual(r['summary'],'压力突破仍保持，关注65.91')
        a['price_states']['reduce']={'status':'越过·待确认'}
        self.assertEqual(operation(SimpleNamespace(holding=True),a)['summary'],'已越过压力，等待确认')
    def test_risk_buy_stale_and_fallen(self):
        a=self.make();a['entry']['primary']={'actionable':True,'kind':'breakout'}
        self.assertEqual(operation(SimpleNamespace(holding=False),a)['label'],'买入')
        a['entry']['primary']={}
        for label in ('减仓','暂缓','数据待更新'):
            a['label']=label;self.assertEqual(operation(SimpleNamespace(holding=False),a),{})
        a['label']='持有';a['intraday']={'side':'sell','triggered':True}
        self.assertEqual(operation(SimpleNamespace(holding=True),a)['label'],'日内减仓信号')
        a['intraday']={};a['price_states']={'breakout':{'status':''},'reduce':{'status':'跌回突破位·待确认','breakout_valid':True}}
        self.assertEqual(operation(SimpleNamespace(holding=False),a),{})
    def test_sort_between_confirmed_and_ordinary(self):
        from intraday_trading import display_priority as rank
        a=self.make();a['operation_context']=operation(SimpleNamespace(holding=False),a)
        a['reference_current_price']=72.30
        self.assertEqual(rank(a),(0,2))
    def test_first_seen_survives_repeated_refresh(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from datetime import datetime
        import strategy_store
        from breakout_memory import observe_event
        a=self.make();stock=SimpleNamespace(code='600487',holding=False)
        with tempfile.TemporaryDirectory() as tmp,patch.object(strategy_store,'DB_PATH',Path(tmp)/'events.db'):
            a['operation_context']=operation(stock,a);observe_event(stock,a,datetime(2026,9,22,10,1))
            first=a['operation_context']['observed_at']
            a['operation_context']=operation(stock,a);observe_event(stock,a,datetime(2026,9,22,10,2))
            self.assertEqual(a['operation_context']['observed_at'],first)
