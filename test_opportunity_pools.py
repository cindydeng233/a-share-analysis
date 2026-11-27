import unittest
from unittest.mock import patch
from datetime import datetime
import opportunity_service as service
import strategy_engine as engine
from strategy_views import opportunities


class PoolTests(unittest.TestCase):
    def setUp(self):
        isolated = patch('bottom_volume_schedule.display', return_value=[])
        isolated.start()
        self.addCleanup(isolated.stop)

    def picks(self):
        return [dict(code=f'60000{i}',name=f'测试{i}',strategy=key,score=80+i,
                     relative_percentile=50,stage='蓄势观察',reason='缩量整理',
                     bar_date=engine.expected_bar_date(),close=10,stop=9,
                     trigger=10.5,entry_max=10.8,support=9.8,pressure=11)
                for key in engine.STRATEGIES for i in range(5)]

    def test_five_per_group_ranked_and_cross_group_preserved(self):
        rows=service.top_opportunities(self.picks())
        self.assertEqual(len(rows),10)
        for key in ('setup', 'reversal'):
            self.assertEqual([p['code'] for p in rows if p['strategy']==key],
                             ['600004','600003','600002','600001','600000'])

    def test_merge_is_idempotent_and_does_not_add_scores(self):
        original=self.picks()
        rows=service.top_opportunities(original)
        self.assertEqual(rows,service.top_opportunities(rows))
        merged=[p for p in rows if p['strategy']=='setup']
        self.assertEqual(merged[0]['score'],84)
        self.assertEqual(set(merged[0]['setup_tags']),{'趋势整理','平台蓄势'})
        self.assertEqual(original[0]['strategy'],'trend')

    def test_tie_strength_and_duplicate_handling(self):
        rows=self.picks()[:5]
        for p in rows:
            p['score']=80
            p['relative_percentile']=int(p['code'][-1])*10
        ranked=service.top_opportunities(rows+[rows[-1]])
        self.assertEqual([p['code'] for p in ranked],['600004','600003','600002','600001','600000'])

    def test_fewer_than_five_not_filled(self):
        self.assertEqual(len(service.top_opportunities(self.picks()[:2])),2)
        self.assertEqual(service.top_opportunities([]),[])

    def test_snapshot_and_page_include_observation_without_trial_gate(self):
        with patch.object(service,'_state',{'picks':self.picks()}), patch.object(service,'_quotes',{}):
            state=service.snapshot()
        self.assertEqual(len(state['picks']),10)
        self.assertEqual(state['candidate_counts'],dict(setup=5,reversal=5,bottom_volume=0))
        self.assertNotIn('trial_signals',state)
        page=opportunities(state)
        self.assertEqual(page.count("class='opportunity-pick'"),10)
        for name in (service.DISPLAY_STRATEGIES[k] for k in ('setup', 'reversal')):
            self.assertIn(name,page)
        self.assertIn('600000',page)
        self.assertIn('平台蓄势＋趋势整理',page)
        self.assertNotIn('今日试买信号',page)

    def test_original_rules_do_not_use_relaxed_trial_setup(self):
        f=dict(liquid=True,amount20=100000000,close=10,trigger=10.5,stop=9.5,
               trend='上升',contract=False,shrink=True,rising=True,width=.2,
               slope60=.01,divergence=False,ma20=9.8,volume_ratio=1,atr=.2)
        with patch.object(engine,'features',return_value=f):
            self.assertEqual(engine.candidates_at({}),[])
            self.assertEqual(len(engine.candidates_at({},relaxed_trial=True)),1)
            f['contract']=True
            self.assertEqual(engine.candidates_at({})[0]['strategy'],'trend')

    def test_original_platform_and_reversal_are_independent_of_uptrend(self):
        f=dict(liquid=True,amount20=100000000,close=10,trigger=10.5,stop=9.5,
               trend='修复',contract=True,shrink=False,rising=True,width=.1,
               slope60=0,divergence=True,ma20=9.8,volume_ratio=1,atr=.2)
        with patch.object(engine,'features',return_value=f):
            self.assertEqual([p['strategy'] for p in engine.candidates_at({})],['platform','reversal'])


if __name__=='__main__':
    unittest.main()
