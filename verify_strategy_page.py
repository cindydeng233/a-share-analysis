"""Offline page smoke check; market adapters are never contacted."""
from pathlib import Path
from unittest.mock import patch
import json
import app
import strategy_store
import tempfile

signals = json.loads(Path('data/intraday_signals_cache.json').read_text(encoding='utf-8'))
with tempfile.TemporaryDirectory() as folder:
    with patch.object(strategy_store,'DB_PATH',Path(folder)/'test.sqlite3'), patch.object(app,'REPORT_FILE',Path(folder)/'report.md'), patch.object(app,'update_window',return_value=False), patch.object(app,'get_intraday_context',return_value=signals):
        page = app.render_page()
assert '持仓风险' in page
assert "id='dynamic-pick'" in page
assert '三类启动观察池' in page
assert '等待触发的观察池' not in page
assert 'stock-explanation' in page
assert '买入依据（当前）' not in page
assert "<details class='price-details'>" not in page
assert "class='level-plan'" in page
assert "data-strategy='trend'" in page
assert "data-strategy='platform'" in page
assert "data-strategy='reversal'" in page
assert '最终只保留这一套选股标准' not in page
assert '动态选股（统一三倍量点火标准）' not in page
print('Home render OK; three strategy sections, anchor, risk panel and current explanatory text verified.')
