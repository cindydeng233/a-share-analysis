import unittest
from weekly_stages import classify

def rows(values): return [(str(i),v,v*1.02,v*.98,100) for i,v in enumerate(values)]
class StageTests(unittest.TestCase):
 def test_uptrend_and_normal_pullback_are_stage_two(self):
  self.assertEqual(classify(rows([10+i*.2 for i in range(70)]))['stage_code'],2)
  self.assertEqual(classify(rows([10+i*.2 for i in range(66)]+[22.7,22.5,22.3,22.1]))['stage_code'],3)
 def test_downtrend_is_stage_four(self): self.assertEqual(classify(rows([30-i*.2 for i in range(70)]))['stage_code'],4)
 def test_flat_near_ma_is_bottom_stage(self): self.assertEqual(classify(rows([20]*70))['stage_code'],1)
 def test_insufficient_history(self): self.assertEqual(classify(rows([20]*34))['stage_code'],0)
 def test_top_requires_prior_rise_and_rollover(self):
  values=[10+i*.35 for i in range(38)]+[23.3,23.0,22.7,22.4,22.1,21.8,21.5,21.2,20.9,20.6,20.3,20]
  self.assertEqual(classify(rows(values))['stage_code'],3)
if __name__=='__main__': unittest.main()
