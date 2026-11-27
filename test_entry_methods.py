import unittest
from datetime import datetime
from types import SimpleNamespace
from copy import deepcopy
from entry_methods import assess
from strategy_engine import VERSION
from strategy_views import stock_explanation, entry_prices
from intraday_trading import display_priority


class EntryTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026,9,18,10,32)
        self.stock = SimpleNamespace(price=10.02,updated_at='20260918103200')
        self.f = dict(version=VERSION,bar_date='20260917',trend='上升',contract=True,shrink=True,
                      pullback_structure=dict(version=4,source='确认前低',price=10,anchor_date='20260915'))
        self.c = dict(stamp='202609181030',open=9.99,close=10.02,high=10.03,low=9.98,previous_low=9.97,day_low=9.98)
        self.e = dict(available=True,stamp='202609181030',open=10.99,close=11.04,day_low=10.8,rising=True,volume_ratio=1.3)
        self.signal = dict(stage_code=2,position_trend=dict(version=1,available=True,asof="20260917",state="holding"),strategy_features=self.f,minute_resonance={'minute_resonance':{
            'm5':dict(available=True,trade_context=self.c),
            'm15':dict(available=True,last_stamp='202609181030',rising=True,entry_evidence=self.e)}})
        self.action = dict(label='持有',levels=dict(stop=9.5,reduce=15,breakout=11,entry_max=11.1),intraday=dict(status='等待',side=''))
    def get(self): return assess(self.stock,self.signal,self.action,self.now)
    def test_left_requires_daily_structure_and_easing(self):
        p=self.get()['primary']; self.assertEqual(p['kind'],'left'); self.assertTrue(p['actionable'])
        self.f['shrink']=False
        self.assertFalse(self.get()['primary']['actionable'])
        self.f['pullback_structure']['version']=3
        self.assertEqual(self.get()['primary']['kind'],'none')
    def test_pullback_priority_over_left(self):
        self.action['intraday']=dict(side='buy',lower=9.99,upper=10.1,triggered=True)
        p=self.get()['primary']; self.assertEqual(p['kind'],'pullback'); self.assertTrue(p['actionable'])
    def test_breakout_needs_consolidation_volume_and_completed_bar(self):
        self.stock.price=11.04
        self.assertEqual(self.get()['primary']['kind'],'breakout')
        self.assertTrue(self.get()['primary']['actionable'])
        self.e['volume_ratio']=.8
        self.assertFalse(self.get()['primary']['actionable'])
        self.e['volume_ratio']=1.3;self.e['stamp']='202609181045'
        self.assertFalse(self.get()['primary']['actionable'])
        self.f['contract']=False
        self.assertEqual(self.get()['primary']['kind'],'none')
    def test_broken_pressure_is_unknown_target_not_negative_space(self):
        self.stock.price=11.04;self.action['levels']['reduce']=10.99
        p=self.get()['primary']
        self.assertEqual(p['space'],'上方空间待评估')
        self.assertEqual(p['status'],'突破上方目标待评估')
        self.assertFalse(p['actionable'])

    def test_continuous_rise_has_no_invented_price(self):
        self.stock.price=15
        self.assertEqual(self.get()['primary']['kind'],'none')
        self.assertEqual(self.get()['primary']['lower'],0)
    def test_stale_closed_risk_and_non_uptrend_block(self):
        for mode in ('quote','daily','minute','closed','stop','day_low','weak','weekly','sell'):
            with self.subTest(mode=mode):
                self.setUp()
                if mode=='quote': self.stock.updated_at='20260918093000'
                if mode=='daily': self.f['bar_date']='20260916'
                if mode=='minute': self.c['stamp']='202609181025'
                if mode=='closed': self.now=self.now.replace(hour=12)
                if mode=='stop': self.stock.price=9.4
                if mode=='day_low': self.c['day_low']=9.4
                if mode=='weak': self.action['label']='趋势转弱'
                if mode=='weekly': self.signal['position_trend']['state']='repair'
                if mode=='sell': self.action['intraday']=dict(side='sell')
                result=self.get()
                self.assertEqual(result['primary']['lower'],0)
                self.assertFalse(any(x['actionable'] for x in result['choices']))
    def test_unknown_or_small_pressure_never_qualifies(self):
        for pressure in (0,10.2,9):
            self.action['levels']['reduce']=pressure
            self.assertFalse(self.get()['primary']['actionable'])
    def test_distances_and_rendering(self):
        self.action['entry']=self.get()
        p=self.action['entry']['primary']
        self.assertAlmostEqual(p['gain_pct'],50)
        self.assertAlmostEqual(p['loss_pct'],-5)
        page=stock_explanation(False,{},self.action)
        self.assertIn('买入参考',page)
        self.assertIn('左侧试仓',page)
        self.assertNotIn('企稳：企稳观察',page)
        self.assertIn('压力',entry_prices(self.action,''))
        self.assertEqual(display_priority(self.action),(0,0))
    def test_sell_reference_preserved(self):
        self.action['intraday']=dict(side='sell',status='卖点触发',lower=10,upper=10.2,triggered=True)
        self.action['entry']=self.get()
        self.assertIn('卖出参考：10.00～10.20',stock_explanation(True,{},self.action))
        self.assertEqual(display_priority(self.action),(1,0))

if __name__=='__main__': unittest.main()
