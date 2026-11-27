import unittest
from pullback_structure import support


class StructureTests(unittest.TestCase):
    def bars(self):
        return [[str(i),10,10,10.2,9.8,100] for i in range(45)]

    def test_platform_requires_actual_volume_breakout(self):
        rows=self.bars()
        self.assertEqual(support(rows,'上升',9.9)['source'],'待形成')
        rows[-1]=['44',10.1,10.4,10.5,10.05,200]
        p=support(rows,'上升',9.9)
        self.assertEqual(p['source'],'前平台')
        self.assertEqual(p['price'],10.2)
        rows.append(['45',10.3,10.1,10.4,10,100])
        self.assertEqual(support(rows,'上升',9.9)['source'],'待形成')

    def test_pivot_needs_two_right_bars(self):
        rows=self.bars()
        rows[30][4]=9.3
        rows[-2][4]=9.5
        self.assertEqual(support(rows,'上升',9.9)['price'],9.3)
        rows.append(['45',10,10,10.2,9.8,100])
        self.assertEqual(support(rows,'上升',9.9)['source'],'确认前低')
        self.assertEqual(support(rows,'上升',9.9)['price'],9.5)

    def test_ordinary_lower_low_can_be_confirmed(self):
        rows=self.bars()
        rows[30][4]=9.6
        rows[40][4]=9.4
        self.assertEqual(support(rows,'上升',9.9)['price'],9.4)

    def test_downtrend_does_not_invent_support(self):
        self.assertEqual(support(self.bars(),'下降',9.9)['price'],0)

    def test_repair_and_consolidation_allowed_but_no_fallback(self):
        for trend in ('上升','整理','修复'):
            rows=self.bars()
            self.assertEqual(support(rows,trend,9.9)['price'],0)
            rows[40][4]=9.5
            self.assertEqual(support(rows,trend,9.9)['price'],9.5)
        self.assertEqual(support(rows,'下降',9.9)['price'],0)

    def test_volume_threshold_one_point_two(self):
        rows=self.bars()
        rows[-1]=['44',10.1,10.4,10.5,10.05,119]
        self.assertEqual(support(rows,'整理',9.9)['price'],0)
        rows[-1][5]=120
        self.assertEqual(support(rows,'整理',9.9)['source'],'前平台')

    def test_twenty_day_boundary_and_broken_support(self):
        rows=[[str(i),10,10,10.2,9.8,100] for i in range(100)]
        rows[80][4]=9.5
        self.assertEqual(support(rows,'修复',9.9)['price'],9.5)
        rows[80][4]=9.8
        rows[79][4]=9.5
        self.assertEqual(support(rows,'修复',9.9)['price'],0)
        rows[80][4]=9.5
        rows[-1][2]=9.4
        self.assertEqual(support(rows,'修复',9.9)['price'],0)
