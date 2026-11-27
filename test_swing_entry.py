import copy
from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import swing_entry as s
from strategy_engine import VERSION


class SwingEntryTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,15,10,11)
        self.stock=SimpleNamespace(price=10.05,updated_at='20261015101100',code='sz000001')
        self.action={'levels':{'stop':9.7,'entry_max':10.15,'reduce':10.8},
                     'operation_context':{'label':'买入观察','lower':10.,'upper':10.15,'note':'初步止跌'}}
        self.signal={'strategy_features':{'version':VERSION,'bar_date':'20261014','close':10.,
                     'ma5':9.9,'previous_ma5':9.8,'previous_high':10.1,'slope20':.001,'atr':.8,'ma20':9.8,'pressure':10.6},
                     'minute_resonance':{'minute_resonance':{'m15':{'available':True,'last_stamp':'202610151000'},
                     'm5':{'entry_evidence':{'available':True,'stamp':'202610151010','day_low':9.9,'volume_ratio':1.}}}}}
        self.event={'trigger':10.,'breakout_at':'202610151000','volume_ratio':1.4,'retest':True,'retest_at':'202610151005'}

    def evaluate(self):
        with patch.object(s,'setup',return_value=self.event):
            return s.evaluate(self.stock,self.signal,self.action,self.now)

    def test_trial_and_weak_rebound(self):
        r=self.evaluate()
        self.assertEqual(r['label'],'波段试仓｜回踩承接')
        self.assertEqual(r['target'],10.6)
        self.assertEqual(r['upper'],10.15)
        self.signal['strategy_features']['slope20']=-.01
        self.assertEqual(self.evaluate()['space_hint'],'弱势反弹')

    def test_initial_stop_is_not_swing(self):
        self.signal['strategy_features']['close']=9.7
        self.assertEqual(self.evaluate()['label'],'反弹观察｜初步止跌')

    def test_target_missing_does_not_invent_or_upgrade(self):
        self.signal['strategy_features']['pressure']=0
        self.action['levels']['reduce']=9.8
        r=self.evaluate()
        self.assertEqual(r['target'],0)
        self.assertEqual(r['swing_stage'],'start')

    def test_no_retest_or_low_recovery_volume_no_trial(self):
        self.event['retest']=False
        self.assertEqual(self.evaluate()['swing_stage'],'start')
        self.event['retest']=True
        self.signal['minute_resonance']['minute_resonance']['m5']['entry_evidence']['volume_ratio']=.7
        self.assertEqual(self.evaluate()['swing_stage'],'start')

    def test_stale_and_exit_priorities(self):
        for label in ('退出风险','减仓观察','突破回落观察','暂缓买入','方向待确认'):
            self.action['operation_context']['label']=label
            self.assertIsNone(self.evaluate())
        self.action['operation_context']['label']='买入观察'
        self.stock.updated_at='20261015093000'
        self.assertIsNone(self.evaluate())

    def test_cap_never_raised_and_stop_touch_blocks(self):
        self.stock.price=10.2
        self.assertEqual(self.evaluate()['label'],'波段观察｜等待回踩')
        self.stock.price=10.05
        self.signal['minute_resonance']['minute_resonance']['m5']['entry_evidence']['day_low']=9.6
        self.assertNotIn('swing_stage',self.evaluate())

    def test_no_universal_reward_risk_gate(self):
        self.action['levels']['reduce']=10.2
        self.assertEqual(self.evaluate()['swing_stage'],'trial')

    def test_renderer_compact_tooltip_and_sort(self):
        from strategy_views import entry_explanation
        from intraday_trading import display_priority
        action=copy.deepcopy(self.action)
        action['operation_context']=self.evaluate()
        action['entry']={'primary':{}}
        html=entry_explanation(action)
        self.assertIn('首目标 10.60 · 失效 9.70',html)
        self.assertIn('title=',html)
        self.assertNotIn('<details',html)
        self.assertEqual(display_priority(action),(0,0))


class CausalSetupTests(unittest.TestCase):
    def rows(self):
        rows=[]
        for day in (12,13,14,15):
            for slot in s.SLOTS15:
                stamp=f'202610{day}{slot}'
                if stamp>'202610151000':break
                rows.append([stamp,9.95,9.96,9.99,9.94,300])
        rows[-1]=['202610151000',9.95,10.08,10.1,9.95,600]
        five=[['202610151005',10.04,10.03,10.05,10.,120],
              ['202610151010',10.03,10.08,10.09,10.02,180]]
        return {'m15':{'swing_bars':rows},'m5':{'swing_bars':five}}

    def test_real_breakout_then_distinct_retest_and_recovery(self):
        frames=self.rows();now=datetime(2026,10,15,10,11)
        result=s.setup(frames,now)
        self.assertTrue(result['retest'])
        self.assertEqual(result['trigger'],10.)
        # Future data must not alter the result before that bar closes.
        frames['m5']['swing_bars'].append(['202610151015',10.,8.,10.,8.,900])
        self.assertEqual(s.setup(frames,now),result)
        self.assertFalse(s.setup(frames,now-timedelta(minutes=5))['retest'])

    def test_volume_and_failure(self):
        frames=self.rows();now=datetime(2026,10,15,10,11)
        frames['m5']['swing_bars'][0][5]=500
        self.assertFalse(s.setup(frames,now)['retest'])
        frames['m5']['swing_bars'][0][4]=9.9
        self.assertTrue(s.setup(frames,now)['failed'])
        frames=self.rows();frames['m15']['swing_bars'][-1][5]=300
        self.assertEqual(s.setup(frames,now),{})

    def test_bad_rows_rejected(self):
        now=datetime(2026,10,15,10,11)
        bad=[['202610151005',10.,11.,10.,9.,100],
             ['202610151010',10.,10.,11.,9.,float('nan')]]
        self.assertEqual(s.valid_bars(bad,now,5),[])


if __name__=='__main__':unittest.main()
