import unittest
import tempfile
from pathlib import Path
from datetime import datetime
from unittest.mock import patch
import strategy_store as store
import weekly_plans as weekly


class WeeklyTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.mock=patch.object(store,'DB_PATH',Path(self.tmp.name)/'test.sqlite3')
        self.mock.start()
        self.now=datetime(2026,9,17,10)
        self.s=dict(weekly_close=105,ma30_week=100,high20_week=120,stage_code=2,weekly_asof='2026-09-11',
                    strategy_features=dict(stop=95,trend='上升',rising=True))

    def tearDown(self):
        self.mock.stop()
        self.tmp.cleanup()

    def structure(self,price=105,anchor='20260915',day='20260916'):
        self.s['strategy_features'].update(bar_date=day,pullback_structure=dict(price=price,source='确认前低',anchor_date=anchor,version=4))

    def test_structure_price_ignores_weekly_close(self):
        self.structure()
        self.s['weekly_close']=999
        self.assertEqual(weekly.get_plan('600001',self.s,self.now)['add'],105)
        self.s['weekly_close']=1
        self.assertEqual(weekly.get_plan('600001',self.s,self.now)['add'],105)

    def test_calendar_does_not_repeat_but_new_structure_renews(self):
        self.structure()
        p=weekly.get_plan('600001',self.s,self.now)
        weekly.transition('600001',p['id'],'notified')
        weekly.transition('600001',p['id'],'notified')
        self.assertEqual(len([e for e in store.history() if e['state']=='notified']),1)
        now=datetime(2026,9,21,10)
        self.structure(day='20260918')
        self.assertEqual(weekly.get_plan('600001',self.s,now)['id'],p['id'])
        self.structure(price=106,anchor='20260918',day='20260918')
        new=weekly.get_plan('600001',self.s,now)
        self.assertNotEqual(new['id'],p['id'])
        self.assertFalse(new['notified'])

    def test_no_support_no_weekly_close_fallback(self):
        self.assertIsNone(weekly.proposal(self.s,self.now))
        with store.connect() as db:
            weekly.table(db)
            import json
            db.execute('INSERT INTO weekly_opportunities VALUES (?,?)',('600001',json.dumps(dict(id='old',formula_version=2,add=105,stop=96,state='active'))))
        self.assertIsNone(weekly.get_plan('600001',self.s,self.now))

    def test_migration_preserves_stop_and_acknowledgement(self):
        self.structure()
        with store.connect() as db:
            weekly.table(db)
            import json
            db.execute('INSERT INTO weekly_opportunities VALUES (?,?)',('600001',json.dumps(dict(id='old',formula_version=2,add=120,stop=100,state='active',notified=True))))
        p=weekly.get_plan('600001',self.s,self.now,True)
        self.assertEqual(p['add'],105)
        self.assertEqual(p['stop'],100)
        self.assertTrue(p['notified'])

    def test_lower_structure_not_automatic_average_down(self):
        self.structure()
        old=weekly.get_plan('600001',self.s,self.now)
        self.structure(price=101,anchor='20260916')
        new=weekly.get_plan('600001',self.s,self.now)
        self.assertEqual(new['id'],old['id'])
        self.assertTrue(new['unavailable'])

    def test_new_higher_structure_can_renew_cancelled_same_week(self):
        self.structure()
        old=weekly.get_plan('600001',self.s,self.now)
        weekly.transition('600001',old['id'],'cancelled')
        self.assertEqual(weekly.get_plan('600001',self.s,self.now)['state'],'cancelled')
        self.structure(price=106,anchor='20260916')
        self.assertEqual(weekly.get_plan('600001',self.s,self.now)['state'],'active')

    def test_stale_daily_and_unconfirmed_source_rejected(self):
        self.structure(day='20260915')
        self.assertIsNone(weekly.proposal(self.s,self.now))
        self.structure()
        self.s['strategy_features']['pullback_structure']['source']='20日线辅助'
        self.assertIsNone(weekly.proposal(self.s,self.now))

    def test_repair_can_update_reference_without_relaxing_buy_confirmation(self):
        self.structure()
        old=weekly.get_plan('600001',self.s,self.now)
        self.structure(price=106,anchor='20260916')
        self.s['strategy_features'].update(trend='修复',rising=False)
        new=weekly.get_plan('600001',self.s,self.now)
        self.assertNotEqual(new['id'],old['id'])
        self.assertEqual(new['add'],106)
