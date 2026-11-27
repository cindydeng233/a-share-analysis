import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
import gold_holdings as g

class HoldingsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.patch=patch.object(g,'FILE',Path(self.tmp.name)/'gold.json');self.patch.start();self.addCleanup(self.patch.stop)
        self.buy=dict(token='buy',product='czbank',purpose='波段',date='2026-10-01',grams='20',amount='14000')
    def test_buy_duplicate_and_partial_full_sell(self):
        g.transact('add',self.buy);g.transact('add',self.buy)
        self.assertEqual(len(g.read()['lots']),1)
        id=g.read()['lots'][0]['id']
        g.transact('sell',dict(token='s1',id=id,date='2026-10-02',grams='5',amount='3600'))
        self.assertEqual(g.read()['lots'][0]['remaining'],'15')
        self.assertEqual(g.read()['lots'][0]['sales'][0]['pnl'],'100')
        g.transact('sell',dict(token='s2',id=id,date='2026-10-03',grams='15',amount='10350'))
        self.assertIn('已清仓',g.render());self.assertIn('-150.00',g.render())
    def test_manual_quote_and_missing_quote(self):
        g.transact('add',self.buy);self.assertIn('待录入回购价',g.render())
        id=g.read()['lots'][0]['id']
        g.transact('quote',dict(token='q',id=id,price='715',stamp='2026-10-02T12:00'))
        h=g.render();self.assertIn('+300.00元',h);self.assertIn('+2.14%',h);self.assertIn('手动报价',h)
    def test_bad_inputs_do_not_write(self):
        for field,value in [('grams','NaN'),('amount','-1'),('date','2099-01-01'),('product','fake')]:
            with self.assertRaises(ValueError):g.transact('add',dict(self.buy,**{field:value}))
        self.assertFalse(g.FILE.exists())
    def test_oversell_and_future_quote(self):
        g.transact('add',self.buy);id=g.read()['lots'][0]['id']
        with self.assertRaises(ValueError):g.transact('sell',dict(token='s',id=id,date='2026-10-02',grams='21',amount='15000'))
        with self.assertRaises(ValueError):g.transact('quote',dict(token='q',id=id,price='715',stamp='2099-10-02T12:00'))
        self.assertEqual(g.read()['lots'][0]['remaining'],'20')
    def test_corrupt_ledger_not_overwritten(self):
        g.FILE.write_text('broken')
        with self.assertRaises(ValueError):g.transact('add',self.buy)
        self.assertEqual(g.FILE.read_text(),'broken')

if __name__=='__main__':unittest.main()
