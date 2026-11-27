import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import sector_theme as theme


class CrowdingTests(unittest.TestCase):
    def test_requires_history_and_excludes_current_future(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'history.json'
            with patch.object(theme,'CROWD_HISTORY',path):
                item={'theme':'测试','amount_share':10,'updated_at':'2026-09-17 14:00:00'}
                self.assertEqual(theme.crowding_view(item)['label'],'待积累')
                samples={f'2026-08-{d:02d}':5 for d in range(1,21)}
                samples['2026-09-18']=100
                path.write_text(json.dumps({'测试':samples}),encoding='utf-8')
                self.assertEqual(theme.crowding_view(item)['label'],'高 · 100分位')
                item['amount_share']=5
                self.assertEqual(theme.crowding_view(item)['label'],'中 · 50分位')
                item['amount_share']=0
                self.assertEqual(theme.crowding_view(item)['label'],'数据不足')
