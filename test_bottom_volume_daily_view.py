import unittest
from unittest.mock import patch
from datetime import datetime
import bottom_volume_daily_view as v
class DailyTests(unittest.TestCase):
 def setUp(self):
  self.mock=patch('bottom_volume_trial.snapshot',return_value=dict(label='回踩守住｜等待转强',tone='neutral',note='等待确认'));self.mock.start();self.addCleanup(self.mock.stop)
 def test_stable_rank_and_state(self):
  p=dict(code='600001',tone='pullback',buy_state='回踩企稳',latest_close=10,stop=9,signal_low=9,signal_high=11,score=1)
  q=dict(price=8,updated_at=datetime.now().strftime('%Y%m%d%H%M%S'))
  r=v.enrich(p,q)
  self.assertEqual(v.rank(p),v.rank(r));self.assertEqual(r['buy_state'],'回踩企稳');self.assertIn('跌破',r['live_risk'])
 def test_pullback_first(self):
  a=dict(code='1',tone='pullback',score=1);b=dict(code='2',tone='right',score=100)
  self.assertEqual(sorted([b,a],key=v.rank)[0],a)
 def test_table(self):
  p=dict(code='600001',name='<测试>',tone='pullback',buy_state='回踩企稳',latest_close=10,price=10,stop=9,signal_low=9,signal_high=11,resonance_evidence=dict(version=2,pre_percentile=20,current_percentile=30),resonance_tier=1,resonance_label='资金延续｜等待转强')
  with patch.object(v,'add_form',return_value=''):
   h=v.render([v.enrich(p)],{})
  self.assertNotIn('★ 回踩企稳重点关注',h);self.assertIn('回踩守住｜等待转强',h);self.assertIn('&lt;测试&gt;',h)
  self.assertNotIn('等待 / 风险',h);self.assertIn('信号日涨幅',h)
 def test_cached_panel_cannot_keep_old_recommendations(self):
  with patch('bottom_volume_resonance.display',return_value=[]),patch('bottom_volume_resonance.status_text',return_value='等待核验'):
   h=v.refresh_panel("<section id='bottom-volume'>OLD PICKS</section><section id='holdings'>KEEP</section>")
  self.assertNotIn('OLD PICKS',h)
  self.assertIn('KEEP',h)
  self.assertIn('暂无通过同日量价与资金核验',h)
if __name__=='__main__':unittest.main()
