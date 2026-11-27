import unittest
from decimal import Decimal
from holdings_returns_view import summary, summary_html


class IncomeTests(unittest.TestCase):
    def test_partial_sale_and_closed_loss(self):
        lots=[dict(cost=10,qty=60,closed=False,sales=[dict(price=12,qty=40)],analysis=dict(price=11,stale=False)),
              dict(cost=20,qty=0,closed=True,sales=[dict(price=18,qty=10,pnl=-20)])]
        result=summary(lots)
        self.assertEqual(result['holding'],Decimal('60'))
        self.assertEqual(result['total'],Decimal('120'))

    def test_missing_not_zero(self):
        self.assertIsNone(summary([dict(cost=10,qty=100,closed=False,analysis={},sales=[])])['total'])

    def test_snapshot_valued_and_labeled(self):
        lots=[dict(cost=10,qty=100,closed=False,analysis=dict(price=11,stale=True))]
        self.assertEqual(summary(lots)['total'],Decimal('100'))
        self.assertIn('（快照）',summary_html(lots))

    def test_empty_and_closed_only(self):
        self.assertEqual(summary([])['total'],0)
        self.assertEqual(summary([dict(cost=10,qty=0,closed=True,sales=[dict(price=9,qty=10)])])['holding'],0)
