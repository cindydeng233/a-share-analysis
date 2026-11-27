import unittest
from stabilization import passed
from strategy_views import stock_explanation


class ExplanationTests(unittest.TestCase):
    def test_watch_priority_promotes_stable_but_respects_risk(self):
        from strategy_views import watch_priority
        stable = dict(stabilize_score=2,stabilize_missing=['缩量'])
        self.assertLess(watch_priority(stable,{'label':'观望'}),watch_priority({}, {'label':'观望'}))
        self.assertLess(watch_priority({}, {'label':'买入条件'}),watch_priority(stable,{'label':'观望'}))
        for label in ('暂缓','回避','不追高','数据待更新'):
            self.assertGreater(watch_priority(stable,{'label':label}),3)
        self.assertEqual(watch_priority(dict(stabilize_score=2,stabilize_missing=['止跌']),{'label':'观望'}),3)

    def test_stop_falling_is_required(self):
        self.assertFalse(passed(2,['止跌']))
        self.assertTrue(passed(2,['缩量']))
        self.assertTrue(passed(2,['承接']))
        self.assertTrue(passed(3,[]))
        self.assertFalse(passed(1,['缩量','承接']))
        self.assertFalse(passed(3,None))

    def test_holding_does_not_invent_entry_or_breakout(self):
        a=dict(label='持有',tier='等待',price=10,levels={'stop':9,'breakout':11},note='等待')
        s=dict(strategy_features={'trend':'上升'},stabilize_score=2,stabilize_missing=['止跌'])
        page=stock_explanation(True,s,a)
        self.assertIn('暂未触发减仓或退出条件',page)
        self.assertNotIn('已突破',page)
        self.assertNotIn('最新收盘出现企稳信号',page)
        self.assertNotIn('买入依据',page)

    def test_watchlist_uses_cancellation_not_sell_instruction(self):
        page=stock_explanation(False,{},dict(label='观望',levels={'stop':9}))
        self.assertIn('继续观察',page)
        self.assertNotIn('减仓条件',page)

    def test_stale_data_does_not_claim_holding_safe(self):
        page=stock_explanation(True,{},dict(label='数据待更新',levels={'stop':9}))
        self.assertIn('暂不判断买卖条件',page)
        self.assertNotIn('暂未触发减仓',page)

    def test_stop_action_remains_prominent(self):
        page=stock_explanation(True,{},dict(label='止损',note='收盘失效',levels={'stop':9}))
        self.assertIn('今日动作：止损',page)
        self.assertIn('explanation-alert',page)

if __name__=='__main__':
    unittest.main()
