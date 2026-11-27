import unittest
from copy import deepcopy
from test_entry_methods import EntryTests
from price_states import evaluate
from strategy_views import entry_prices, stock_explanation

class PriceStatesTests(EntryTests):
    def test_pressure_and_breakout_confirm_independently(self):
        self.f['atr']=.2
        self.action['levels'].update(reduce=10.8,breakout=11)
        self.stock.price=11.05
        states=evaluate(self.stock,self.signal,self.action,self.now)
        self.assertEqual(states['reduce']['status'],'15分钟有效突破')
        self.assertEqual(states['breakout']['status'],'15分钟有效突破')
        self.e['volume_ratio']=.8
        self.assertEqual(evaluate(self.stock,self.signal,self.action,self.now)['breakout']['status'],'越过·待确认')
    def test_support_break_and_recovery(self):
        self.action['levels']['add']=10
        self.signal.update(stabilize_confirmed=True, stabilize_day={'low':10,'date':'20260916'},bar_date='20260917')
        self.stock.price=9.9
        self.signal['minute_resonance']['minute_resonance']['m15']['falling']=True
        self.e.update(open=10.1,close=9.9,previous_close=9.8)
        states=evaluate(self.stock,self.signal,self.action,self.now)
        self.assertEqual(states['add']['status'],'15分钟确认跌破')
        self.stock.price=10.1; self.e['close']=10.1
        self.assertEqual(evaluate(self.stock,self.signal,self.action,self.now)['add']['status'],'已收回·跌破未确认')
    def test_no_stale_or_unfinished_confirmations(self):
        self.action['levels']['breakout']=10
        self.stock.price=11
        self.e['stamp']='202609181045'
        self.assertNotIn('有效',evaluate(self.stock,self.signal,self.action,self.now)['breakout']['status'])
        self.stock.updated_at='20260918093000'
        self.assertEqual(evaluate(self.stock,self.signal,self.action,self.now)['breakout']['status'],'')
    def test_reference_order_and_compact_operation(self):
        self.action['entry']=self.get()
        self.action['price_states']=evaluate(self.stock,self.signal,self.action,self.now)
        text=entry_prices(self.action,'')
        self.assertLess(text.index('>支撑：'),text.index('>压力：'))
        self.assertLess(text.index('>压力：'),text.index('>突破：'))
        self.assertLess(text.index('>突破：'),text.index('>失效：'))
        page=stock_explanation(False,{},self.action)
        self.assertNotIn('<details',page)
        self.assertIn('>买入</p>',page)
        self.assertIn('title=',page)
if __name__=='__main__': unittest.main()
