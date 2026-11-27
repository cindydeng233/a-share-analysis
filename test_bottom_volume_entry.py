import unittest
from unittest.mock import patch
from datetime import datetime,timedelta
import bottom_volume_entry as e

class EntryTest(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,12,14,31)
        self.p=dict(code='600001',name='<样例>',round_day='20261012',round_phase='noon',signal_date='20261012',support=10,trigger=11,stop=9.5,score=1)
        self.q=dict(price=10.1,updated_at='20261012143100')
        self.daily=[[(datetime(2026,10,11)-timedelta(days=i)).strftime('%Y%m%d'),10,10,12 if i%5==0 else 11,9,100] for i in range(80)][::-1]
        self.raw=[['202610091430',10,10,10.2,9.9,100]]
        self.m=dict(available=True,stamp='202610121430',close=10.1,open=10,low=10,previous_close=10,volume_ratio=1.4)
    def calc(self, m=None):
        with patch.object(e,'minute_evidence',side_effect=[m or self.m,dict(available=False)]):
            return e.evaluate(self.p,self.q,self.raw,[],self.daily,self.now)
    def test_failed_close_never_promotes_noon(self):
        import bottom_volume_schedule as schedule
        noon=dict(day='20261012',phase='noon',total=100,failed=0,items=[self.p])
        close=dict(day='20261012',phase='close',total=100,failed=98,items=[])
        with patch.object(schedule,'read',return_value={'latest':'20261012-close','rounds':{'20261012-noon':noon,'20261012-close':close}}):
            result=schedule.display(None)
            self.assertEqual(result,[])
    def test_pullback_priority_over_breakout(self):
        pull=dict(self.p,entry_fit=dict(ready=True,pullback_confirmed=True,risk_pct=8))
        breakout=dict(self.p,code='600002',entry_fit=dict(ready=True,risk_pct=1))
        self.assertEqual(sorted([breakout,pull],key=e.rank)[0]['code'],self.p['code'])
    def test_restricted_pullback_stays_visible(self):
        self.daily=[b[:3]+[10.13]+b[4:] for b in self.daily]
        self.raw=[['202610091430',10,10,10.1,9.9,100]]
        r=self.calc()
        self.assertFalse(r['ready']);self.assertTrue(r['pullback_confirmed'])
        self.assertEqual(r['lower'],0)
        import bottom_volume_entry_view as v
        with patch.object(v,'add_form',return_value=''):
            h=v.render([dict(self.p,entry_fit=r)],{})
        self.assertIn('重点关注 · 回踩企稳',h)
        self.assertIn('优先观察 · 1只',h)
        self.assertIn('临近压力',h)
    def test_risk_and_chase_cancel_priority(self):
        for price in (9.4,9.99,10.3):
            self.q['price']=price
            self.assertFalse(self.calc()['pullback_confirmed'])
    def test_pullback_wins_when_both_confirm(self):
        self.q['price']=11.1
        m=dict(self.m,close=11.1,open=11,low=11,previous_close=11)
        with patch.object(e,'minute_evidence',side_effect=[m,m]):
            r=e.evaluate(self.p,self.q,self.raw,[],self.daily,self.now)
        self.assertTrue(r['pullback_confirmed'])
        self.assertIn('回踩企稳',r['status'])
    def test_ready(self):
        r=self.calc();self.assertTrue(r['ready']);self.assertEqual(r['overhead'],12)
    def test_freshness_and_stop(self):
        self.q['updated_at']='20261012142000';self.assertFalse(self.calc()['ready'])
        self.q.update(updated_at='20261012143100',price=9.4)
        self.assertEqual(self.calc()['status'],'失效价已破')
    def test_no_confirmation(self):
        self.assertFalse(self.calc(dict(available=False))['ready'])
        self.assertFalse(self.calc(dict(self.m,previous_close=10.2))['ready'])
    def test_chase_clears_range(self):
        self.q['price']=10.3;r=self.calc();self.assertFalse(r['ready']);self.assertEqual(r['upper'],0)
    def test_pressure_unknown_near(self):
        self.daily=[b[:3]+[10.13]+b[4:] for b in self.daily]
        self.raw=[['202610091430',10,10,10.1,9.9,100]]
        self.assertFalse(self.calc()['ready'])
    def test_break_volume(self):
        self.q['price']=11.1
        m=dict(self.m,close=11.1,open=11.05,low=11,previous_close=11,volume_ratio=1.3)
        with patch.object(e,'minute_evidence',side_effect=[{'available':False},m]):
            self.assertTrue(e.evaluate(self.p,self.q,self.raw,[],self.daily,self.now)['ready'])
        with patch.object(e,'minute_evidence',side_effect=[{'available':False},dict(m,volume_ratio=.8)]):
            self.assertFalse(e.evaluate(self.p,self.q,self.raw,[],self.daily,self.now)['ready'])
    def test_unfinished_minute(self):
        self.assertFalse(e.minute_evidence([['202610121435',10,10.1,10.2,10,100]],self.now,5)['available'])
    def test_full_pool_sort(self):
        from opportunity_service import top_opportunities
        pool=[dict(self.p,code=str(i),strategy='bottom_volume',tone='pullback' if i==6 else 'wait',entry_fit={'ready':i==6},score=100-i) for i in range(7)]
        self.assertEqual(top_opportunities(pool)[0]['code'],'6')
    def test_render(self):
        import bottom_volume_entry_view as v
        with patch.object(v,'add_form',return_value=''):
            h=v.render([dict(self.p,entry_fit=self.calc())],{})
        self.assertIn('&lt;样例&gt;',h);self.assertIn('10.01～10.15',h)
    def test_review(self):
        self.now=datetime(2026,10,12,16);self.q['updated_at']='20261012153900'
        self.daily.append(['20261012',10,10.1,10.2,9.9,100])
        r=self.calc();self.assertTrue(r['review']);self.assertTrue(r['ready'])

if __name__=='__main__':unittest.main()
