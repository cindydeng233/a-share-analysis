import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
import strength_paper as s

class PaperTests(unittest.TestCase):
    def setUp(self):
        self.regulation=patch('regulatory_filter.read',return_value={'checked_day':__import__('regulatory_filter').today(),'items':[]})
        self.regulation.start();self.addCleanup(self.regulation.stop)
    def test_shared_schema_and_view(self):
        lot=dict(id='paper',code='002771',name='示例',signal_date='20261118',date='20261124',cost=10,qty=200,original_qty=200,sales=[])
        bars=[('20261118',9,11,8,10,100),('20261125',10,15,9,14,100)]
        s.adapt(lot,bars)
        self.assertEqual(lot['stop'],8)
        s.adapt(lot,[('20261118',9,11,7,10,100)])
        self.assertEqual(lot['stop'],8)
        lot['analysis']=dict(price=14,status='持有跟踪',tone='up',stale=False)
        with patch.object(s,'snapshot',return_value={'lots':[lot]}):html=s.render()
        self.assertIn('oh-list-row',html)
        self.assertIn('/api/strength-paper/sell',html)
        self.assertIn('/api/strength-paper/view',html)
        self.assertNotIn('/api/opportunity-holdings',html)
        self.assertIn('失效参考',html)

    def test_ledger(self):
        with tempfile.TemporaryDirectory() as t, patch.object(s,'FILE',Path(t)/'paper.json'), patch('sustained_strength.read',return_value={'items':[{'code':'002771','name':'示例','signal_date':'20261118'}]}):
            v=dict(token='a',code='002771',price='10',qty='200',date='2026-11-24')
            s.transact('add',v);s.transact('add',v)
            self.assertEqual(len(s.read()['lots']),1)
            lot=s.read()['lots'][0]
            sell=dict(token='b',id=lot['id'],price='11',qty='100',date='2026-11-24')
            with self.assertRaises(ValueError):s.transact('sell',sell)
            sell['date']='2026-11-25';s.transact('sell',sell);s.transact('sell',sell)
            self.assertEqual(s.read()['lots'][0]['qty'],100)
            sell.update(token='c',qty='200')
            with self.assertRaises(ValueError):s.transact('sell',sell)
            sell['qty']='100';s.transact('sell',sell)
            self.assertEqual(s.read()['lots'][0]['qty'],0)
            self.assertEqual(len(s.read()['lots'][0]['sales']),2)
    def test_bad_price_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as t,patch.object(s,'FILE',Path(t)/'paper.json'):
            with self.assertRaises(ValueError):s.transact('add',dict(token='x',price='nan',qty='100',date='2026-11-25'))
            s.FILE.write_text('broken')
            with self.assertRaises(ValueError):s.read()
            self.assertEqual(s.FILE.read_text(),'broken')

if __name__=='__main__':unittest.main()
