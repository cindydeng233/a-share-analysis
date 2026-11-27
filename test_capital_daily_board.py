import unittest
from unittest.mock import patch
import capital_daily_board as b
class Tests(unittest.TestCase):
 def test_daily_sign_order_and_mainboard(self):
  rows=[dict(f12=code,f62=net,f124=1794384000) for code,net in [('600001',1),('000001',20),('300001',100),('600002',-50)]]
  self.assertEqual([x['code'] for x in b.parse(rows,'inflow')],['000001','600001'])
  self.assertEqual([x['code'] for x in b.parse(rows,'outflow')],['600002'])
 def test_cached_replacement(self):
  with patch.object(b,'read',return_value={}):
   new=b.render()
   self.assertEqual(b.refresh_panel(new+'AFTER'),new+'AFTER')
   old="<div id='capital-flow' class='card signed-flow section-anchor'>OLD<style>x</style></div>AFTER"
   self.assertEqual(b.refresh_panel(old),new+'AFTER')
if __name__=='__main__':unittest.main()
