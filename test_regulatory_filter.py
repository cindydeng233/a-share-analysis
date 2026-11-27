import unittest
from unittest.mock import patch
import regulatory_filter as r

class RegulatoryTests(unittest.TestCase):
    def test_inclusive_window(self):
        d={'items':[dict(code='002148',start='2026-11-25',end='2026-12-08')]}
        self.assertFalse(r.active(d,'2026-11-24'))
        self.assertIn('002148',r.active(d,'2026-11-25'))
        self.assertIn('002148',r.active(d,'2026-12-08'))
        self.assertFalse(r.active(d,'2026-12-09'))
    def test_filter_and_unavailable(self):
        d={'checked_day':r.today(),'items':[dict(code='002148',start='2020-01-01',end='2099-12-31')]}
        with patch.object(r,'read',return_value=d):
            self.assertEqual(r.eligible([{'code':'002148'},{'code':'600000'}]),[{'code':'600000'}])
        with patch.object(r,'read',return_value={}):self.assertEqual(r.eligible([{'code':'600000'}]),[])
