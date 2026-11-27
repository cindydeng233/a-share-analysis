import unittest
from test_entry_methods import EntryTests
from price_states import evaluate
from strategy_views import entry_prices

class SupportDisplayTests(EntryTests):
    def test_independent_prices_colors_and_no_plan_mutation(self):
        self.signal.update(stabilize_confirmed=True,stabilize_day={'low':10.1,'date':'20260916'},bar_date='20260917')
        self.action['levels']['add']=9.7
        states=evaluate(self.stock,self.signal,self.action,self.now)
        self.assertEqual(states['add']['price'],10.1)
        self.assertEqual(states['structural']['price'],9.7)
        self.assertEqual(self.action['levels']['add'],9.7)
        self.action.update(price_states=states,reference_current_price=10.02)
        page=entry_prices(self.action,'')
        self.assertIn("class='status-down'>支撑：10.10",page)
        self.assertIn("class='structural-reference '",page)
        self.assertIn('（结构支撑：9.70',page)
        self.action['reference_current_price']=9.6
        self.assertIn("structural-reference status-down",entry_prices(self.action,''))
    def test_missing_and_misaligned_near_support(self):
        self.action['levels']['add']=9.7
        for near in ({}, {'stabilize_confirmed':True,'stabilize_day':{'low':10,'date':'20260920'},'bar_date':'20260917'}, {'stabilize_confirmed':True,'stabilize_day':{'low':10,'date':'20260916'},'bar_date':'20260918'}):
            self.signal.update(near)
            states=evaluate(self.stock,self.signal,self.action,self.now)
            self.assertEqual(states['add']['price'],0)
            self.assertEqual(states['structural']['price'],9.7)
    def test_near_without_structure(self):
        self.signal.update(stabilize_confirmed=True,stabilize_day={'low':10,'date':'20260916'},bar_date='20260917')
        self.action['price_states']=evaluate(self.stock,self.signal,self.action,self.now)
        page=entry_prices(self.action,'')
        self.assertIn('支撑：10.00',page)
        self.assertIn('结构支撑：待形成',page)
if __name__=='__main__': unittest.main()
