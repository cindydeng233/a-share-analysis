import unittest
from datetime import datetime
from core233_activity import estimate,parse
from core233 import sector_decision
class Activity(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,9,22,9,41)
  self.members=[{'code':str(600001+i),'turnoverYuan':100} for i in range(10)]
  self.bars={m['code']:{d+s:100*(2 if d=='20260922' else 1) for d in ['20260917','20260918','20260921','20260922'] for s in ['0935','0940']} for m in self.members}
 def test_same_time_same_members(self):
  r=estimate(self.members,self.bars,self.now);self.assertTrue(r['available']);self.assertEqual(r['ratio'],2);self.assertEqual(r['covered'],10)
 def test_future_not_counted(self):
  for bars in self.bars.values():bars['202609221045']=99999999
  self.assertEqual(estimate(self.members,self.bars,self.now)['ratio'],2)
 def test_missing_not_zero(self):
  del self.bars['600001']['202609180940']
  r=estimate(self.members,self.bars,self.now);self.assertEqual(r['covered'],9);self.assertEqual(r['ratio'],2)
 def test_insufficient_count_or_weight(self):
  for code in ['600001','600002','600003']:del self.bars[code]['202609180940']
  self.assertFalse(estimate(self.members,self.bars,self.now)['available'])
  self.setUp();self.members[0]['turnoverYuan']=10000;del self.bars['600001']['202609180940']
  self.assertFalse(estimate(self.members,self.bars,self.now)['available'])
 def test_incomplete_first_history_day_excluded(self):
  for bars in self.bars.values():del bars['202609170935']
  self.assertFalse(estimate(self.members,self.bars,self.now)['available'])
 def test_parse_estimate_not_raw_extra_field(self):
  raw=[['202609220935',10,12,13,9,100,{},999999999],['202609220945',10,12,13,9,100]]
  r=parse(raw,self.now);self.assertEqual(r,{'202609220935':110000})
 def test_partial_checks_even_stale(self):
  b={'members':[dict(m,changePct=2) for m in self.members],'change':2,'source_stale':True,'complete':True,'quote_at':self.now.isoformat(),'activity':estimate(self.members,self.bars,self.now)}
  r=sector_decision(b,{},self.now);self.assertFalse(r['confirmed']);self.assertTrue(r['checks']['成交活跃度']);self.assertFalse(r['checks']['数据有效'])
if __name__=='__main__':unittest.main()
