import unittest
from swing_watch_view import reconcile, trend_cell, intraday_cell


class SwingViewTests(unittest.TestCase):
    def test_falling_momentum_is_weak_not_buy(self):
        result=intraday_cell({'operation_context':{'label':'等待止跌','summary':'15分钟动能仍下降，等待止跌'}})
        self.assertIn("status-down'>日内偏弱<",result)
        self.assertNotIn('>买入待确认<',result)

    def test_missing_zone_is_bad_location_not_buy(self):
        result=intraday_cell({'operation_context':{'label':'等待止跌','summary':'有效入场区间未形成或现价已离开'}})
        self.assertIn('>暂无合适买点<',result)

    def test_proximity_without_confirmation_is_not_positive(self):
        a=reconcile({'intraday':{'side':'buy','triggered':False,'lower':10,'upper':11}},10.5)
        result=intraday_cell(a)
        self.assertIn('>止跌未确认<',result)
        self.assertNotIn('买入参考：',result)

    def test_buy_wait_names_missing_condition(self):
        a = {'operation_context':{'label':'等待止跌','summary':'5分钟止跌证据不足，等待收线确认'}}
        result = intraday_cell(a)
        self.assertIn('>止跌未确认<',result)
        self.assertIn('>5分钟未止跌<',result)

    def test_new_observation_wins_over_old_sell(self):
        a = reconcile({'intraday':{'side':'sell','triggered':True,'lower':38.87,'upper':38.95},
                       'operation_context':{'label':'买入观察','tone':'neutral','lower':39,'upper':39.4}},39.21)
        result = intraday_cell(a)
        self.assertIn('>买入观察<',result)
        self.assertIn('买入参考：39.00～39.40',result)
        self.assertIn('历史卖点',result)
        self.assertNotIn('>此前卖点已离开<',result)

    def test_new_preview_wins_over_old_sell(self):
        a = reconcile({'intraday':{'side':'sell','triggered':True,'lower':38.87,'upper':38.95},
                       'early_warning':{'side':'buy','active':True,'label':'买入预警','lower':39,'upper':39.4}},39.21)
        self.assertIn('>买入预警<',intraday_cell(a))

    def test_failed_gate_does_not_upgrade_preview(self):
        a = {'reference_current_price':39.21,
             'operation_context':{'label':'等待止跌','note':'同时间量能不足或待更新'},
             'early_warning':{'side':'buy','active':True,'label':'买入预警','lower':39,'upper':39.4}}
        result=intraday_cell(a)
        self.assertIn('>数据待确认<',result)
        self.assertNotIn('买入参考：',result)

    def test_no_evidence_does_not_invent_buy_direction(self):
        self.assertIn('>方向待确认<',intraday_cell({}))

    def test_stale_context_cannot_show_new_range(self):
        a = reconcile({'operation_context':{'label':'买入观察','lower':39,'upper':40}},39.5,False)
        self.assertIn('>数据待确认<',intraday_cell(a))
        self.assertNotIn('买入参考：',intraday_cell(a))

    def test_departed_sell_is_history_and_source_unmodified(self):
        original = {'intraday': {'side':'sell','triggered':True,'lower':38.87,'upper':38.95}}
        a = reconcile(original,39.21)
        self.assertTrue(original['intraday']['triggered'])
        self.assertFalse(a['intraday']['triggered'])
        self.assertIn('此前卖点已离开',intraday_cell(a))
        self.assertNotIn('卖出参考：',intraday_cell(a))

    def test_current_sell_stays_visible(self):
        a = reconcile({'intraday':{'side':'sell','triggered':True,'lower':38.87,'upper':38.95}},38.90)
        self.assertIn('卖出参考：38.87～38.95',intraday_cell(a))

    def test_stale_does_not_execute(self):
        a = reconcile({'intraday':{'side':'buy','triggered':True,'lower':38,'upper':40}},39,False)
        self.assertIn('历史信号待确认',intraday_cell(a))
        self.assertNotIn('买入参考：',intraday_cell(a))

    def test_swing_and_divergence_only_in_trend(self):
        a = {'operation_context':{'swing':True,'swing_stage':'trial','label':'波段试仓｜回踩承接'},
             'divergence_alert':{'kind':'日线底背离已确认','side':'buy','tone':'up'}}
        self.assertIn('底背离',trend_cell(a))
        self.assertIn('波段试仓',trend_cell(a))
        self.assertNotIn('底背离',intraday_cell(a))
        self.assertNotIn('波段试仓',intraday_cell(a))

    def test_profit_requires_held_profit(self):
        a = {'position_trend':{'state':'weak'},'reference_current_price':39}
        self.assertIn('减仓观察',trend_cell(a,True,30))
        self.assertNotIn('止盈',trend_cell(a,True,40))
        self.assertIn('减仓观察',trend_cell(a,False,0))

    def test_risk_overrides_bullish_divergence(self):
        a = {'label':'退出风险','divergence_alert':{'kind':'底背离','tone':'up','side':'buy'}}
        self.assertIn('退出风险提醒',trend_cell(a,True,30))
        self.assertIn('风险退出优先',intraday_cell(a))


if __name__ == '__main__':
    unittest.main()
