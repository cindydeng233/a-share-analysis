import unittest
from datetime import datetime
from unittest.mock import patch
import bottom_volume_trial as t
import tempfile
from pathlib import Path


class TrialTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,15,10,16)
        self.p=dict(code='600001',stop=10.,stop_date='20261008',pullback_day='20261009',pullback_date='20261012')
        self.q=dict(price=10.5,updated_at='20261015101600')
        self.daily=[['20261009',10.2,10.3,10.45,10.08,100],['20261012',10.3,10.4,10.5,10.1,100],['20261014',10.4,10.5,10.6,10.3,100]]
        self.e=dict(available=True,day_low=10.2,close=10.5,volume_ratio=1.3,stamp='202610151015')
        self.f=dict(available=True,confirmed=False)
    def result(self):
        with patch.object(t,'minute_evidence',return_value=self.e),patch.object(t,'confirm',return_value=self.f):
            return t.evaluate(self.p,self.q,self.daily,[],[],self.now)
    def test_trial_fixed_high_and_cap(self):
        r=self.result();self.assertTrue(r['actionable']);self.assertEqual(r['trigger'],10.45)
        self.assertEqual(r['upper'],10.61)
        self.q['price']=10.8
        self.assertFalse(self.result()['actionable'])
        self.assertEqual(self.result()['upper'],10.61)
    def test_requires_volume_and_closed_break(self):
        self.e['volume_ratio']=1.19;self.assertFalse(self.result()['actionable'])
        self.e['volume_ratio']=1.2;self.e['close']=10.45;self.assertFalse(self.result()['actionable'])
    def test_stale_daily_quote_and_risk_feed(self):
        self.daily.pop();self.assertIn('日线待更新',self.result()['label'])
        self.setUp();self.q['updated_at']='20261015093000';self.assertFalse(self.result()['actionable'])
        self.setUp();self.f={'available':False};self.assertFalse(self.result()['actionable'])
    def test_break_and_recovery_never_override_failure(self):
        self.f.update(confirmed=True);self.q['price']=10.6
        self.assertEqual(self.result()['label'],'有效跌破｜本次计划失效')
        self.setUp();self.daily[-1]=['20261014',10.1,9.9,10.2,9.8,100]
        self.assertEqual(self.result()['label'],'有效跌破｜本次计划失效')
    def test_spot_breach_not_called_confirmed(self):
        self.q['price']=9.99
        self.assertEqual(self.result()['label'],'跌破保护位｜暂停入场')
    def test_touch_and_missing_anchor(self):
        self.e['day_low']=10.;self.assertFalse(self.result()['actionable'])
        self.setUp();self.p['pullback_day']='20261007';self.assertFalse(self.result()['actionable'])
    def test_current_daily_bar_not_used(self):
        self.daily.append(['20261015',10.5,9.,10.6,8.9,100])
        self.assertTrue(self.result()['actionable'])
    def test_invalidation_persists_and_no_network_in_render(self):
        invalid=dict(label='有效跌破｜本次计划失效',tone='down',actionable=False,note='已确认')
        with tempfile.TemporaryDirectory() as d, patch.object(t,'FILE',Path(d)/'state.json'), patch.object(t,'_saved',None), patch.object(t._pool,'submit'), patch.object(t,'_pending',set()), patch.object(t,'evaluate',return_value=invalid):
            self.assertEqual(t.snapshot(self.p,self.q)['label'],invalid['label'])
            self.assertTrue(t.FILE.exists())
            t._saved=None
            with patch.object(t,'evaluate',return_value={'label':'回踩转强｜试仓观察','actionable':True}):
                self.assertFalse(t.snapshot(self.p,self.q)['actionable'])
    def test_real_minute_evidence(self):
        raw=[]
        from trial_signals import SLOTS15
        for day in (12,13,14,15):
            for slot in SLOTS15:
                stamp=f'202610{day}{slot}'
                if stamp>'202610151015':break
                raw.append([stamp,10.3,10.4,10.5,10.2,100])
        raw[-1]=['202610151015',10.4,10.5,10.55,10.3,130]
        five=[['202610151010',10.3,10.4,10.5,10.2,100],['202610151015',10.4,10.5,10.55,10.3,100]]
        r=t.evaluate(self.p,self.q,self.daily,raw,five,self.now)
        self.assertTrue(r['actionable'])
        raw.append(['202610151030',10.5,11.,11.1,10.4,900])
        self.assertEqual(t.evaluate(self.p,self.q,self.daily,raw,five,self.now),r)

if __name__=='__main__':unittest.main()
