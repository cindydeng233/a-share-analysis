import unittest
from holdings_exit_policy import apply

def bars(closes):
 return [(f'202609{i+1:02d}',c+.1,c+.3,c-.3,c,100) for i,c in enumerate(closes)]
class Tests(unittest.TestCase):
 def setUp(self):self.lot=dict(date='20260901',cost=8,qty=300,sales=[],analysis={})
 def result(self,p):return dict(status='持有跟踪',price=p,exit_date='',reason='')
 def test_confirm_and_done(self):
  b=bars([10]*10+[12,13,12,11,9.5]);r=apply(self.lot,b,self.result(10))
  self.assertEqual(r['status'],'止盈减仓');self.assertTrue(r['reduction_episode'])
  self.lot['sales']=[dict(date=r['reduction_episode'])]
  self.assertEqual(apply(self.lot,b,self.result(10))['status'],'本轮已减仓，继续跟踪')
 def test_loss_not_profit(self):
  self.lot['cost']=14
  self.assertEqual(apply(self.lot,bars([10]*10+[12,13,12,11,9.5]),self.result(10))['status'],'风险减仓')
 def test_observation(self):
  b=bars([10]*10+[12,13,10.5]);self.assertTrue(apply(self.lot,b,self.result(12))['status'].startswith('止盈观察'))
 def test_exit_priority(self):
  r=self.result(10);r['exit_date']='20260915';r['status']='退出条件触发'
  self.assertEqual(apply(self.lot,bars([10]*10+[12,13,12,11,9.5]),r)['status'],'退出条件触发')
 def test_recovery(self):
  self.lot['analysis']={'reduction_episode':'20260915'}
  self.assertEqual(apply(self.lot,bars([10]*10+[12,13,12,11,9.5,14]),self.result(14))['status'],'转弱缓解')
 def test_structure(self):
  b=bars([10,10,10,10,10,9,10,10,11,11,10,9,8.5]);b[-1]=('20260913',9,9.2,8.2,8.5,200)
  r=apply(self.lot,b,self.result(8.5));self.assertEqual(r['status'],'止盈减仓')
if __name__=='__main__':unittest.main()
