from __future__ import annotations

import html
import json
import os
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, time as dt_time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from quant_core import Stock, analyze, blank_stock, candidate_results, load_stocks, markdown_report as legacy_markdown_report, save_stocks
from live_quotes import apply_live_quotes, lookup_stock_name
from indices import IndexQuote, fetch_indexes
from sentiment import calculate_sentiment
from capital_rank import CapitalFlow, fetch_stock_fund_flow, fetch_sustained_capital_rank, read_sustained_capital_cache
from swing_points import fetch_swing_signals, _weekly_trade_levels
from intraday_points import fetch_intraday_signals
from youzi_tracker import fetch_youzi_tracker
from bottom_volume import formula_text as bottom_volume_formula
from bottom_volume import scan_bottom_volume
from bottom_volume import scan_status as bottom_volume_status
from bottom_volume import entry_advice as bottom_entry_advice
from sector_theme import fetch_theme_sectors, crowding_view
from concept_tags import fetch_concept_tags
import daily_pick
import opportunity_service
import core233
import core233_view
import market_warning
import triple_volume_holdings
import opportunity_holdings
import bottom_volume_schedule
import market_warning_view
import stock_search
import strategy_views
import trade_plans
import strategy_store


ROOT = Path(__file__).resolve().parent
DATA_FILE = Path(os.environ.get("QUANT_DATA_FILE", ROOT / "data" / "stocks.csv"))
REPORT_FILE = ROOT / "reports" / "latest.md"
REFRESH_SECONDS = int(os.environ.get("QUANT_REFRESH_SECONDS", "60"))
LIVE_QUOTES = os.environ.get("QUANT_LIVE", "1").lower() not in {"0", "false", "no"}
UPDATE_START = dt_time(9, 25)
UPDATE_END = dt_time(15, 0)
_LAST_MARKET_CONTEXT = None
_LAST_INTRADAY_SIGNALS = {}
STOCK_SNAPSHOT_FILE = ROOT / "data" / "market_close_snapshot.json"
MARKET_CONTEXT_FILE = ROOT / "data" / "market_context_cache.json"
INTRADAY_CACHE_FILE = ROOT / "data" / "intraday_signals_cache.json"
SHORT_TERM_CACHE_FILE = ROOT / "data" / "short_term_candidates_cache.json"


def markdown_report(results, generated_at=None, indexes=None, sentiment=None, capital_rank=None, capital_outflow=None, intraday_signals=None, youzi=None):
    base = legacy_markdown_report(results, generated_at, indexes, sentiment, capital_rank, capital_outflow, intraday_signals, youzi)
    return strategy_views.report_markdown(base, results, intraday_signals or {}, opportunity_service.snapshot())


def _pick_stop_gap(item: dict) -> str:
    """现价距止损的百分比：贴着止损容易被扫，离太远说明已经追高。"""
    price = float(item.get("price", item.get("close", 0)) or 0)
    stop = float(item.get("stop", 0) or 0)
    if price <= 0 or stop <= 0:
        return "-"
    gap = (price / stop - 1) * 100
    if gap < 1.5:
        return f"<span class='risk-flag'>{gap:+.2f}%</span>"
    if gap > 15:
        return f"<span class='muted'>{gap:+.2f}%</span>"
    return f"{gap:+.2f}%"


def _format_reference_range(signal: dict, kind: str) -> str:
    """将买入/压力参考价显示为区间，避免单点价格造成过度确定感。"""
    if not signal or not signal.get("available"):
        return "—"
    try:
        latest = float(signal.get("latest", 0) or 0)
        if kind == "buy":
            anchors = [
                float(signal.get("support", 0) or 0),
                float(signal.get("weekly_buy_point", 0) or 0),
                float(signal.get("buy_point", 0) or 0),
            ]
            anchors = [value for value in anchors if value > 0]
            if not anchors:
                return "—"
            low, high = min(anchors), max(anchors)
            # 买入区间上沿不高于现价，避免把追高价格显示成买点。
            if latest > 0:
                high = min(high, latest * 0.995)
                low = min(low, high)
            return f"{low:.2f}–{high:.2f}" if high - low >= 0.01 else f"{high:.2f}"
        pressure = float(signal.get("five_day_pressure", 0) or 0)
        if not pressure:
            pressure = float(signal.get("weekly_sell_point", 0) or signal.get("sell_point", 0) or 0)
        if pressure <= 0:
            return "—"
        # 压力区间以近5日压力为中心，给出小幅缓冲而非伪精确点位。
        return f"{pressure * 0.99:.2f}–{pressure:.2f}"
    except (TypeError, ValueError):
        return "—"


def _trade_plan_levels(signal: dict, price: float) -> dict:
    return trade_plans.structural_levels(signal)


def _action_detail(stock, signal: dict, action: dict) -> str:
    """悬停提示：写清动作口径与全部指标。"""
    parts = []
    holding = bool(getattr(stock, "holding", False))
    action_title = "今日动作" if holding else "个股状态"
    if action.get("note"):
        parts.append(f"{action_title}：{action.get('label', '')}（{action['note']}）")
    if action.get("reasons"):
        parts.append("；".join(action["reasons"]))
    levels = action.get("levels") or {}
    if levels:
        level_text = (
            "加仓参考 {add:.2f}；减仓参考 {reduce:.2f}；失效价 {stop:.2f}"
            if holding
            else "买点参考 {add:.2f}；压力参考 {reduce:.2f}；失效价 {stop:.2f}"
        )
        parts.append(
            level_text.format(
                add=_safe_float(levels.get("add")),
                reduce=_safe_float(levels.get("reduce")),
                stop=_safe_float(levels.get("stop")),
            )
        )
    if signal and signal.get("available"):
        parts.append(f"阶段：{signal.get('stage', '—')}")
        parts.append(
            "均线：MA5 {ma5:.2f}　MA10 {ma10:.2f}　MA20 {ma20:.2f}　MA60 {ma60:.2f}　年线 {ma250:.2f}".format(
                ma5=_safe_float(signal.get("ma5")),
                ma10=_safe_float(signal.get("ma10")),
                ma20=_safe_float(signal.get("ma20")),
                ma60=_safe_float(signal.get("ma60")),
                ma250=_safe_float(signal.get("ma250")),
            )
        )
        parts.append(
            "布林：上轨 {upper:.2f}　中轨 {mid:.2f}　下轨 {lower:.2f}（位置 {pos:.0f}%）".format(
                upper=_safe_float(signal.get("boll_upper")),
                mid=_safe_float(signal.get("boll_mid")),
                lower=_safe_float(signal.get("boll_lower")),
                pos=_safe_float(signal.get("boll_position")),
            )
        )
        parts.append(
            "量比 {vr:.2f}　RSI {rsi:.1f}".format(
                vr=_safe_float(signal.get("volume_ratio"), 1.0),
                rsi=_safe_float(signal.get("rsi"), 50.0),
            )
        )
        if "stabilize_score" in signal:
            marks = _stable_marks(signal.get("stabilize_missing"))
            bar_day = _month_day(signal.get("bar_date"))
            parts.append(f"企稳检查（数据截至 {bar_day} 收盘）：{marks}"
                         if bar_day else f"企稳检查：{marks}")
            day = signal.get("stabilize_day") or {}
            if signal.get("stabilize_confirmed"):
                parts.append(f"企稳日 {_month_day(day.get('date'))}：{_stable_marks(day.get('missing'))}，"
                             f"未破 {_safe_float(day.get('low')):.2f}，站上5日线")
        minute = signal.get("minute_resonance") or {}
        if minute.get("available"):
            parts.append(f"日内共振：{minute.get('label', '未共振')}")
    if holding and getattr(stock, "holding_cost", 0):
        parts.append(f"持仓 {stock.holding_qty:g} 股，成本 {stock.holding_cost:.2f}")
    parts.append("口径：关键价位由已收盘结构生成并保存；失效位为近6日低点减0.35倍ATR，持仓保护位不自动下调；盘中破位与收盘确认分开标记")
    return "；".join(part for part in parts if part)


_STABILIZE_ITEMS = ("止跌", "缩量", "承接")


def _stable_marks(missing_names) -> str:
    """把企稳三条画成「止跌✓ 缩量✗ 承接✓」。"""
    missing = {str(name) for name in (missing_names or [])}
    return " ".join(f"{name}{'✗' if name in missing else '✓'}" for name in _STABILIZE_ITEMS)


def _month_day(value) -> str:
    """20260916 / 2026-09-16 → 09/16。"""
    text = str(value or "").replace("-", "")[:8]
    return f"{text[4:6]}/{text[6:8]}" if len(text) == 8 else ""


def _stabilize_low(signal: dict) -> float:
    """企稳已确认时返回企稳日最低价，否则 0；它比失效价近得多，是真正的结构参考位。"""
    if not signal or not signal.get("stabilize_confirmed"):
        return 0.0
    return _safe_float((signal.get("stabilize_day") or {}).get("low"))


def _stabilize_broken_intraday(signal: dict, price: float) -> bool:
    """现价已跌破企稳日最低价：结构在盘中先破了，还没被收盘确认。"""
    low = _stabilize_low(signal)
    return low > 0 and price > 0 and price < low


def _stabilize_passed(signal: dict) -> bool:
    """买入闸门：企稳必须「止跌达标，且缩量/承接至少一条」。

    来自 research_stabilize.py 的 1500 只样本回测：原来的「三条满足两条」口径
    10 日均收益 +0.46%，几乎等于不筛选（+0.40%）；改成止跌必需后升到 +0.57%。
    「企稳已确认」反而只有 +0.33%，所以只做展示，不参与判定。
    """
    if not signal or "stabilize_score" not in signal:
        return False
    from stabilization import passed
    return passed(int(signal.get('stabilize_score') or 0), signal.get('stabilize_missing'))


def _stabilize_note(signal: dict, price: float = 0.0) -> str:
    """企稳状态一句话：企稳日、止跌/缩量/承接达标情况、数据截止日、离企稳低点还有多少。

    口径说明：信号用的最后一根日线是最近一根「已收盘」K线（盘中不含当天），
    所以「企稳日 09/15」是确认起算日，数据实际截至下一根已收盘K线收盘。
    """
    if not signal or "stabilize_score" not in signal:
        return "等待企稳信号"
    score = int(signal.get("stabilize_score") or 0)
    bar_day = _month_day(signal.get("bar_date"))
    bar_text = f"{bar_day} 收盘" if bar_day else "最新收盘"
    if signal.get("stabilize_confirmed"):
        day = signal.get("stabilize_day") or {}
        low = _safe_float(day.get("low"))
        head = f"企稳日 {_month_day(day.get('date'))}：{_stable_marks(day.get('missing'))}"
        if low > 0:
            head += f"，未破 {low:.2f}"
        head += f"；数据截至 {bar_text}"
        if _stabilize_broken_intraday(signal, price):
            drop = (1 - price / low) * 100
            return (f"企稳已破（盘中现价 {price:.2f} 低于企稳日低点 {low:.2f} 约 {drop:.1f}%，"
                    f"未收盘确认），等收盘确认")
        gap = f"，距企稳低点 {(price / low - 1) * 100:+.1f}%" if low > 0 and price > 0 else ""
        return f"企稳已确认（{head}）{gap}"
    missing = [str(name) for name in (signal.get("stabilize_missing") or [])]
    marks = _stable_marks(signal.get("stabilize_missing"))
    if _stabilize_passed(signal):
        detail = "三条全满足" if not missing else f"还差{'、'.join(missing)}"
        return f"企稳信号已现（{bar_text}：{marks}，{detail}），等次日不破当日低点确认"
    if score >= 1:
        return f"等待企稳信号（{bar_text}：{marks}，还差：{'、'.join(missing)}）"
    return f"等待企稳信号（{bar_text}：{marks}，三条均未出现）"


def _daily_action(stock, result: dict, signal: dict) -> dict:
    from entry_methods import assess
    action = trade_plans.action(stock, signal)
    action["entry"] = assess(stock, signal, action)
    import early_warning
    action["early_warning"] = early_warning.evaluate(stock, signal, action)
    action["early_warning"]["last_event"] = early_warning.remember(stock.code, action["early_warning"])
    from price_states import evaluate
    action["price_states"] = evaluate(stock, signal, action)
    import breakout_memory
    action["price_states"] = breakout_memory.apply(stock, signal, action, action["price_states"])
    import breakout_warning
    action["breakout_warning"] = breakout_warning.evaluate(stock, signal, action)
    action["operation_context"] = breakout_memory.operation(stock, action)
    import observation_rules
    observation_rules.apply(stock, signal, action)
    import swing_entry
    swing_entry.apply(stock, signal, action)
    breakout_memory.observe_event(stock, action)
    import early_t
    action["early_t"] = early_t.evaluate(stock, signal, action)
    from ma5_trend import display as ma5_display
    action["short_trend"] = ma5_display(stock, signal)
    from position_trend import current as position_current
    action["position_trend"] = position_current(signal)
    from daily_divergence import evaluate as divergence_alert
    action["divergence_alert"] = divergence_alert(stock, signal, action)
    action["reference_current_price"] = float(stock.price or 0)
    import display_last_good
    for component in ('intraday','intraday_observation','entry','short_trend','position_trend','early_t'):
        if isinstance(action.get(component),dict):
            action[component]=display_last_good.preserve('watch-part:'+stock.code+':'+str(stock.holding)+':'+component,action[component])
    action = display_last_good.preserve('watch:'+stock.code+':'+str(stock.holding), action)
    from swing_watch_view import reconcile
    from strategy_engine import quote_fresh
    fresh = quote_fresh(stock.updated_at, datetime.now())
    action = reconcile(action, float(stock.price or 0), fresh)
    action['display_quote_fresh'] = fresh
    import intraday_volume_action
    action['volume_action'] = intraday_volume_action.evaluate(stock, signal)
    action['rebound_minutes'] = (((signal.get('minute_resonance') or {}).get('minute_resonance') or {}).get('m5') or {}).get('trade_context') or {}
    from rebound_state import attach
    attach(action, stock.code)
    return action


def update_window(now: datetime | None = None) -> bool:
    """仅在工作日 09:25（含）至 15:00（含）更新市场数据。"""
    current = now or datetime.now()
    from strategy_engine import is_trading_day
    return is_trading_day(current) and UPDATE_START <= current.time() <= UPDATE_END


def _save_json(path: Path, payload) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Concurrent page requests must not interleave writes to the same cache.
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=path.name+".", suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                json.dump(payload, handle, ensure_ascii=False)
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    except OSError:
        pass


def _load_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def _save_stock_snapshot(stocks):
    _save_json(STOCK_SNAPSHOT_FILE, [stock.__dict__ for stock in stocks])


def _load_stock_snapshot():
    payload = _load_json(STOCK_SNAPSHOT_FILE)
    if not isinstance(payload, list):
        return []
    stocks = []
    for item in payload:
        try:
            stocks.append(Stock(**item))
        except (TypeError, ValueError):
            continue
    return stocks


def _sync_holdings_from_csv(csv_stocks, snapshot_stocks):
    """以 CSV 中的持仓字段为准，其余行情字段继续沿用快照。"""
    snapshot_by_code = {stock.code: stock for stock in snapshot_stocks}
    merged = []
    for stock in csv_stocks:
        cached = snapshot_by_code.get(stock.code)
        if cached is None:
            merged.append(stock)
            continue
        row = Stock(**cached.__dict__)
        row.holding_qty = stock.holding_qty
        row.holding_cost = stock.holding_cost
        merged.append(row)
    return merged


def _save_market_context(context):
    indexes, sentiment, capital_rank, capital_outflow = context
    _save_json(MARKET_CONTEXT_FILE, {
        "capital_mode": "sustained_3d",
        "indexes": [item.__dict__ for item in indexes],
        "sentiment": sentiment,
        "capital_rank": [item.__dict__ for item in capital_rank],
        "capital_outflow": [item.__dict__ for item in capital_outflow],
    })


def _load_market_context():
    payload = _load_json(MARKET_CONTEXT_FILE)
    if not isinstance(payload, dict):
        return None
    try:
        capital_rank = ([CapitalFlow(**item) for item in payload.get("capital_rank", [])]
                        if payload.get("capital_mode") == "sustained_3d"
                        else read_sustained_capital_cache("inflow"))
        capital_outflow = ([CapitalFlow(**item) for item in payload.get("capital_outflow", [])]
                           if payload.get("capital_mode") == "sustained_3d"
                           else read_sustained_capital_cache("outflow"))
        return (
            [IndexQuote(**item) for item in payload.get("indexes", [])],
            payload.get("sentiment") or {},
            capital_rank,
            capital_outflow,
        )
    except (TypeError, ValueError):
        return None
BATCH_SCRIPT = """<script>
(function(){var key='quant-scroll-y';if(!location.hash){var y=sessionStorage.getItem(key);if(y)setTimeout(function(){window.scrollTo(0,parseInt(y,10)||0);},0);}var save=function(){sessionStorage.setItem(key,String(window.scrollY||window.pageYOffset||0));};window.addEventListener('scroll',function(){clearTimeout(window.__quantSave);window.__quantSave=setTimeout(save,120);},{passive:true});window.addEventListener('beforeunload',save);var links=Array.from(document.querySelectorAll('.side-nav a[href^="#"]'));var sections=Array.from(document.querySelectorAll('.section-anchor'));var activate=function(id){links.forEach(function(a){var on=a.getAttribute('href')==='#'+id;a.classList.toggle('active',on);var parent=a.closest('details');if(on&&parent)parent.open=true;});};if('IntersectionObserver' in window){var io=new IntersectionObserver(function(entries){var hit=entries.filter(function(e){return e.isIntersecting;}).sort(function(a,b){return b.intersectionRatio-a.intersectionRatio;})[0];if(hit)activate(hit.target.id);},{rootMargin:'-18% 0px -65% 0px',threshold:[0,.2,.5]});sections.forEach(function(s){io.observe(s);});}links.forEach(function(a){a.addEventListener('click',function(){activate(a.getAttribute('href').slice(1));});});})();
var lookupTimer;
function lookupName(value){clearTimeout(lookupTimer);var code=value.replace(/\\D/g,'');var status=document.getElementById('name-status');if(code.length!==6){if(status)status.textContent='';return;}if(status)status.textContent='查询中…';lookupTimer=setTimeout(function(){fetch('/api/lookup?code='+encodeURIComponent(code)).then(function(response){return response.json();}).then(function(data){var name=document.getElementById('add-name');if(data.name&&name&&!name.value)name.value=data.name;if(status)status.textContent=data.name?'已识别：'+data.name:'未找到名称';}).catch(function(){if(status)status.textContent='查询失败，可手动填写';});},250);}
function toggleAll(source){document.querySelectorAll('.select-stock').forEach(function(box){box.checked=source.checked;});updateSelectedCount();}
function updateSelectedCount(){var n=document.querySelectorAll('.select-stock:checked').length;document.getElementById('selected-count').textContent='已选 '+n+' 只';}
function filterWatchlist(value){var q=(value||'').trim().toLowerCase();document.querySelectorAll('#watchlist-table tbody tr.watchlist-row').forEach(function(row){row.style.display=!q||((row.dataset.search||'').toLowerCase().indexOf(q)>=0)?'':'none';});var empty=document.getElementById('watchlist-no-match');if(empty){var visible=Array.from(document.querySelectorAll('#watchlist-table tbody tr.watchlist-row')).some(function(row){return row.style.display!=='none';});empty.style.display=visible?'none':'';}}

function prepareBatchDelete(){var codes=Array.from(document.querySelectorAll('.select-stock:checked')).map(function(box){return box.value;});if(!codes.length){alert('请先选择要删除的股票');return false;}if(!confirm('确认删除选中的 '+codes.length+' 只股票？')){return false;}document.getElementById('batch-delete-codes').value=codes.join(',');return true;}
function sortCapitalTable(header){var table=header.closest('table');if(!table)return;var headers=Array.from(table.querySelectorAll('thead th'));var index=headers.indexOf(header);if(index<0)return;var ascending=header.dataset.order!=='asc';headers.forEach(function(item){delete item.dataset.order;});header.dataset.order=ascending?'asc':'desc';var body=table.tBodies[0];if(!body)return;var rows=Array.from(body.querySelectorAll('tr')).filter(function(row){return row.children.length===headers.length;});rows.sort(function(a,b){var av=a.children[index].dataset.sortValue||a.children[index].textContent.trim();var bv=b.children[index].dataset.sortValue||b.children[index].textContent.trim();if(header.dataset.type==='number'){av=parseFloat(av);bv=parseFloat(bv);if(isNaN(av))av=-Infinity;if(isNaN(bv))bv=-Infinity;}else{av=String(av);bv=String(bv);}if(av===bv)return 0;return (av>bv?1:-1)*(ascending?1:-1);});rows.forEach(function(row,position){body.appendChild(row);if(row.children[0]){row.children[0].textContent=position+1;row.children[0].dataset.sortValue=position+1;}});}
document.addEventListener('click',function(event){var header=event.target.closest('th.sortable');if(header)sortCapitalTable(header);});
// 持仓表的买入/卖出/动作列由服务端直接输出，避免动态插入造成表头与数据行错位。
document.addEventListener('change',function(event){if(event.target.classList.contains('select-stock'))updateSelectedCount();});
</script>"""


def get_results():
    active = update_window()
    stocks = load_stocks(DATA_FILE)
    if active:
        if LIVE_QUOTES:
            stocks, _ = apply_live_quotes(stocks)
        _save_stock_snapshot(stocks)
    else:
        snapshot = _load_stock_snapshot()
        stocks = _sync_holdings_from_csv(stocks, snapshot) if snapshot else stocks
    return analyze(stocks)


def get_market_context(results):
    global _LAST_MARKET_CONTEXT
    if not update_window():
        if _LAST_MARKET_CONTEXT is not None:
            return _LAST_MARKET_CONTEXT
        cached = _load_market_context()
        if cached is not None:
            _LAST_MARKET_CONTEXT = cached
            return cached
        return [], calculate_sentiment(results, []), [], []
    indexes = fetch_indexes()
    sentiment = calculate_sentiment(results, indexes)
    # 历史核验交给后台，页面读取最近完整快照，避免资金接口拖慢整页。
    capital_rank = read_sustained_capital_cache("inflow")[:10]
    capital_outflow = read_sustained_capital_cache("outflow")[:10]
    _LAST_MARKET_CONTEXT = (indexes, sentiment, capital_rank, capital_outflow)
    _save_market_context(_LAST_MARKET_CONTEXT)
    return _LAST_MARKET_CONTEXT


def enrich_capital_context(results, capital_rank, capital_outflow):
    """逐股补齐当前/5日/超大单资金；持续排行的累计额不能冒充当前额。"""
    if update_window() and results:
        with ThreadPoolExecutor(max_workers=min(8, len(results))) as pool:
            futures = {pool.submit(fetch_stock_fund_flow, result["stock"].code): result["stock"] for result in results}
            try:
                for future in as_completed(futures, timeout=22):
                    stock = futures[future]
                    try:
                        flow = future.result()
                    except Exception:
                        continue
                    if not flow.get("flow_available"):
                        continue
                    stock.main_net_inflow = float(flow.get("main_net_inflow", 0) or 0)
                    stock.main_net_ratio = float(flow.get("main_net_ratio", 0) or 0)
                    stock.five_day_main_net = float(flow.get("five_day_main_net", 0) or 0)
                    stock.super_large_net = float(flow.get("super_large_net", 0) or 0)
            except TimeoutError:
                pass
        _save_stock_snapshot([result["stock"] for result in results])
    return analyze([result["stock"] for result in results])


def get_intraday_context(results):
    global _LAST_INTRADAY_SIGNALS
    if not _LAST_INTRADAY_SIGNALS:
        cached = _load_json(INTRADAY_CACHE_FILE)
        if isinstance(cached, dict):
            _LAST_INTRADAY_SIGNALS = cached
    if update_window():
        # 使用已收盘日线的慢速波段信号，避免 5 分钟线造成动作频繁跳变。
        import background_fetch, swing_points, intraday_points
        stocks = [r['stock'] for r in results]
        fresh = background_fetch.collect('daily', stocks, swing_points._calculate, lambda s:(s.code,s.price))
        minute = background_fetch.collect('minute', stocks, intraday_points._calculate,
            lambda s:(s.code,s.price,s.ma20,s.ma60,s.main_net_ratio))
        for code, signal in fresh.items():
            old = _LAST_INTRADAY_SIGNALS.get(code, {})
            if not signal.get('available') and old:
                continue
            signal = dict(signal)
            signal['minute_resonance'] = minute.get(code) or old.get('minute_resonance', {})
            _LAST_INTRADAY_SIGNALS[code] = signal
        for code, value in minute.items():
            _LAST_INTRADAY_SIGNALS.setdefault(code, {})['minute_resonance'] = value
        if fresh or minute:
            _save_json(INTRADAY_CACHE_FILE, _LAST_INTRADAY_SIGNALS)
    elif not _LAST_INTRADAY_SIGNALS:
        cached = _load_json(INTRADAY_CACHE_FILE)
        # 兼容升级前的 5 分钟缓存：没有 stage 字段时不再把旧日内信号冒充波段信号。
        if isinstance(cached, dict) and any(isinstance(value, dict) and "stage" in value for value in cached.values()):
            _LAST_INTRADAY_SIGNALS = cached
    from strategy_engine import expected_bar_date, VERSION
    missing = [r["stock"] for r in results
               if ((_LAST_INTRADAY_SIGNALS.get(r["stock"].code) or {}).get("strategy_features") or {}).get("version") != VERSION
               or ((_LAST_INTRADAY_SIGNALS.get(r['stock'].code) or {}).get('daily_divergence') or {}).get('version') != 3
               or ((_LAST_INTRADAY_SIGNALS.get(r['stock'].code) or {}).get('wave_focus') or {}).get('version') != 2
               or (((_LAST_INTRADAY_SIGNALS.get(r['stock'].code) or {}).get('position_trend') or {}).get('stages') or {}).get('lifecycle_revision') != 4
               or ((_LAST_INTRADAY_SIGNALS.get(r['stock'].code) or {}).get('ma5_trend') or {}).get('version') != 1
               or (_LAST_INTRADAY_SIGNALS.get(r['stock'].code) or {}).get('stabilize_version') != 2
               or (_LAST_INTRADAY_SIGNALS.get(r['stock'].code) or {}).get('stage_version') != 3
               or not (_LAST_INTRADAY_SIGNALS.get(r['stock'].code) or {}).get('weekly_asof')
               or (((_LAST_INTRADAY_SIGNALS.get(r['stock'].code) or {}).get('strategy_features') or {}).get('pullback_structure') or {}).get('version') != 4
               or str((_LAST_INTRADAY_SIGNALS.get(r["stock"].code) or {}).get("bar_date", "")) != expected_bar_date()]
    if missing and not update_window():
        fetched = fetch_swing_signals(missing)
        for code, item in fetched.items():
            previous = _LAST_INTRADAY_SIGNALS.get(code) or {}
            if previous.get('minute_resonance') and not item.get('minute_resonance'):
                item = dict(item, minute_resonance=previous['minute_resonance'])
                fetched[code] = item
        _LAST_INTRADAY_SIGNALS.update(fetched)
        _save_json(INTRADAY_CACHE_FILE, _LAST_INTRADAY_SIGNALS)
    return _LAST_INTRADAY_SIGNALS


def get_short_term_context():
    """集合竞价短线候选仅在交易时段扫描，盘后展示最近一次结果。"""
    if update_window():
        return fetch_short_term_candidates(20)
    payload = _load_json(SHORT_TERM_CACHE_FILE)
    return payload if isinstance(payload, list) else []


def get_youzi_context():
    """游资龙虎榜仅在盘中/盘后按缓存策略读取；盘后保留最近一次数据。"""
    # 模块内部 5 分钟缓存，避免页面自动刷新时重复请求东财接口。
    return fetch_youzi_tracker(force=False, allow_network=update_window())


def _bottom_state_title(item: dict) -> str:
    """说明底部三倍量买点状态的触发依据。"""
    tone = str(item.get("tone", ""))
    signal_low = float(item.get("signal_low", 0) or 0)
    signal_high = float(item.get("signal_high", 0) or 0)
    if tone == "broken":
        return f"{item.get('broken_date', '')} 收盘价跌破止损 {float(item.get('stop', 0) or 0):.2f}，按计划离场；若后续重新走强需重新评估。"
    if tone == "pullback":
        support = float(item.get('pullback_support', 0) or 0)
        return f"{item.get('pullback_date', '')} 回踩未破箱体上沿/突破日低点（支撑 {support:.2f}）并缩量企稳，回踩企稳买点成立。"
    if tone == "right":
        return f"{item.get('right_date', '')} 突破三倍量当日最高价 {signal_high:.2f}，右侧买点成立；止损改用突破日最低价与动态止损的较高者。"
    if tone == "left":
        return f"{item.get('left_date', '')} 出现回调且收盘价未破三倍量当日最低价 {signal_low:.2f}，左侧买点成立。"
    return f"信号日之后尚未出现回调或突破；左侧需回调不破 {signal_low:.2f}，右侧需突破 {signal_high:.2f}。"


def _bottom_levels_html(item: dict) -> str:
    """买点参考：统一成「标签 + 数值 + 备注」的紧凑两行结构。"""
    signal_low = float(item.get('signal_low', 0) or 0)
    signal_high = float(item.get('signal_high', 0) or 0)
    if str(item.get('tone', '')) == 'pullback':
        rows = [("回踩不破", float(item.get('pullback_support', 0) or 0), "缩量企稳"),
                ("右侧突破", signal_high, "")]
    else:
        rows = [("左侧回调", signal_low, ""), ("右侧突破", signal_high, "")]
    parts = []
    for key, value, note in rows:
        note_html = f"<span class='lv-n'>{note}</span>" if note else ""
        parts.append(f"<span class='lv'><span class='lv-k'>{key}</span>"
                     f"<b class='lv-v'>{value:.2f}</b>{note_html}</span>")
    return "".join(parts)


def _bottom_price_note(item: dict) -> str:
    price, stop = float(item.get("price", 0) or 0), float(item.get("stop", 0) or 0)
    if price <= 0 or stop <= 0:
        return "最近收盘价"
    gap = (price / stop - 1) * 100
    return f"已破止损 {gap:+.2f}%" if gap < 0 else f"距止损 {gap:+.2f}%"


def _bottom_price_html(item: dict) -> str:
    """现价列：盘中显示实时价与今日涨跌幅，非交易时段退回最近一根已收盘K线的涨跌幅。"""
    price = float(item.get("price", 0) or 0)
    live = _safe_float(item.get("change_pct"), None)
    latest = _safe_float(item.get("latest_gain_pct"), None)
    parts = [f"{price:.2f}"]
    if live is not None:
        tone = "up" if live > 0 else ("down" if live < 0 else "muted")
        updated = html.escape(str(item.get("quote_updated_at", "")))
        title = html.escape("今日实时涨跌幅＝现价 / 昨收 - 1" + (f"；行情时间 {updated}" if updated else ""))
        parts.append(f"<span class='{tone}' title='{title}'>今日 {live:+.2f}%</span>")
    elif latest is not None:
        tone = "up" if latest > 0 else ("down" if latest < 0 else "muted")
        day = html.escape(str(item.get("latest_date", "")) or "上一交易日")
        title = html.escape(f"非交易时段，展示最近一根已收盘K线（{day}）相对其前一交易日的涨跌幅")
        parts.append(f"<span class='{tone} bottom-sub' title='{title}'>{day} 收盘 {latest:+.2f}%</span>")
    parts.append(f"<span class='muted bottom-sub'>{_bottom_price_note(item)}</span>")
    return "".join(parts)


def _keep_parens_together(text: str) -> str:
    """把「（……）」整体包成不可断行，避免风险提示被拆到两行。"""
    parts = str(text).split("（")
    rendered = html.escape(parts[0])
    for chunk in parts[1:]:
        segment, sep, rest = chunk.partition("）")
        if sep:
            rendered += f"<span class='nb'>（{html.escape(segment)}）</span>" + html.escape(rest)
        else:
            rendered += html.escape("（" + chunk)
    return rendered


def _bottom_action_note(advice: dict) -> str:
    """买点状态下方的今日动作：可入场 / 等回踩 / 等企稳 / 等买点成立。"""
    text = str(advice.get("text", "") or "")
    if not text:
        return ""
    tone = {"可入场": "bottom-ready", "等回踩": "bottom-chase", "等企稳": "bottom-tight"}.get(
        str(advice.get("label", "")), "bottom-wait"
    )
    return (
        f"<span class='{tone} bottom-sub' title='{html.escape(str(advice.get('detail', '')))}'>"
        f"{_keep_parens_together(text)}</span>"
    )


def _bottom_macd_html(item: dict) -> str:
    note = html.escape(str(item.get("macd_note", "MACD数据不足")))
    if not item.get("macd_available"):
        return f"<span class='muted'>{note}</span>"
    tone = "divergence-yes" if item.get("macd_bullish_divergence") else (
        "indicator-buy" if item.get("macd_golden_cross") or item.get("macd_hist_rising") else "muted"
    )
    dif = float(item.get("macd_dif", 0) or 0)
    dea = float(item.get("macd_dea", 0) or 0)
    hist = float(item.get("macd_hist", 0) or 0)
    return (
        f"<span class='{tone}'>{note}</span>"
        f"<span class='muted bottom-sub'>DIF {dif:+.3f} / DEA {dea:+.3f} / 柱 {hist:+.3f}</span>"
    )


def _bottom_row_html(item: dict, rank: int, advice: dict, top_pick_rank: int = 0) -> str:
    """榜单单行：名次 + 股票 + 信号数据 + 今日动作，列数与表头一致。"""
    badge = f"<b class='bottom-rank{' rank-first' if top_pick_rank else ''}'>{rank}</b>"
    tag = f"<b class='bottom-first-tag'>买入优选{top_pick_rank}</b>" if top_pick_rank else ""
    state_class = {"pullback": "bottom-pullback", "right": "bottom-right", "left": "bottom-left", "wait": "bottom-wait"}.get(
        str(item.get("tone", "")), "bottom-wait"
    )
    return (
        f"<tr><td class='stock-cell'><span class='bottom-code'>{badge}{html.escape(str(item.get('code', '')))}</span>"
        f"<span>{html.escape(str(item.get('name', '')))}{tag}</span></td>"
        f"<td>{html.escape(str(item.get('signal_date', '')))}<span class='muted bottom-sub'>T+{int(item.get('days_since', 0) or 0)}</span></td>"
        f"<td class='bottom-ratio'>{float(item.get('volume_ratio', 0) or 0):.2f}x</td>"
        f"<td class='bottom-ratio' title='箱体上沿 {float(item.get('box_high', 0) or 0):.2f}，箱体宽度 {float(item.get('box_width_pct', 0) or 0):.1f}%'>{float(item.get('box_breakout_pct', 0) or 0):+.1f}%<span class='muted bottom-sub'>{float(item.get('box_high', 0) or 0):.2f}</span></td>"
        f"<td class='up' title='信号日当天收盘涨幅（相对前一交易日，不复权），不是今天的涨跌幅；今天的实时涨跌幅见“现价”列'>{float(item.get('gain_pct', 0) or 0):+.2f}%</td>"
        f"<td title='信号日收盘 {float(item.get('signal_close', 0) or 0):.2f}；MA60 {float(item.get('ma60', 0) or 0):.2f}；信号日收盘处于近 250 个交易日收盘价的第 {float(item.get('position_250', 0) or 0):.0f} 分位（用于过滤高位放量）'>{float(item.get('position_250', 0) or 0):.0f} 分位<span class='muted bottom-sub'>MA60 {float(item.get('ma60', 0) or 0):.2f}</span></td>"
        f"<td>{_bottom_macd_html(item)}</td>"
        f"<td class='{state_class}' title='{html.escape(_bottom_state_title(item))}'>{html.escape(str(item.get('buy_state', '')))}"
        f"{_bottom_action_note(advice)}</td>"
        f"<td class='bottom-levels'>{_bottom_levels_html(item)}</td>"
        f"<td class='bottom-stop' title='{html.escape('止损定义K线：' + str(item.get('stop_date', '')) + '；口径：' + str(item.get('stop_basis', '')))}'>{float(item.get('stop', 0) or 0):.2f}<span class='muted bottom-sub'>{html.escape(str(item.get('stop_basis', ''))[:8])}</span></td>"
        f"<td>{_bottom_price_html(item)}</td>"
        f"<td>{_bottom_flow_html(item)}</td></tr>"
    )


def _bottom_flow_html(item: dict) -> str:
    if not item.get("flow_available"):
        return "<span class='muted'>暂不可用</span>"
    current = float(item.get("main_net_inflow", 0) or 0) / 1e8
    five = float(item.get("five_day_main_net", 0) or 0) / 1e8
    tone = "up" if current > 0 else "down"
    return f"<span class='{tone}'>{current:+.2f} 亿</span><span class='muted bottom-sub'>近5日 {five:+.2f} 亿</span>"


def _bottom_conclusion_html(candidates: list[dict], tier_counts=None) -> str:
    """板块顶部结论：列出最多三只可入场优选，以及推荐位附近还有哪些在等。"""
    advices = [bottom_entry_advice(x) for x in candidates]
    ready = [(x, a) for x, a in zip(candidates, advices) if int(a.get("tier", 0) or 0) == 3]
    tier_two = [(x, a) for x, a in zip(candidates, advices) if int(a.get("tier", 0) or 0) == 2]
    pending = [x for x, a in zip(candidates, advices) if int(a.get("tier", 0) or 0) == 1]

    def label(x: dict) -> str:
        return f"{x.get('code', '')} {x.get('name', '')}".strip()

    if ready:
        picks = []
        for rank, (item, advice) in enumerate(ready[:3], 1):
            flow = ""
            if item.get("flow_available"):
                flow = f"，主力当日 {float(item.get('main_net_inflow', 0) or 0) / 1e8:+.2f} 亿"
            picks.append(
                f"第{rank}名 {label(item)}：{advice['text']}，止损 {float(item.get('stop', 0) or 0):.2f}{flow}"
            )
        main = f"今天可入场优选共 {len(ready)} 只，显示前三名：" + "；".join(picks) + "。"
    elif tier_two:
        first, advice = tier_two[0]
        main = (
            f"今天没有现价可直接入场的标的：最接近的 {label(first)} 也还不适合现价追（{advice['text']}）。"
            f"空仓等待也是结论，不为凑数推荐。"
        )
    else:
        main = "今天没有现价可直接入场的标的：榜上的信号都还在等买点成立。空仓等待也是结论，不为凑数推荐。"

    counts: dict[int, int] = {}
    for key, value in (tier_counts or {}).items():
        try:
            counts[int(key)] = int(value)
        except (TypeError, ValueError):
            continue
    if not counts:
        counts = {3: len(ready), 2: len(tier_two), 1: len(pending)}
    parts = []
    if counts.get(3):
        parts.append(f"扫描池内可入场 {counts[3]} 只")
    if counts.get(2):
        parts.append(f"等回踩/等企稳 {counts[2]} 只")
    if counts.get(1):
        parts.append(f"等买点成立 {counts[1]} 只")
    detail = "；".join(parts) if parts else "扫描池内暂无可入场或等待中的候选"
    return (
        "<div class='bottom-decide'><span class='decide-title'>今日结论</span>"
        f"<span class='decide-main'>{html.escape(main)}</span>"
        f"<span class='decide-sub'>{html.escape(detail)}；榜单只列最能动手的前 {len(candidates)} 只。"
        "分层口径：可入场 → 等回踩/等企稳 → 等买点成立；规则化研究提示，不构成投资建议。</span>"
        "</div>"
    )


def _safe_float(value, default: float = 0.0) -> float:
    """把可能是 None/字符串的字段安全转成浮点，缺失时用默认值。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _boll_html(item: dict) -> str:
    """布林位置合并进「触发依据」列的第二行。"""
    position = _safe_float(item.get("daily_boll_position"), 100.0)
    if position < 0:
        tone, label = "boll-below", "跌破下轨"
    elif position <= 50:
        tone, label = "boll-target", "中下轨"
    else:
        tone, label = "boll-above", "中轨上方"
    return (
        f"<span class='{tone}'>布林{position:.0f}%</span>"
        f"<span class='muted'> · {label} · 下轨{_safe_float(item.get('daily_boll_lower')):.2f}</span>"
    )


def _boll_title(item: dict) -> str:
    price = _safe_float(item.get("price"), _safe_float(item.get("daily_close")))
    return (
        f"日线布林位置 {_safe_float(item.get('daily_boll_position'), 100.0):.1f}%（0=下轨、50=中轨、100=上轨）；"
        f"下轨 {_safe_float(item.get('daily_boll_lower')):.2f}；中轨 {_safe_float(item.get('daily_boll_mid')):.2f}；"
        f"上轨 {_safe_float(item.get('daily_boll_upper')):.2f}；现价 {price:.2f}"
    )


def _divergence_html(item: dict) -> str:
    """底背离合并进「触发依据」列的第三行。"""
    if item.get("daily_macd_bullish_divergence"):
        gap = int(item.get("daily_macd_bullish_divergence_gap", 0) or 0)
        age = int(item.get("daily_macd_bullish_divergence_age", 0) or 0)
        return (
            f"<span class='divergence-yes'>底背离确认</span>"
            f"<span class='muted'> · 间隔{gap}日 · 距今{age}日</span>"
        )
    if item.get("daily_potential_bottom"):
        return "<span class='divergence-watch'>潜在底背离</span><span class='muted'> · 尚未确认</span>"
    return "<span class='muted'>无底背离</span>"


def _divergence_title(item: dict) -> str:
    if item.get("daily_macd_bullish_divergence"):
        return (
            f"日线 MACD 底背离已确认：两个低点相隔 {int(item.get('daily_macd_bullish_divergence_gap', 0) or 0)} 个交易日，"
            f"第二个低点距今 {int(item.get('daily_macd_bullish_divergence_age', 0) or 0)} 个交易日；"
            f"DIF {_safe_float(item.get('daily_macd')):.3f}，DEA {_safe_float(item.get('daily_macd_signal')):.3f}"
        )
    if item.get("daily_potential_bottom"):
        return "接近 20 日低点且 MACD 动能修复，但还没有形成两个低点的背离结构"
    return "当前没有已确认的日线 MACD 底背离"


def _risk_flags(item: dict) -> list[str]:
    return list((item.get("score_components") or {}).get("risk_flags") or [])


def _risk_html(item: dict) -> str:
    """合并列下方只显示风险条数，明细放进悬停提示。"""
    flags = _risk_flags(item)
    if not flags:
        return "<span class='risk-none'>无风险标记</span>"
    return f"<span class='risk-flag'>风险 {len(flags)} 项</span>"


def _risk_title(item: dict) -> str:
    flags = _risk_flags(item)
    return "；".join(flags) if flags else "本轮未触发风险标记"


def _stage_risk_title(item: dict) -> str:
    """合并列的悬停提示：周线阶段依据 + 全部风险明细。"""
    stage = str(item.get("stage_reason") or item.get("stage") or "周K阶段数据不足")
    return f"{stage}；风险提示：{_risk_title(item)}"


def _score_breakdown(item: dict) -> str:
    parts = item.get("score_components") or {}
    if not parts:
        return ""
    return f"趋势 {_safe_float(parts.get('trend')):.0f} · MACD {_safe_float(parts.get('macd')):.0f} · 位置 {_safe_float(parts.get('band')):.0f}"


def render_page() -> str:
    results = get_results()
    indexes, sentiment, capital_rank, capital_outflow = get_market_context(results)
    results = enrich_capital_context(results, capital_rank, capital_outflow)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    active = update_window()

    intraday_signals = get_intraday_context(results)
    youzi = get_youzi_context()
    market_score = float(sentiment.get("score", 50) or 50)
    opportunities = opportunity_service.snapshot()
    # Revalidate spot after slow daily/minute fetches, immediately before intraday decisions.
    if active and LIVE_QUOTES:
        from live_quotes import fetch_realtime_quotes
        latest_quotes = fetch_realtime_quotes([r['stock'].code for r in results])
        for result in results:
            stock = result['stock']
            quote = latest_quotes.get(stock.code)
            if quote:
                stock.price, stock.prev_close, stock.updated_at = quote['price'], quote['prev_close'], quote['updated_at']
    watch_actions = {}
    for r in results:
        code = r["stock"].code
        watch_actions[code] = _daily_action(
            r["stock"], r, intraday_signals.get(code, {"available": False, "reason": "个股数据暂不可用"})
        )

    saved_stock_order = {stock.code: index for index, stock in enumerate(load_stocks(DATA_FILE))}

    def watch_sort_profile(result):
        from intraday_trading import display_priority
        action = watch_actions.get(result['stock'].code) or {}
        return (display_priority(action), saved_stock_order.get(result["stock"].code, len(saved_stock_order)))

    watch_results = sorted(results, key=watch_sort_profile)

    holding_results = [r for r in watch_results if r["stock"].holding]
    watchlist_results = [r for r in watch_results if not r["stock"].holding]

    def _action_names(rows, labels):
        return [
            f"{r['stock'].code} {r['stock'].name}"
            for r in rows
            if (watch_actions.get(r["stock"].code) or {}).get("label") in labels
        ]

    def _summary_item(text, cls):
        return f"<span class='sum-item {cls}'>{html.escape(text)}</span>"

    holding_buy_names = _action_names(holding_results, {"加仓条件", "买入条件"})
    holding_sell_names = _action_names(holding_results, {"减仓", "止损", "暂缓", "回避"})
    holding_hold_names = _action_names(holding_results, {"持有", "观望", "数据不足", "等企稳", "数据待更新"})
    watch_buy_names = _action_names(watchlist_results, {"买入条件"})
    watch_stable_names = [f"{r['stock'].code} {r['stock'].name}" for r in watchlist_results
                          if strategy_views.watch_priority(intraday_signals.get(r['stock'].code) or {},
                                                           watch_actions.get(r['stock'].code) or {}) == 2]
    watch_trigger_names = [f"{r['stock'].code} {r['stock'].name}" for r in watchlist_results
                           if strategy_views.watch_priority(intraday_signals.get(r['stock'].code) or {},
                                                            watch_actions.get(r['stock'].code) or {}) == 1]
    watch_avoid_names = _action_names(watchlist_results, {"回避"})
    watch_wait_names = _action_names(watchlist_results, {"暂缓", "不追高", "观望", "数据不足", "等企稳", "数据待更新"})
    stamp = next(
        (
            str((intraday_signals.get(r["stock"].code) or {}).get("updated_at") or "")
            for r in watch_results
            if (intraday_signals.get(r["stock"].code) or {}).get("updated_at")
        ),
        "",
    )
    holding_summary_parts = [
        _summary_item(f"加仓/买点 {len(holding_buy_names)}：" + ("、".join(holding_buy_names) if holding_buy_names else "无"), "sum-buy"),
        _summary_item(f"减仓/风控 {len(holding_sell_names)}：" + ("、".join(holding_sell_names) if holding_sell_names else "无"), "sum-sell"),
        _summary_item(f"持有/观望 {len(holding_hold_names)}：" + ("、".join(holding_hold_names) if holding_hold_names else "无"), "sum-hold"),
    ]
    if stamp:
        holding_summary_parts.append(_summary_item(f"日线数据更新 {stamp}｜规则化提示，不构成投资建议", "sum-muted"))
    holding_summary = "<div class='action-summary'>" + "".join(holding_summary_parts) + "</div>"

    holding_summary += strategy_views.risk_html([r["stock"] for r in results], watch_actions, sentiment.get('score'), sentiment.get('label'))

    watch_observe_names = [f"{r['stock'].code} {r['stock'].name}" for r in watchlist_results
                           if (watch_actions.get(r['stock'].code) or {}).get('label') not in ('买入条件','回避','暂缓买入')]
    watchlist_summary_parts = [
        _summary_item(f"买入 {len(watch_buy_names)}：" + ("、".join(watch_buy_names) if watch_buy_names else "无"), "sum-buy"),
        _summary_item(f"卖出/回避 {len(watch_avoid_names)}：" + ("、".join(watch_avoid_names) if watch_avoid_names else "无"), "sum-sell"),
        _summary_item(f"观察/等待 {len(watch_observe_names)} 只", "sum-hold"),
    ]
    if stamp:
        watchlist_summary_parts.append(_summary_item(f"日线数据更新 {stamp}｜规则化提示，不构成投资建议", "sum-muted"))
    watchlist_summary = "<div class='action-summary'>" + "".join(watchlist_summary_parts) + "</div>"
    refresh_meta = f"<meta http-equiv='refresh' content='{REFRESH_SECONDS}'>" if active else ""
    update_note = "盘中更新中（工作日 09:25–15:00）" if active else "盘后休息（下次更新：工作日 09:25）"
    sentiment_class = strategy_views.status_class(sentiment.get("label"))
    limit_text = (f"　|　涨停 {sentiment['limit_up']}　跌停 {sentiment['limit_down']}" if sentiment.get("limit_up") is not None else "")
    candidates = candidate_results(results, limit=10)
    rows = []
    for r in candidates:
        s, sc, lv = r["stock"], r["score"], r["levels"]
        rows.append(f"<tr><td>{html.escape(s.code)} {html.escape(s.name)}</td><td>{sc['score']:.1f}</td><td>{html.escape(r['decision'])}</td><td>{s.price:.2f}</td><td>{s.main_net_ratio:.2f}%</td><td>{lv['stop']:.2f}</td><td>{lv['tp1']:.2f}</td><td>{'；'.join(map(html.escape, sc['reasons']))}</td></tr>")
    def youzi_stock_rows(items, kind):
        rows = []
        for i, item in enumerate(items[:10], 1):
            code, name = html.escape(str(item.get('code', ''))), html.escape(str(item.get('name', '')))
            buy = float(item.get('buy_wan', 0) or 0)
            sell = float(item.get('sell_wan', 0) or 0)
            net = float(item.get('net_wan', buy - sell) or 0)
            buy_seats = int(item.get('buy_seat_count', 0) or 0)
            sell_seats = int(item.get('sell_seat_count', 0) or 0)
            buy_days = int(item.get('buy_days', 0) or 0)
            sell_days = int(item.get('sell_days', 0) or 0)
            grade = html.escape(str(item.get('grade', '观察')))
            flow_score = float(item.get('flow_score', 0) or 0)
            signal = html.escape(str(item.get('signal', '等待确认')))
            title = '买入席位：' + '、'.join(map(str, item.get('buy_seats', []))) + '；卖出席位：' + '、'.join(map(str, item.get('sell_seats', [])))
            if kind == 'attack':
                amount = f"<span class='up'>+{net:,.1f}</span>"
            elif kind == 'retreat':
                amount = f"<span class='down'>{net:,.1f}</span>"
            else:
                amount = f"<span class='warn'>{net:+,.1f}</span>"
            grade_class = 'up' if kind == 'attack' and grade == 'A' else ('down' if kind == 'retreat' and grade == '高' else 'warn')
            rows.append(f"<tr title='{html.escape(title)}'><td>{i}</td><td class='stock-cell'><span>{code}</span><span>{name}</span></td><td>{amount}</td><td>{buy_seats} / {sell_seats}</td><td><strong class='{grade_class}'>{grade} · {flow_score:.0f}</strong><span class='youzi-signal'>{signal}</span></td></tr>")
        return ''.join(rows) or "<tr><td colspan='5'>最近交易日暂无符合条件的数据，或龙虎榜尚未披露。</td></tr>"

    youzi_attack_rows = youzi_stock_rows(youzi.get('attack_stocks', []), 'attack')
    youzi_retreat_rows = youzi_stock_rows(youzi.get('retreat_stocks', []), 'retreat')
    youzi_dispute_rows = youzi_stock_rows(youzi.get('dispute_stocks', []), 'dispute')
    youzi_dates = "、".join(youzi.get('dates', [])) or "暂无交易日"
    youzi_stale = "（当前显示最近缓存）" if youzi.get('stale') or not active else ""
    youzi_section = f"<div class='card'><h2>游资股票（龙虎榜最近1个交易日）</h2><p class='muted'>统计日期：{html.escape(youzi_dates)}　|　更新时间：{html.escape(str(youzi.get('fetched_at', '暂无')))} {youzi_stale}。按股票汇总活跃席位买卖，金额单位：万元；同一股票不会同时进入进攻榜和撤退榜。机会等级仅衡量龙虎榜净额、席位协同与持续性，席位明细可悬停查看。</p><div class='youzi-grid'><div><h3 class='youzi-positive-title'>净进攻榜（前10）</h3><table class='youzi-table'><tr><th>排名</th><th>股票</th><th>净买入</th><th>买/卖席位</th><th>机会等级</th></tr>{youzi_attack_rows}</table></div><div><h3 class='youzi-negative-title'>净撤退榜（前10）</h3><table class='youzi-table'><tr><th>排名</th><th>股票</th><th>净卖出</th><th>买/卖席位</th><th>风险等级</th></tr>{youzi_retreat_rows}</table></div><div><h3 class='youzi-alert-title'>分歧对冲榜（前10）</h3><table class='youzi-table'><tr><th>排名</th><th>股票</th><th>净额</th><th>买/卖席位</th><th>判断</th></tr>{youzi_dispute_rows}</table></div></div></div>"
    def capital_note(stock):
        getter = stock.get if isinstance(stock, dict) else lambda key, default=0.0: getattr(stock, key, default)
        current = getter('main_net_inflow', 0.0)
        large = getter('super_large_net', 0.0)
        five_day = getter('five_day_main_net', 0.0)
        if current > 0 and large > 0 and five_day > 0:
            return "持续流入（主力/大单/5日均为正）", "capital-positive"
        if current > 0 or large > 0 or five_day > 0:
            return "资金偏流入（待持续确认）", "capital-watch"
        if current < 0 or large < 0 or five_day < 0:
            return "资金偏流出", "capital-negative"
        if isinstance(stock, dict) and stock.get('flow_available') is False:
            return "资金接口暂不可用", "muted"
        if isinstance(stock, dict) and 'flow_available' not in stock:
            return "资金数据未同步", "muted"
        return "资金数据不足", "muted"
    def recommendation_class(level):
        return {"重点关注": "recommendation-high", "关注": "recommendation-watch", "观察": "recommendation-neutral", "谨慎": "recommendation-caution", "回避": "recommendation-caution"}.get(level, "muted")
    def daily_macd_boll_html(signal, unified=None):
        """日线 MACD/布林结果 + 唯一统一操作结论。"""
        if not signal or not signal.get("available"):
            return "<span class='muted'>日线技术数据不足</span>"
        try:
            close = float(signal.get("latest", 0) or 0)
            dif = float(signal.get("macd", 0) or 0)
            dea = float(signal.get("macd_signal", 0) or 0)
            hist = float(signal.get("macd_hist", dif - dea) or 0)
            hist_prev = float(signal.get("macd_hist_prev", hist) or 0)
            mid = float(signal.get("boll_mid", 0) or 0)
            upper = float(signal.get("boll_upper", 0) or 0)
            lower = float(signal.get("boll_lower", 0) or 0)
        except (TypeError, ValueError):
            return "<span class='muted'>日线技术数据不足</span>"
        if not close or not mid or not upper or not lower:
            return "<span class='muted'>日线布林数据不足</span>"
        golden = bool(signal.get("macd_golden_cross"))
        death = bool(signal.get("macd_death_cross"))
        bullish_div = bool(signal.get("macd_bullish_divergence"))
        bearish_div = bool(signal.get("macd_bearish_divergence"))
        divergence = "底背离" if bullish_div else ("顶背离" if bearish_div else "无明显背离")
        divergence_class = "indicator-buy" if bullish_div else ("indicator-sell" if bearish_div else "indicator-watch")
        cross = "金叉" if golden else ("死叉" if death else "未交叉")
        axis = "零轴上方" if dif >= 0 else "零轴下方"
        # 以接近上下轨的阈值划分三段，页面上只使用上轨/中轨/下轨三种口径。
        if close >= upper * 0.98:
            boll_zone, boll_class = "上轨区", "indicator-watch"
        elif close <= lower * 1.02:
            boll_zone, boll_class = "下轨区", "indicator-buy"
        else:
            boll_zone, boll_class = "中轨区", "indicator-neutral"
        unified = unified or {"label": "统一结论暂不可用", "tone": "watch", "reason": "统一操作数据暂不可用"}
        unified_class = {"buy": "action-buy", "sell": "action-sell", "hold": "action-hold", "watch": "action-watch"}.get(unified.get("tone"), "action-watch")
        title = f"MACD：{divergence}、{cross}、{axis}；MACD柱 {hist:+.3f}（前值 {hist_prev:+.3f}）；布林：{boll_zone}，中轨 {mid:.2f}，上轨 {upper:.2f}，下轨 {lower:.2f}；统一依据：{unified.get('reason', '')}"
        return (
            f"<div class='daily-indicator' title='{html.escape(title)}'>"
            f"<div class='{divergence_class}'>MACD：{html.escape(divergence)} · {html.escape(cross)}</div>"
            f"<div class='{boll_class}'>布林：{html.escape(boll_zone)}</div>"
            f"<div class='{unified_class} daily-unified'>统一结论：{html.escape(str(unified.get('label', '观察等待')))}</div>"
            f"</div>"
        )
    def minute_resonance_html(signal):
        """15分钟定方向+背离、5分钟定金叉/死叉的当日共振结论。"""
        minute = (signal or {}).get("minute_resonance") or {}
        if not minute.get("available"):
            return f"<span class='muted'>日内数据不足：{html.escape(str(minute.get('reason', '暂不可用')))}</span>"
        m15, m5 = minute.get("m15", {}), minute.get("m5", {})
        label = str(minute.get("label", "日内信号未共振"))
        tone = str(minute.get("tone", "watch"))
        m15_bits = []
        if m15.get("rising"):
            m15_bits.append("15m趋势上升")
        if m15.get("falling"):
            m15_bits.append("15m趋势下降")
        if m15.get("bullish_divergence"):
            m15_bits.append("15m底背离")
        if m15.get("bearish_divergence"):
            m15_bits.append("15m顶背离")
        if m5.get("golden_cross"):
            m15_bits.append("5m金叉")
        if m5.get("death_cross"):
            m15_bits.append("5m死叉")
        title = "；".join(m15_bits) or "15m/5m条件尚未满足"
        title += f"；15m DIF {float(m15.get('dif', 0) or 0):+.3f}，DEA {float(m15.get('dea', 0) or 0):+.3f}；5m DIF {float(m5.get('dif', 0) or 0):+.3f}，DEA {float(m5.get('dea', 0) or 0):+.3f}"
        tone_class = strategy_views.status_class(label)
        return f"<span class='minute-resonance {tone_class}' title='{html.escape(title)}'>{html.escape(label)}</span>"
    bottom_section = strategy_views.opportunities(opportunities) + core233_view.section()
    watch_rows = []
    holding_rows = []
    for r in watch_results:
        s, sc, lv = r["stock"], r["score"], r["levels"]
        signal = intraday_signals.get(s.code, {"available": False, "reason": "个股数据暂不可用"})
        action = watch_actions.get(s.code) or _daily_action(s, r, signal)
        if signal.get("available") and not signal.get("weekly_buy_point"):
            weekly_buy, weekly_sell = _weekly_trade_levels(signal)
            signal["weekly_buy_point"], signal["weekly_sell_point"] = weekly_buy, weekly_sell
        levels = action.get("levels") or {}
        tone = str(action.get("tone", "watch"))
        price = action.get("price") or float(s.price or 0) or _safe_float(signal.get("latest"))
        badge = str(action.get("label", "观察"))
        if action.get("tier"):
            badge = f"{badge} · {action['tier']}"
        action_class = {"buy": "action-buy", "sell": "action-sell", "hold": "action-hold", "watch": "action-watch"}.get(tone, "action-watch")
        detail = _action_detail(s, signal, action)
        action_cell = (
            f"<div class='daily-action' title='{html.escape(detail)}'>"
            f"<span class='{action_class} action-badge'>{html.escape(badge)}</span>"
            f"<span class='action-note'>{html.escape(str(action.get('note', '')))}</span>"
            f"</div>"
        )
        action_cell = strategy_views.stock_explanation(s.holding, signal, action)
        from swing_operation_plan import render as operation_plan
        action_cell += operation_plan(action, s.holding)

        def plan_row(key, cls, level):
            if not level or price <= 0:
                return f"<div class='plan-row {cls}'><span class='plan-key'>{key}</span><span class='plan-price'>—</span><span class='plan-gap'></span></div>"
            gap = (float(level) / price - 1) * 100
            gap_class = "plan-gap-up" if gap > 0 else "plan-gap-down"
            return (
                f"<div class='plan-row {cls}'><span class='plan-key'>{key}</span>"
                f"<span class='plan-price'>{float(level):.2f}</span>"
                f"<span class='plan-gap {gap_class}'>{gap:+.1f}%</span></div>"
            )

        # 企稳日最低价是比「失效价」近得多的结构参考位，已确认企稳时才多显示这一行。
        stable_low = _stabilize_low(signal)
        stable_row = ""
        if stable_low > 0:
            stable_class = "plan-stable-broken" if _stabilize_broken_intraday(signal, price) else "plan-stable"
            stable_row = plan_row("企稳", stable_class, stable_low)
        levels_cell = (
            "<div class='level-plan' title='回踩与突破采用保存的结构位置；压力只作观察，失效触发风险提示'>"
            + (plan_row("回踩", "plan-add", levels.get("add")) if levels.get('add') else "<div class='plan-row'><span class='plan-key'>回踩</span><span>待形成</span></div>")
            + plan_row("压力", "plan-reduce", levels.get("reduce"))
            + stable_row
            + plan_row("突破", "plan-add", levels.get("breakout"))
            + plan_row("失效", "plan-stop", levels.get("stop"))
            + "</div>"
        )

        stage_code = int(signal.get("stage_code", 0) or 0) if signal.get("available") else 0
        stage_text = str(signal.get("stage", "—") or "—") if signal.get("available") else "阶段数据暂不可用"
        trend_label = {1: "中长期筑底", 2: "中长期上升", 3: "中长期筑顶", 4: "中长期下跌"}.get(stage_code, "趋势待确认")
        trend_label = action.get("trend", "数据不足")
        daily_color = {'上升': 'rising', '下降': 'falling', '筑顶': 'topping'}.get(trend_label, 'neutral')
        weekly_color = {2: 'rising', 3: 'topping', 4: 'falling'}.get(stage_code, 'neutral')
        levels_cell = strategy_views.entry_prices(action, levels_cell)
        from swing_watch_view import trend_cell as swing_trend_cell
        trend_cell = swing_trend_cell(action, s.holding, s.holding_cost)

        if s.holding and s.holding_cost > 0 and price > 0:
            pl = (price / s.holding_cost - 1) * 100
            pl_class = "up" if pl >= 0 else "down"
            price_cell = (
                f"<div class='price-cell'><span class='price-main'>{price:.2f}</span>"
                f"<span class='price-sub {pl_class}'>盈亏 {pl:+.1f}%</span>"
                f"<span class='price-sub'>成本 {s.holding_cost:.2f}</span></div>"
            )
        else:
            change = float(getattr(s, "change_pct", 0) or 0)
            change_class = "up" if change > 0 else ("down" if change < 0 else "")
            price_cell = (
                f"<div class='price-cell'><span class='price-main'>{price:.2f}</span>"
                f"<span class='price-sub {change_class}'>涨跌 {change:+.2f}%</span></div>"
            )

        if s.holding:
            editor_cell = (
                f"<form class='holding-editor' method='post' action='/api/update'>"
                f"<input type='hidden' name='code' value='{html.escape(s.code)}'>"
                f"<label>股数<input class='small' name='holding_qty' type='number' min='0' step='1' value='{s.holding_qty:g}'></label>"
                f"<label>成本价<input class='small' name='holding_cost' type='number' min='0' step='0.01' value='{s.holding_cost:g}'></label>"
                f"<button type='submit'>保存持仓</button></form>"
            )
        else:
            editor_cell = (
                f"<details class='to-holding-details'><summary>转入持仓</summary>"
                f"<form class='holding-editor' method='post' action='/api/update'>"
                f"<input type='hidden' name='code' value='{html.escape(s.code)}'>"
                f"<label>股数<input class='small' name='holding_qty' type='number' min='0' step='1' placeholder='股数' required></label>"
                f"<label>成本价<input class='small' name='holding_cost' type='number' min='0' step='0.01' placeholder='成本' required></label>"
                f"<button type='submit'>确认转入</button></form></details>"
            )
        delete_cell = (
            f"<form method='post' action='/api/delete' onsubmit=\"return confirm('确认删除 {html.escape(s.code)} {html.escape(s.name)}？')\">"
            f"<input type='hidden' name='code' value='{html.escape(s.code)}'>"
            f"<button class='delete' type='submit'>删除</button></form>"
        )
        row_html = (
            f"<tr class='action-row-{tone} watchlist-row' data-search='{html.escape(s.code+' '+s.name, quote=True)}'>"
            f"<td class='select-cell'><input type='checkbox' class='select-stock' value='{html.escape(s.code)}'></td>"
            f"<td class='stock-cell'><span class='stock-code'>{html.escape(s.code)}</span><span>{html.escape(s.name)}</span></td>"
            f"<td class='trend-cell'>{trend_cell}</td>"
            f"<td data-live-operation='{html.escape(s.code)}'>{action_cell}</td>"
            f"<td>{levels_cell}</td>"
            f"<td>{price_cell}</td>"
            f"<td>{editor_cell}</td>"
            f"<td>{delete_cell}</td>"
            f"</tr>"
        )
        if s.holding:
            holding_rows.append(row_html)
        else:
            watch_rows.append(row_html)
    index_cards = []
    for item in indexes:
        color = "up" if item.change_pct > 0 else ("down" if item.change_pct < 0 else "muted")
        alerts = getattr(item, "alerts", ()) or ()
        alert_html = "".join(f"<div class='index-alert {strategy_views.status_class(alert)}'>⚠ {html.escape(str(alert))}</div>" for alert in alerts[:4])
        if not alert_html:
            alert_html = "<div class='muted'>暂无触发提醒</div>"
        ma_html = (f"<div class='index-ma'><span>MA5 {item.ma5:.2f}</span><span>MA10 {item.ma10:.2f}</span><span>MA20 {item.ma20:.2f}</span><span>MA60 {item.ma60:.2f}</span><span>年线 {item.ma250:.2f}</span></div>" if getattr(item, "ma5", 0) else "<div class='muted'>均线数据暂不可用</div>")
        indicator_html = (f"<div class='muted'>MACD {item.macd:.2f}　RSI {item.rsi:.1f}</div><div class='muted'>布林 {item.boll_lower:.2f} — {item.boll_upper:.2f}</div>" if getattr(item, "ma5", 0) else "")
        index_cards.append(f"<div class='index-card'><div class='index-name'>{html.escape(item.name)} <span class='muted'>{html.escape(item.code)}</span></div><div class='index-price'>{item.price:.2f}</div><div class='{color}'>{item.change_pct:+.2f}%</div><div class='muted'>高 {item.high:.2f}　低 {item.low:.2f}</div>{ma_html}{indicator_html}<div class='index-alerts'>{alert_html}</div></div>")
    index_cards_html = "".join(index_cards) or '<div class="muted">指数数据暂不可用</div>'
    import gold_market
    theme_section = market_warning_view.render(market_warning.snapshot())
    import capital_flow_view
    current_inflow=read_sustained_capital_cache('inflow')
    current_outflow=read_sustained_capital_cache('outflow')
    import capital_daily_board
    capital_section=capital_daily_board.render()
    report = markdown_report(results, now, indexes, sentiment, capital_rank, capital_outflow, intraday_signals, youzi)
    REPORT_FILE.parent.mkdir(exist_ok=True)
    REPORT_FILE.write_text(report, encoding="utf-8")
    import gold_chart
    gold_section=("<section id='gold-analysis' class='card section-anchor'><h2>黄金 · 行情分析</h2><p class='muted'>伦敦金日线趋势与盘中预警，人民币价格按当前可用汇率折算。</p>"+"<div class='gold-analysis-grid'>"+gold_market.panel()+gold_chart.HTML+"</div></section>")
    page = f"""<!doctype html>
<html lang='zh-CN'><head><meta charset='utf-8'>{refresh_meta}
<title>个人量化分析报告</title><style>
body{{font-family:Segoe UI,Microsoft YaHei,sans-serif;max-width:1400px;margin:24px auto;padding:0 18px;background:#f6f8fb;color:#1f2937}}
h1{{margin-bottom:4px}} .muted{{color:#64748b;font-size:14px}} .card{{background:white;border-radius:12px;padding:18px;margin:16px 0;box-shadow:0 2px 12px #0f172a12;overflow-x:auto}}
table{{border-collapse:collapse;width:100%;font-size:14px}} th,td{{padding:9px;border-bottom:1px solid #e5e7eb;text-align:left}} th{{background:#f8fafc}} .tag{{font-weight:600;color:#0f766e}}
.warn{{color:#b45309;font-weight:600}} .danger{{color:#b91c1c;font-weight:600}} code{{background:#eef2ff;padding:2px 5px;border-radius:4px}}
.inline{{display:flex;gap:5px;align-items:center}} input{{border:1px solid #cbd5e1;border-radius:5px;padding:6px}} input.small{{width:76px}} button{{border:0;border-radius:5px;padding:6px 9px;background:#2563eb;color:white;cursor:pointer}} button.delete{{background:#dc2626}} .select-cell{{width:34px;text-align:center}} .batch-bar{{display:flex;gap:10px;align-items:center;margin:12px 0}} .batch-bar button{{background:#dc2626}}
.holding-editor{{display:flex;gap:6px;align-items:flex-end;white-space:nowrap}} .holding-editor label{{display:flex;flex-direction:column;gap:3px;font-size:12px;color:#475569}} .holding-editor button{{height:32px}} th .th-sub{{display:block;font-size:12px;line-height:1.2;color:#64748b;font-weight:500;white-space:nowrap}}
.add-form{{display:flex;gap:6px;align-items:center;margin:8px 0;flex-wrap:wrap}} #name-status{{min-width:130px}}
.index-grid{{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px}} .index-card{{border:1px solid #e5e7eb;border-radius:8px;padding:12px;min-width:0}} .index-name{{font-weight:600}} .index-price{{font-size:22px;margin:5px 0}} .up{{color:#b91c1c}} .down{{color:#15803d}} .index-ma{{display:flex;flex-wrap:wrap;gap:4px 8px;margin-top:7px;font-size:12px;color:#475569}} .index-ma span{{white-space:nowrap}} .index-alerts{{margin-top:7px}} .index-alert{{color:#dc2626;font-weight:700;font-size:13px;line-height:1.5}} .theme-grid{{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:10px}} .theme-card{{border:1px solid #e5e7eb;border-radius:8px;padding:12px;min-width:0}} .theme-name{{font-weight:700;font-size:17px}} .theme-change{{font-size:22px;margin:5px 0}} .theme-valuation{{font-weight:600;margin-top:6px}} .theme-position{{font-weight:700;margin-top:7px}} .theme-consensus{{font-size:13px;margin-top:6px;color:#334155}} .theme-outlook{{font-size:12px;line-height:1.45;margin-top:6px;color:#334155}} .theme-outlook span{{color:#2563eb;font-weight:600}} .theme-outlook.risk span{{color:#b45309}} .position-high{{color:#b45309}} .position-low{{color:#2563eb}} .position-middle{{color:#64748b}} .theme-members{{font-size:12px;line-height:1.5;margin-top:6px}} .sentiment{{display:flex;gap:22px;align-items:center}} .sentiment-score{{font-size:34px;font-weight:700;color:#0f766e}} .sentiment-label{{font-size:18px}} .sentiment-hot{{color:#dc2626}} .sentiment-warm{{color:#b45309}} .stage-summary{{display:flex;flex-direction:column;gap:4px;line-height:1.25;min-width:130px}} .stage-trend{{font-weight:700}} .stage-action{{font-size:12px;font-weight:700}} .stage-seq-1{{color:#dc2626}} .stage-seq-2{{color:#15803d}} .stage-seq-3{{color:#b45309}} .stage-1{{color:#64748b;font-weight:600}} .stage-2{{color:#b91c1c;font-weight:700}} .stage-3{{color:#b45309;font-weight:600}} .stage-4{{color:#15803d;font-weight:700}} .long-tech{{display:inline-block;max-width:145px;line-height:1.35;font-size:12px;font-weight:700;white-space:normal}} .long-tech-buy{{color:#dc2626}} .long-tech-sell{{color:#15803d}} .long-tech-hold{{color:#b91c1c}} .long-tech-watch{{color:#b45309}} .recommendation-high{{color:#dc2626;font-weight:700}} .recommendation-watch{{color:#c2410c;font-weight:700}} .recommendation-neutral{{color:#475569;font-weight:600}} .recommendation-caution{{color:#15803d;font-weight:600}} .capital-positive{{color:#b91c1c;font-weight:700}} .capital-watch{{color:#b45309;font-weight:600}} .capital-negative{{color:#15803d;font-weight:600}} .meter{{height:10px;background:#e2e8f0;border-radius:8px;overflow:hidden;width:260px}} .meter>span{{display:block;height:100%;background:#14b8a6}}
 .capital-panels{{display:grid;grid-template-columns:1fr 1fr;gap:18px}} .capital-panels h3{{margin:8px 0}} .capital-panels table{{font-size:13px}} .capital-table th.sortable{{cursor:pointer;user-select:none;white-space:nowrap}} .capital-table th.sortable:hover{{background:#e8f0fe}} .capital-table th.sortable::after{{content:' ↕';color:#94a3b8;font-size:12px}} .capital-table th.sortable[data-order='asc']::after{{content:' ↑';color:#2563eb}} .capital-table th.sortable[data-order='desc']::after{{content:' ↓';color:#2563eb}} .capital-table td:nth-child(2){{white-space:nowrap;min-width:96px}} .youzi-grid{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;align-items:start}} .youzi-grid>div{{min-width:0;overflow-x:auto}} .youzi-grid h3{{margin:8px 0}} .youzi-table{{font-size:12px;table-layout:fixed}} .youzi-table th,.youzi-table td{{padding:7px 6px;vertical-align:top;overflow-wrap:anywhere}} .youzi-table th{{white-space:nowrap}} .youzi-table th:nth-child(1){{width:34px}} .youzi-table th:nth-child(2){{width:72px}} .youzi-table th:nth-child(4){{width:68px}} .youzi-table th:nth-child(5){{width:58px}} .youzi-table th:nth-child(6){{width:62px}} .youzi-signal{{display:block;color:#64748b;font-size:11px;line-height:1.35;margin-top:2px;white-space:normal}} .youzi-positive-title{{color:#b91c1c}} .youzi-negative-title{{color:#15803d}} .signal-buy{{color:#dc2626;font-weight:700}} .signal-sell{{color:#16a34a;font-weight:700}} .youzi-alert-title{{color:#b45309;margin-top:18px}} .concept-cell{{max-width:190px;color:#334155;font-size:13px;line-height:1.4;overflow-wrap:anywhere}} .stock-cell{{white-space:nowrap;min-width:82px}} .stock-cell span{{display:block}} .watch-g .stock-cell{{color:#dc2626;font-weight:700}} .watch-s .stock-cell{{color:#15803d;font-weight:700}} .watch-seq-1 .stock-cell{{color:#dc2626;font-weight:700}} .watch-seq-2 .stock-cell{{color:#15803d;font-weight:700}} .watch-seq-3 .stock-cell{{color:#b45309;font-weight:700}} .ranking-basis{{min-width:116px;font-size:12px;color:#475569;line-height:1.35}} 
</style></head><body><h1>A 股个人分析报告</h1><div class='muted'>更新时间：{now}　|　{update_note}　|　行情：{'腾讯公开实时报价' if LIVE_QUOTES and active else '最近缓存/CSV 数据'}　|　数据文件：<code>{html.escape(str(DATA_FILE))}</code>{f'　|　{REFRESH_SECONDS} 秒自动刷新' if active else ''}</div>
<div class='card'><h2>大盘指数</h2><p class='muted'>均线用于判断趋势，MACD 判断动能节奏，RSI/布林带提示短线过热或超跌；红色文字为需要优先关注的触发提醒，不代表自动买卖。</p><div class='index-grid'>{index_cards_html}</div></div>
{theme_section}
<div class='card'><h2>市场情绪</h2><div class='sentiment'><div class='sentiment-score'>{sentiment['score']:.1f}<span style='font-size:16px'> / 100</span></div><div class='sentiment-main'><div><strong>市场温度：</strong><strong class='sentiment-label {sentiment_class}'>{html.escape(sentiment['label'])}</strong>　主要指数平均涨跌幅 {sentiment['avg_change']:+.2f}%</div><div class='meter'><span style='width:{sentiment['score']:.1f}%'></span></div><div class='muted'>上涨 {sentiment['up']}　下跌 {sentiment['down']}　平盘 {sentiment['flat']}{limit_text}</div><div class='muted'>指数分项 {sentiment['index_score']:.1f}　均线趋势 {sentiment.get('trend_score', 50):.1f}　广度分项 {sentiment['breadth_score']:.1f}</div><div class='muted'>口径：{html.escape(sentiment['scope'])}</div></div></div></div>
{capital_section}
{youzi_section}
{gold_section}
{bottom_section}
<div class='card'><h2>自选股与持仓</h2><form class='add-form' method='post' action='/api/add'><input id='add-code' name='code' pattern='\\d{{6}}' maxlength='6' placeholder='股票代码，如 600519' oninput='lookupName(this.value)'><input id='add-name' name='name' placeholder='输入股票名称，如 贵州茅台'><span id='name-status' class='muted'></span><input name='industry' placeholder='行业（可选）'><button type='submit'>添加自选股</button></form><p class='muted'>趋势列统一展示波段状态、形态信号与波段操作；当日操作展示日内信号。入场分为回踩买入、突破买入、左侧试仓。回踩看止跌，突破看放量站上，左侧看日线支撑与下跌缓和。有当前入场参考的股票优先，买入方向排在卖出方向之前，条件满足排在观察之前；计划按已收盘结构保存，盘中不随现价移动。分别展示回踩、突破、压力与失效位。买入条件不等于下单：持仓还需核对仓位与T+1可卖数量。收盘后生成下一交易日计划；盘中破位与收盘失效分别标注。数据过期时暂停升级信号。<a href='/strategy-history'>信号记录</a> · <a href='/strategy-research'>历史验证</a></p><form id='batch-delete-form' class='batch-bar' method='post' action='/api/delete-batch' onsubmit=\"return prepareBatchDelete()\"><input type='hidden' id='batch-delete-codes' name='codes'><label><input type='checkbox' id='select-all' onchange='toggleAll(this)'> 全选</label><span id='selected-count' class='muted'>已选 0 只</span><button type='submit'>批量删除</button></form><div id='holdings' class='section-anchor'><h3>持仓股</h3>{holding_summary}<table class='watch-table'><tr><th class='select-cell'>选择</th><th>股票</th><th>趋势（波段）</th><th>当日操作</th><th>关键价位</th><th>现价 / 盈亏</th><th>持仓信息（股数 / 成本价）</th><th>操作</th></tr>{''.join(holding_rows) or '<tr><td colspan="8">暂无持仓，可把下方自选股转入持仓。</td></tr>'}</table></div><h3>自选股</h3><div class='watch-search'><label for='watchlist-search'>快速查找自选股</label><input id='watchlist-search' type='search' placeholder='输入股票代码或名称' oninput='filterWatchlist(this.value)' autocomplete='off'><span class='muted'>支持代码、名称</span></div>{watchlist_summary}<table id='watchlist-table' class='watch-table'><tr><th class='select-cell'>选择</th><th>股票</th><th>趋势（波段）</th><th>当日操作</th><th>参考价位</th><th>现价</th><th>转入持仓</th><th>操作</th></tr>{''.join(watch_rows) or '<tr><td colspan="8">暂无自选股，请先添加。</td></tr>'}<tr id='watchlist-no-match' style='display:none'><td colspan='8'>没有找到匹配的自选股。</td></tr></table></div>
<div class='card'><h2>使用说明</h2><p>编辑 <code>data/stocks.csv</code> 后刷新页面即可。主力资金字段来自你接入的数据源，程序不会把“主力资金”解释为真实账户行为。</p><p><a href='/report'>查看 Markdown 完整报告</a>　<a href='/api/summary'>查看 JSON 摘要</a></p></div>
</body>{BATCH_SCRIPT}{stock_search.SCRIPT}</html>"""
    # 单页导航：通过锚点定位各功能区，不重新加载页面；保留滚动位置，避免自动刷新打断阅读。
    pick_mark_count = len(opportunities.get("picks", []))
    sidebar_html = """<aside class='sidebar' aria-label='模块导航'>
<div class='sidebar-brand'>个人量化<span>分析面板</span></div>
<nav class='side-nav'>
<details open><summary><a class='nav-parent' href='#market-data'>大盘数据</a></summary><div class='nav-children'><a href='#market-data'>大盘指数</a><a href='#market-sentiment'>市场情绪</a><a href='#theme-sectors'>市场风险与启动预警</a></div></details>
<details open><summary><a class='nav-parent' href='#capital-flow'>资金动向</a></summary><div class='nav-children'><a href='#capital-flow'>主力资金持续流向</a><a href='#youzi-flow'>游资股票（龙虎榜）</a></div></details>
<details open><summary><a class='nav-parent' href='#dynamic-pick'>动态选股</a></summary><div class='nav-children'><a href='#dynamic-pick'>三类启动机会</a><a href='#bottom-volume'>底部三倍量选股</a><a href='#core-233'>233 · 板块核心选股</a></div></details>
<details open><summary><a class='nav-parent' href='#watchlist'>自选持仓</a></summary><div class='nav-children'><a href='#watchlist'>自选股</a><a href='#holdings'>持仓股</a></div></details>
</nav><div class='sidebar-hint'>点击菜单快速跳转<br>盘中自动刷新，位置保持</div></aside><main class='main-content'>"""
    if pick_mark_count:
        sidebar_html = sidebar_html.replace(
            "<a href='#dynamic-pick'>三类启动机会</a>",
            f"<a href='#dynamic-pick'>三类启动机会<span class='nav-dot' title='动态选股 {pick_mark_count} 只，点开看明细'></span></a>",
            1,
        )
    page = page.replace("<body><h1>A 股个人分析报告</h1>", sidebar_html + "<h1>A 股个人分析报告</h1>", 1)
    page = page.replace("</body><script>", "</main></body><script>", 1)
    page = page.replace("<div class='card'><h2>大盘指数</h2>", "<div id='market-data' class='card section-anchor'><h2>大盘指数</h2>", 1)
    page = page.replace('</body>', gold_market.SCRIPT+gold_chart.CSS+gold_chart.SCRIPT+"<style>#gold-market-card{max-width:700px}#gold-market-card small{display:block;overflow-wrap:anywhere}</style></body>")
    page = page.replace("<div class='card'><h2>市场情绪</h2>", "<div id='market-sentiment' class='card section-anchor'><h2>市场情绪</h2>", 1)
    page = page.replace("<div class='card'><h2>主题板块资金与历史位置</h2>", "<div id='theme-sectors' class='card section-anchor'><h2>主题板块资金与历史位置</h2>", 1)
    page = page.replace("<div class='card'><h2>主力资金持续流向排行", "<div id='capital-flow' class='card section-anchor'><h2>主力资金持续流向排行", 1)
    page = page.replace("<div class='card'><h2>游资股票（龙虎榜最近1个交易日）</h2>", "<div id='youzi-flow' class='card section-anchor'><h2>游资股票（龙虎榜最近1个交易日）</h2>", 1)
    page = page.replace("<div class='card'><h2>动态选股 · 三类机会观察池</h2>", "<div id='dynamic-pick' class='card section-anchor'><h2>动态选股 · 三类机会观察池</h2>", 1)
    page=page.replace("<details open><summary><a class='nav-parent' href='#dynamic-pick'>", "<details open><summary><a class='nav-parent' href='#gold-analysis'>黄金</a></summary><div class='nav-children'><a href='#gold-analysis'>行情分析</a></div></details><details open><summary><a class='nav-parent' href='#dynamic-pick'>",1)
    page = page.replace('三类启动机会', '三类机会观察池')
    page = page.replace("<div class='card'><h2>自选股与持仓</h2>", "<div id='watchlist' class='card section-anchor'><h2>自选股与持仓</h2>", 1)
    # 固定前三个数据列宽度，避免“净额”吞掉中间空间，把席位与判断推到右侧。
    page = page.replace(".youzi-table th:nth-child(2){width:72px}", ".youzi-table th:nth-child(2){width:78px}")
    page = page.replace(".youzi-table th:nth-child(4){width:68px}", ".youzi-table th:nth-child(3){width:96px}.youzi-table th:nth-child(4){width:64px}")
    page = page.replace(".youzi-table th:nth-child(5){width:58px}", ".youzi-table th:nth-child(5){width:150px}")
    page = page.replace(".youzi-table th:nth-child(6){width:62px}", "")
    # 阶段及阶段依据仍写入 HTML，供数据/报告与排序逻辑使用，但在长线表中折叠显示。
    import display_last_good
    if display_last_good.closed(datetime.now()):
        page = page.replace("<h1>A 股个人分析报告</h1>", "<h1>A 股个人分析报告</h1><div style='padding:8px 16px;background:#fff7ed;color:#9a6700;font-size:13px'>休市展示：数据尚未补齐的模块保留最近有效结果，具体时间以各项标注为准；历史信号不代表当前可交易。</div>", 1)
    page = page.replace("</style>", "body{max-width:none;margin:0;padding:0} .long-hidden{display:none} .minute-resonance{display:inline-block;max-width:150px;line-height:1.35;font-size:12px;font-weight:700;white-space:normal} .minute-buy{color:#dc2626} .minute-sell{color:#15803d} .minute-watch{color:#b45309} .theme-flow{font-size:18px;font-weight:600;margin:8px 0 4px} .theme-flow-detail{font-size:13px} .app-shell{min-height:100vh}.sidebar{position:fixed;z-index:20;left:0;top:0;width:228px;height:100vh;box-sizing:border-box;padding:24px 14px;background:#0f172a;color:#cbd5e1;box-shadow:4px 0 18px #0f172a1f;overflow-y:auto}.sidebar-brand{padding:0 12px 22px;color:#f8fafc;font-size:20px;font-weight:700;letter-spacing:.5px}.sidebar-brand span{display:block;margin-top:3px;color:#94a3b8;font-size:12px;font-weight:500;letter-spacing:0}.side-nav details{margin:4px 0;border-radius:8px}.side-nav details[open]{background:#17255466}.side-nav summary{list-style:none;cursor:pointer;display:flex;align-items:center}.side-nav summary::-webkit-details-marker{display:none}.nav-parent{display:block;flex:1;padding:10px 12px;color:#e2e8f0;text-decoration:none;font-weight:700;font-size:14px}.nav-parent:before{content:'▸';display:inline-block;width:16px;color:#64748b;transition:transform .15s}.side-nav details[open] .nav-parent:before{transform:rotate(90deg);color:#93c5fd}.nav-children{padding:0 8px 7px 28px}.nav-children a{display:block;padding:7px 8px;color:#94a3b8;text-decoration:none;border-left:2px solid transparent;font-size:13px;line-height:1.25}.nav-children a:hover,.nav-children a.active{color:#bfdbfe;background:#1e3a8a66;border-left-color:#60a5fa}.nav-parent.active{color:#93c5fd} .nav-dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#ef4444;margin-left:7px;vertical-align:1px;box-shadow:0 0 0 3px rgba(239,68,68,.28);animation:navDotPulse 1.8s ease-in-out infinite}@keyframes navDotPulse{0%,100%{opacity:1}50%{opacity:.45}}.sidebar-hint{margin:28px 12px 0;padding-top:14px;border-top:1px solid #334155;color:#64748b;font-size:11px;line-height:1.6}.main-content{width:calc(100% - 228px);max-width:1440px;margin-left:228px;padding:24px 24px 48px;box-sizing:border-box}.section-anchor{scroll-margin-top:18px}@media(max-width:900px){.sidebar{width:190px}.main-content{width:calc(100% - 190px);margin-left:190px;padding:18px 14px 36px}}@media(max-width:680px){.sidebar{position:sticky;width:100%;height:auto;padding:10px;box-shadow:0 2px 10px #0f172a1f}.sidebar-brand{display:none}.side-nav{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px}.side-nav details{margin:0}.nav-children{display:none}.side-nav summary{height:38px}.nav-parent{padding:9px 8px}.nav-parent:before{display:none}.sidebar-hint{display:none}.main-content{width:100%;margin-left:0;padding:14px 10px 30px}} </style>", 1)
    page = page.replace("</style>", ".stage-2{color:#dc2626!important;font-weight:800}.stage-3{color:#eab308!important;font-weight:800}</style>", 1)
    page = page.replace("</style>", ".action-buy{color:#dc2626;font-weight:800}.action-sell{color:#15803d;font-weight:800}.action-hold{color:#b91c1c;font-weight:700}.action-watch{color:#b45309;font-weight:700}.action-buy,.action-sell,.action-hold,.action-watch{display:inline-block;line-height:1.35;white-space:normal;min-width:82px}</style>", 1)
    page = page.replace("</style>", ".pick-table{width:100%;table-layout:fixed}.pick-table th,.pick-table td{vertical-align:middle;padding:8px 6px;line-height:1.45;overflow-wrap:anywhere}.pick-table th{font-size:13px;text-align:center}.pick-table th:nth-child(1){width:8%}.pick-table th:nth-child(2){width:8%}.pick-table th:nth-child(3){width:8%}.pick-table th:nth-child(4){width:9%}.pick-table th:nth-child(5){width:7%}.pick-table th:nth-child(6){width:7%}.pick-table th:nth-child(7){width:32%}.pick-table th:nth-child(8){width:11%}.pick-table th:nth-child(9){width:10%}.pick-table .score-cell,.pick-table .num-cell{text-align:center;white-space:nowrap}.pick-table .score-cell strong{font-size:16px}.pick-table .signal-cell strong{display:block;font-size:13px;line-height:1.4}.pick-table .cell-line{display:block;font-size:11.5px;line-height:1.5;white-space:normal}.pick-table .stock-cell span{display:block;line-height:1.35}.pick-table .stock-code{font-weight:700}.pick-table .sector-cell{font-size:12px;color:#475569;white-space:normal}.pick-table .pick-sub{display:block;font-size:11px}</style>", 1)
    page = page.replace("</style>", ".boll-target{color:#0f766e;font-weight:700}.boll-above{color:#64748b;font-weight:600}.boll-below{color:#b45309;font-weight:700}.divergence-yes{color:#dc2626;font-weight:700}.divergence-watch{color:#b45309;font-weight:700}.risk-flag{color:#b45309;font-weight:600}.risk-none{color:#94a3b8}.boll-cell,.divergence-cell,.daily-macd-cell{font-size:13px;line-height:1.35;white-space:nowrap}.risk-cell{font-size:12px;line-height:1.35;max-width:220px}</style>", 1)
    page = page.replace("</style>", ".bottom-table{width:100%;table-layout:fixed;border-collapse:collapse;font-size:13px;font-variant-numeric:tabular-nums}.bottom-table th,.bottom-table td{vertical-align:top;padding:9px 6px;line-height:1.45;overflow-wrap:break-word}.bottom-table th{padding:10px 5px;font-size:12px;font-weight:700;color:#475569;text-align:center;line-height:1.4;background:#f8fafc;border-bottom:2px solid #e2e8f0}.bottom-table td{text-align:center;color:#0f172a;border-bottom:1px solid #edf2f7}.bottom-table tr:nth-child(even) td{background:#fcfdff}.bottom-table tr:hover td{background:#f5faff}.bottom-table .stock-cell{text-align:left}.bottom-table th:nth-child(1){width:10%}.bottom-table th:nth-child(2){width:7.5%}.bottom-table th:nth-child(3){width:5.5%}.bottom-table th:nth-child(4){width:7.5%}.bottom-table th:nth-child(5){width:6.5%}.bottom-table th:nth-child(6){width:8%}.bottom-table th:nth-child(7){width:11%}.bottom-table th:nth-child(8){width:13.5%}.bottom-table th:nth-child(9){width:9.5%}.bottom-table th:nth-child(10){width:6.5%}.bottom-table th:nth-child(11){width:8%}.bottom-table th:nth-child(12){width:6.5%}.bottom-table td:nth-child(2),.bottom-table td:nth-child(3){white-space:nowrap}.bottom-sub{display:block;font-size:10.5px;line-height:1.35;font-weight:500;margin-top:1px}.bottom-levels{font-size:12px;line-height:1.45}.bottom-levels .lv{display:block;white-space:nowrap}.bottom-table .nb{white-space:nowrap}.bottom-levels .lv-k{color:#94a3b8;font-size:11px;margin-right:3px}.bottom-levels .lv-v{font-weight:700}.bottom-levels .lv-n{color:#94a3b8;font-size:10.5px;margin-left:3px}.bottom-ratio{font-weight:700}.bottom-pullback{color:#2563eb;font-weight:800}.bottom-right{color:#dc2626;font-weight:800}.bottom-left{color:#b45309;font-weight:800}.bottom-wait{color:#475569;font-weight:700}.bottom-broken{color:#15803d;font-weight:800}</style>", 1)
    page = page.replace("</style>", ".bottom-chase{color:#b45309;font-weight:800}.bottom-tight{color:#64748b;font-weight:600}.bottom-ready{color:#dc2626;font-weight:800}.bottom-code{display:block;white-space:nowrap}.bottom-rank{display:inline-block;min-width:16px;margin-right:5px;padding:0 4px;border-radius:9px;background:#e2e8f0;color:#475569;font-size:11px;font-weight:700;text-align:center;font-style:normal}.bottom-rank.rank-first{background:#dc2626;color:#fff}.bottom-first-tag{margin-left:5px;padding:0 5px;border-radius:8px;background:#fee2e2;color:#b91c1c;font-size:11px;font-weight:700}.bottom-decide{display:grid;gap:4px;margin:10px 0;padding:10px 12px;border:1px solid #fecaca;border-left:4px solid #dc2626;border-radius:8px;background:#fff7f7}.decide-title{font-size:12px;font-weight:700;color:#b91c1c;letter-spacing:1px}.decide-main{font-size:14px;font-weight:700;color:#0f172a;line-height:1.55}.decide-sub{font-size:12.5px;color:#64748b;line-height:1.5}</style>", 1)
    page = page.replace("</style>", ".daily-indicator{display:grid;gap:3px;min-width:145px;font-size:12px;line-height:1.35}.daily-unified{border-top:1px solid #e5e7eb;padding-top:3px;margin-top:1px}.indicator-buy{color:#dc2626;font-weight:700}.indicator-sell{color:#15803d;font-weight:700}.indicator-watch{color:#b45309;font-weight:700}.indicator-neutral{color:#475569;font-weight:600}</style>", 1)
    page = page.replace("</style>", ".watch-table{width:100%;table-layout:fixed}.watch-table th,.watch-table td{vertical-align:middle;padding:8px 7px;line-height:1.45;overflow-wrap:anywhere}.watch-table th{padding:8px 6px;font-size:13px;text-align:center}.watch-table td{text-align:center}.watch-table .stock-cell,.watch-table .daily-action,.watch-table .level-plan{text-align:left}.watch-table th:nth-child(1){width:36px}.watch-table th:nth-child(2){width:9%}.watch-table th:nth-child(3){width:8.5%}.watch-table th:nth-child(4){width:28%}.watch-table th:nth-child(5){width:15%}.watch-table th:nth-child(6){width:11%}.watch-table th:nth-child(7){width:21%}.watch-table th:nth-child(8){width:6.5%}.action-badge{font-size:14px;font-weight:800}.daily-action{display:grid;gap:3px;min-width:180px}.action-note{font-size:12px;line-height:1.5;color:#334155}.level-plan{display:grid;gap:3px;font-size:12.5px;min-width:132px}.plan-row{display:flex;align-items:baseline;gap:7px;white-space:nowrap}.plan-key{width:30px;color:#64748b;font-size:12px}.plan-price{font-weight:700}.plan-gap{font-size:11.5px;color:#94a3b8}.plan-add .plan-price{color:#dc2626}.plan-reduce .plan-price{color:#15803d}.plan-stop .plan-price{color:#475569}.plan-stable .plan-price{color:#b45309}.plan-stable-broken .plan-price{color:#dc2626;text-decoration:underline}.plan-gap-up{color:#dc2626}.price-cell{display:grid;gap:2px}.price-main{font-size:16px;font-weight:700}.price-sub{font-size:12px;color:#64748b}.action-summary{display:flex;flex-wrap:wrap;gap:6px 20px;margin:10px 0;padding:10px 12px;border:1px solid #e5e7eb;border-radius:8px;background:#f8fafc;font-size:13px;line-height:1.6}.sum-buy{color:#dc2626;font-weight:700}.sum-sell{color:#15803d;font-weight:700}.sum-hold{color:#b45309;font-weight:700}.sum-muted{color:#64748b}.action-row-buy .stock-cell{color:#dc2626;font-weight:700}.action-row-sell .stock-cell{color:#15803d;font-weight:700}.action-row-hold .stock-cell{color:#b91c1c;font-weight:700}.action-row-watch .stock-cell{color:#b45309;font-weight:700}</style>", 1)
    page = page.replace("</style>", ".watch-table .holding-editor{flex-wrap:wrap;white-space:normal;justify-content:center;gap:6px 8px}.watch-table .holding-editor label{flex:1 1 76px;min-width:0}.watch-table .holding-editor input.small{width:100%;min-width:0;box-sizing:border-box}.watch-table .holding-editor button{flex:1 1 100%;height:auto;padding:5px 6px;font-size:12px}@media (max-width:1200px){.watch-table .daily-action{min-width:0}.watch-table .level-plan{min-width:0}.watch-table .plan-row{flex-wrap:wrap;white-space:normal}.watch-table .price-main{font-size:15px}}</style>", 1)
    page = page.replace("</style>", ".watch-table .to-holding-details{min-width:84px}.watch-table .to-holding-details summary{cursor:pointer;color:#0f766e;font-weight:700;font-size:13px;list-style:none}.watch-table .to-holding-details summary::-webkit-details-marker{display:none}.watch-table .to-holding-details form{margin-top:6px}</style>", 1)
    page = re.sub(r"(<table class='watch-table'>.*?</table>)", r"<div class='watch-scroll'>\1</div>", page, flags=re.S)
    page = page.replace("</style>", """.watch-scroll{overflow-x:auto}.watch-search{display:flex;align-items:center;gap:10px;margin:8px 0 10px;padding:8px 10px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px}.watch-search label{font-weight:700;color:#334155}.watch-search input{min-width:260px;flex:0 1 360px}.watch-table{min-width:900px}
    .watch-table th:nth-child(1){width:3%}.watch-table th:nth-child(2){width:9%}
    .watch-table th:nth-child(3){width:17%}.watch-table th:nth-child(4){width:22%}
    .watch-table th:nth-child(5){width:15%}.watch-table th:nth-child(6){width:10%}
    .watch-table th:nth-child(7){width:18%}.watch-table th:nth-child(8){width:6%}
    .watch-table .stage-summary,.watch-table .daily-action,.watch-table .level-plan{min-width:0;max-width:100%;overflow-wrap:anywhere}
    .watch-table .stage-summary{text-align:left;font-size:13px;line-height:1.65}
    .watch-table .stage-summary small{color:#64748b;font-size:inherit}.watch-table .action-note{white-space:normal}
    .watch-table .plan-row{gap:4px;flex-wrap:wrap;white-space:normal}
    .watch-table .plan-key{width:auto;min-width:48px}
    .watch-table th:nth-child(3){width:15%}.watch-table th:nth-child(4){width:24%}
    .watch-table th:nth-child(5){width:18%}.watch-table th:nth-child(7){width:15%}
    .stock-explanation{text-align:left;font-size:13px;line-height:1.65;white-space:normal;overflow-wrap:anywhere}
    .stock-explanation .intraday-reference{white-space:nowrap}.stock-explanation p{margin:5px 0}.stock-explanation>p:not(.explanation-head),.stock-explanation>small{display:none}.stock-explanation strong{color:#334155}
    .stock-explanation .explanation-head{font-weight:700;color:#0f766e}
    .stock-explanation .explanation-alert{color:#b91c1c}
    .stock-explanation .explanation-buy{color:#dc2626}
    .stock-explanation .explanation-sell{color:#15803d}
    .stock-explanation .explanation-hold{color:#ca8a04}
    .stock-explanation .priority-stable{color:#b45309;font-weight:700}
    .watch-table .stage-summary .trend-rising{color:#dc2626;font-weight:700}
    .watch-table .stage-summary .trend-topping{color:#ca8a04;font-weight:700}
    .watch-table .stage-summary .trend-falling{color:#15803d;font-weight:700}
    .watch-table .stage-summary .trend-neutral{color:#64748b}
    .price-details summary{cursor:pointer;color:#2563eb;font-size:12px}
    </style>""", 1)
    page = page.replace('<th>个股状态</th>', '<th>入场方式与状态</th>').replace('<th>今日动作</th>', '<th>入场方式与状态</th>')
    page = page.replace('<th>关键价位</th>', '<th>参考价格</th>').replace('<th>参考价位</th>', '<th>参考价格</th>')
    page = page.replace("</style>", """.opportunity-group{margin-top:26px}.opportunity-group h3{margin:0 0 6px}.opportunity-group>p{margin:0 0 12px;font-size:13px}.opportunity-scroll{overflow-x:auto;border:1px solid #e2e8f0;border-radius:9px}.opportunity-table{width:100%;min-width:800px;table-layout:fixed;border-collapse:collapse;background:#fff}.opportunity-table th,.opportunity-table td{box-sizing:border-box;text-align:center;vertical-align:middle;padding:16px 14px;border:0;border-bottom:1px solid #e2e8f0;line-height:1.6;overflow-wrap:anywhere}.opportunity-table th{background:#f8fafc;padding:12px 14px;font-size:13px;color:#334155}.opportunity-table tbody tr:last-child td{border-bottom:0}.opportunity-table tbody tr:hover{background:#fafcff}.opportunity-table .stock-cell{text-align:left;color:#b45309;font-size:15px;font-weight:700}.opportunity-table .stock-cell span{display:block}.opportunity-table .stock-code{font-size:14px}.opportunity-table .opportunity-description{text-align:left;font-size:13px}.opportunity-description strong{display:block;font-size:14px}.opportunity-description p{margin:6px 0 0;color:#475569;line-height:1.7}.opportunity-table small{display:block;color:#64748b;font-size:12px;margin-top:4px}.opportunity-trend{font-size:13px;font-weight:700}.opportunity-rank{display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:50%;background:#f1f5f9;color:#64748b;font-size:12px;font-weight:700}.opportunity-table .level-plan{display:grid;width:max-content;min-width:0;gap:2px;margin:0 auto;text-align:left;font-variant-numeric:tabular-nums}.opportunity-table .plan-row{display:grid;grid-template-columns:34px 64px;gap:10px;white-space:nowrap}.opportunity-table .plan-price{text-align:right}.opportunity-table .price-main{display:block;font-size:18px;font-variant-numeric:tabular-nums}.opportunity-table .opportunity-empty{padding:30px;color:#64748b}</style>""", 1)
    page = page.replace("</style>", """.opportunity-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;width:100%;margin-top:22px;align-items:start}.opportunity-grid .opportunity-group{margin:0;min-width:0}.opportunity-group h3{font-size:16px}.opportunity-group>p{font-size:12px;line-height:1.6;min-height:38px}.opportunity-table{min-width:0}.opportunity-table th,.opportunity-table td{padding:10px 3px;line-height:1.5}.opportunity-table th{padding:10px 3px;font-size:12px}.opportunity-table .stock-cell{font-size:13px}.opportunity-table .stock-code{font-size:12px}.opportunity-table .opportunity-description,.opportunity-trend{font-size:12px}.opportunity-description strong{font-size:12px}.opportunity-description p{font-size:11.5px;margin-top:4px;line-height:1.6}.opportunity-table small{font-size:11px}.opportunity-rank{width:20px;height:20px;font-size:11px}.opportunity-table .plan-row{grid-template-columns:24px minmax(0,1fr);gap:3px}.opportunity-table .level-plan{width:100%;max-width:88px}.opportunity-table .price-main{white-space:nowrap}.opportunity-table .stock-code{white-space:nowrap}.opportunity-table .plan-key{width:auto;font-size:11px}.opportunity-table .plan-price{font-size:12px}.opportunity-table .price-main{font-size:15px}@media(max-width:1050px){.opportunity-grid{grid-template-columns:repeat(2,minmax(0,1fr));overflow-x:visible;padding-bottom:8px}}@media(max-width:700px){.opportunity-grid{grid-template-columns:1fr;overflow-x:visible;padding-bottom:8px}}</style>""", 1)

    page = page.replace("</style>", """
    :root{--status-up:#dc2626;--status-down:#15803d;--status-neutral:#ca8a04}
    .status-up,.stock-explanation .status-up,.up,.signal-buy,.action-buy,.minute-buy,.indicator-buy,.long-tech-buy,.capital-positive,.trend-rising{color:var(--status-up)!important}
    .status-down,.stock-explanation .status-down,.down,.signal-sell,.action-sell,.minute-sell,.indicator-sell,.long-tech-sell,.capital-negative,.trend-falling,.explanation-alert,.plan-stable-broken .plan-price,.plan-stop .plan-price,.boll-below{color:var(--status-down)!important}
    .status-neutral,.stock-explanation .status-neutral,.stock-explanation .explanation-head:not(.status-up):not(.status-down),.trend-neutral,.trend-topping,.action-watch,.action-hold,.minute-watch,.indicator-watch,.indicator-neutral,.long-tech-watch,.long-tech-hold,.recommendation-watch,.recommendation-neutral,.capital-watch,.stage-1,.stage-3,.bottom-wait,.bottom-chase,.bottom-tight,.divergence-watch,.sum-hold,.sum-muted,.priority-stable,.position-middle{color:var(--status-neutral)!important}
    .action-row-hold .stock-cell,.action-row-watch .stock-cell{color:var(--status-neutral)!important}
    </style>""", 1)
    page = page.replace('<th>今日动作与说明</th>', '<th>入场方式与状态</th>')
    page = page.replace('</style>', """.entry-detail{margin-top:7px;font-size:12px;text-align:left}.entry-detail summary{cursor:pointer;color:#64748b}.entry-detail p{display:block!important;margin:5px 0}.entry-prices{font-size:13px;line-height:1.7;text-align:left}.entry-prices .entry-distance{white-space:nowrap}.entry-prices small{display:block;color:#64748b;font-size:11px}.entry-kind{font-weight:700}.stock-explanation .entry-inline-status{display:inline;font-size:12px;font-weight:500}.watch-table .stock-trend{font-size:13px;line-height:1.65;margin-top:4px;white-space:normal}.watch-table .stock-explanation .intraday-reference{white-space:normal;overflow-wrap:normal}.watch-table th:nth-child(3){width:12%}.watch-table th:nth-child(4){width:27%}.entry-legend{font-size:12px;color:#64748b}</style>""",1)
    page = page.replace('<th>入场方式与状态</th>', '<th>当日操作</th>')
    page = page.replace('</style>', """
    .watch-table{min-width:1440px}
    .watch-table th:nth-child(1){width:3%}.watch-table th:nth-child(2){width:9%}
    .watch-table th:nth-child(3){width:20%}.watch-table th:nth-child(4){width:20%}.watch-table th:nth-child(5){width:21%}
    .watch-table th:nth-child(6){width:8%}.watch-table th:nth-child(7){width:14%}.watch-table th:nth-child(8){width:5%}
    .watch-table th,.watch-table td{padding-left:8px;padding-right:8px}
    .watch-table th:nth-child(2),.watch-table th:nth-child(3),.watch-table th:nth-child(4),.watch-table th:nth-child(5),.watch-table td:nth-child(2),.watch-table td:nth-child(3),.watch-table td:nth-child(4),.watch-table td:nth-child(5){text-align:left}
    .watch-table .trend-cell .stock-trend{font-weight:700;margin-top:4px}
    .watch-table .trend-cell .stage-summary{gap:1px}
    .watch-table td{padding-top:7px;padding-bottom:7px}
    .watch-table .stock-cell,.watch-table .stock-cell small,.watch-table .stock-trend,.watch-table .stage-summary,.watch-table .stage-summary small,.watch-table .stock-explanation,.watch-table .entry-prices,.watch-table .entry-prices small{font-size:14px}
    .watch-table .stock-cell .stage-summary{margin-top:4px;gap:1px}
    .watch-table .stage-summary b,.watch-table .stage-summary small{white-space:nowrap}
    .watch-table .entry-prices{line-height:1.65}.watch-table .reference-status{display:inline;font-size:13px}.watch-table .entry-prices,.watch-table .entry-prices small,.watch-table th:nth-child(5){font-size:13px}
    .watch-table .stock-explanation p{margin:2px 0}.watch-table .entry-distance{white-space:normal}
    .watch-table .operation-price{white-space:normal;overflow-wrap:anywhere}
    </style>""",1)
    return page


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/":
            import page_runtime
            body, content_type = page_runtime.get(render_page), "text/html; charset=utf-8"
        elif path == '/api/watch-live':
            import watch_live
            body, content_type = json.dumps(watch_live.snapshot(),ensure_ascii=False), 'application/json; charset=utf-8'
        elif path in ('/api/gold-market','/api/gold-market/view'):
            import gold_market
            body = gold_market.render() if path.endswith('/view') else json.dumps(gold_market.snapshot(),ensure_ascii=False)
            content_type = 'text/html; charset=utf-8' if path.endswith('/view') else 'application/json; charset=utf-8'
        elif path in ('/api/gold-context', '/api/gold-context/view'):
            import gold_context
            body = gold_context.render() if path.endswith('/view') else json.dumps(gold_context.snapshot(),ensure_ascii=False)
            content_type = 'text/html; charset=utf-8' if path.endswith('/view') else 'application/json; charset=utf-8'
        elif path == '/api/gold-holdings/view':
            import gold_holdings
            body,content_type=gold_holdings.render(),'text/html; charset=utf-8'
        elif path == "/api/stock-search":
            query = parse_qs(parsed.query).get("q", [""])[0][:40]
            existing = {s.code for s in load_stocks(DATA_FILE)}
            body = json.dumps({"items": [dict(r, exists=r["code"] in existing) for r in stock_search.search(query)]}, ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/api/lookup":
            code = parse_qs(parsed.query).get("code", [""])[0].strip()
            if len(code) != 6 or not code.isdigit():
                self._error(400, "股票代码必须是 6 位数字")
                return
            existing = any(item.code == code for item in load_stocks(DATA_FILE))
            body = json.dumps({"code": code, "name": lookup_stock_name(code), "exists": existing}, ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/report":
            results = get_results()
            indexes, sentiment, capital_rank, capital_outflow = get_market_context(results)
            results = enrich_capital_context(results, capital_rank, capital_outflow)
            intraday_signals = get_intraday_context(results)
            youzi = get_youzi_context()
            body, content_type = markdown_report(results, indexes=indexes, sentiment=sentiment, capital_rank=capital_rank, capital_outflow=capital_outflow, intraday_signals=intraday_signals, youzi=youzi), "text/markdown; charset=utf-8"
        elif path == "/api/summary":
            results = get_results()
            indexes, sentiment, capital_rank, capital_outflow = get_market_context(results)
            results = enrich_capital_context(results, capital_rank, capital_outflow)
            intraday_signals = get_intraday_context(results)
            youzi = get_youzi_context()
            plans = {r["stock"].code: _daily_action(r["stock"], r, intraday_signals.get(r["stock"].code, {})) for r in results}
            body = json.dumps({"indexes": [item.__dict__ for item in indexes], "sentiment": sentiment, "capital_rank": [item.__dict__ for item in capital_rank], "capital_outflow": [item.__dict__ for item in capital_outflow], "youzi": youzi, "intraday_signals": intraday_signals, "stocks": [{"code": r["stock"].code, "name": r["stock"].name, "plan": plans[r["stock"].code], "decision": plans[r["stock"].code]["label"], "levels": plans[r["stock"].code]["levels"]} for r in results]}, ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/api/bottom-volume-rounds":
            body = json.dumps(bottom_volume_schedule.read(), ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/api/strength-paper/quote":
            from live_quotes import fetch_realtime_quotes
            code = parse_qs(urlparse(self.path).query).get('code',[''])[0]
            quote = fetch_realtime_quotes([code]).get(code,{}) if len(code)==6 and code.isdigit() else {}
            body = json.dumps({'price':quote.get('price'),'updated_at':quote.get('updated_at','')},ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/api/strength-paper/view":
            import strength_paper
            body = strength_paper.render()
            content_type = "text/html; charset=utf-8"
        elif path == "/api/opportunity-holdings/view":
            import opportunity_holdings_view
            body = opportunity_holdings_view.render()
            content_type = "text/html; charset=utf-8"
        elif path == "/api/opportunity-holdings":
            body = json.dumps(opportunity_holdings.snapshot(), ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/api/wave-focus":
            import wave_focus
            body = json.dumps(wave_focus.snapshot(), ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/api/trade-form-defaults":
            import trade_form_defaults
            body = json.dumps(trade_form_defaults.snapshot(parse_qs(parsed.query)), ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/api/sold-stock-quotes":
            import sold_stock_quotes
            body = json.dumps(sold_stock_quotes.snapshot(), ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/api/triple-holdings":
            body = json.dumps(triple_volume_holdings.snapshot(), ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/api/market-warning":
            body = json.dumps(market_warning.snapshot(), ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/api/233":
            body = json.dumps(core233.snapshot(), ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path in {"/api/daily-pick", "/api/opportunities"}:
            body = json.dumps(opportunity_service.snapshot(), ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
        elif path == "/strategy-history":
            body, content_type = strategy_views.history_page(), "text/html; charset=utf-8"
        elif path == "/bottom-pullback-research":
            body, content_type = strategy_views.bottom_pullback_research_page(), "text/html; charset=utf-8"
        elif path == "/strategy-research":
            body, content_type = strategy_views.research_page(), "text/html; charset=utf-8"
        elif path == "/api/strategy-history":
            body, content_type = json.dumps(strategy_store.history(), ensure_ascii=False), "application/json; charset=utf-8"
        else:
            self.send_error(404)
            return
        encoded = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", "0"))
        form = parse_qs(self.rfile.read(length).decode("utf-8"), keep_blank_values=True)
        values = {key: items[0] for key, items in form.items()}
        if path in ('/api/strength-paper/add','/api/strength-paper/sell'):
            import strength_paper
            try:strength_paper.transact(path.rsplit('/',1)[-1],values)
            except (ValueError,TypeError) as exc:
                self._error(400,str(exc));return
            self.send_response(303)
            self.send_header('Location','/#strength-paper')
            self.end_headers();return
        if path in ('/api/gold-holdings/add','/api/gold-holdings/sell','/api/gold-holdings/quote'):
            import gold_holdings
            try:gold_holdings.transact(path.rsplit('/',1)[-1],values)
            except (ValueError,TypeError) as exc:
                self._error(400,str(exc));return
            self.send_response(303)
            self.send_header('Location','/#gold-holdings')
            self.end_headers();return
        if path in {"/api/opportunity-holdings/add", "/api/opportunity-holdings/sell"}:
            try:
                opportunity_holdings.transact(path.rsplit('/', 1)[-1], values)
            except ValueError as exc:
                self._error(400, str(exc))
                return
            self.send_response(303)
            self.send_header("Location", "/#opportunity-holdings")
            self.end_headers()
            return
        if path in {"/api/triple-holdings/add", "/api/triple-holdings/sell"}:
            try:
                triple_volume_holdings.transact(path.rsplit('/', 1)[-1], values)
            except ValueError as exc:
                self._error(400, str(exc))
                return
            self.send_response(303)
            self.send_header("Location", "/#triple-holdings")
            self.end_headers()
            return
        if path == "/api/opportunities/scan":
            opportunity_service.request_scan()
            self.send_response(303)
            self.send_header("Location", "/#dynamic-pick")
            self.end_headers()
            return
        stocks = load_stocks(DATA_FILE)
        code = values.get("code", "").strip()
        if path == "/api/add":
            if not code:
                try:
                    match = stock_search.resolve(values.get("name", ""))
                    code = match["code"]
                    values["name"] = match["name"]
                except ValueError as exc:
                    self._error(400, str(exc))
                    return
            if len(code) != 6 or not code.isdigit():
                self._error(400, "股票代码必须是 6 位数字")
                return
            if any(s.code == code for s in stocks):
                self._error(409, "该股票已经在自选列表")
                return
            name = values.get("name", "").strip() or lookup_stock_name(code) or code
            stocks.append(blank_stock(code, name, values.get("industry", "").strip()))
        elif path == "/api/delete-batch":
            raw_codes = values.get("codes", "")
            codes = {item.strip() for item in raw_codes.split(",") if len(item.strip()) == 6 and item.strip().isdigit()}
            if not codes:
                self._error(400, "请至少选择一只股票")
                return
            stocks = [s for s in stocks if s.code not in codes]
        elif path == "/api/delete":
            stocks = [s for s in stocks if s.code != code]
        elif path == "/api/update":
            target = next((s for s in stocks if s.code == code), None)
            if target is None:
                self._error(404, "股票不存在")
                return
            was_holding = target.holding
            try:
                target.holding_qty = max(0.0, float(values.get("holding_qty", "0") or 0))
                target.holding_cost = max(0.0, float(values.get("holding_cost", "0") or 0))
            except ValueError:
                self._error(400, "持仓数量和成本必须是数字")
                return
        else:
            self._error(404, "接口不存在")
            return
        if path == "/api/delete":
            strategy_store.reset_plan(code)
        elif path == "/api/delete-batch":
            for deleted_code in codes:
                strategy_store.reset_plan(deleted_code)
        elif path == "/api/update" and was_holding != target.holding:
            strategy_store.reset_plan(code)
        save_stocks(DATA_FILE, stocks)
        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()

    def _error(self, status: int, message: str):
        encoded = message.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def log_message(self, fmt, *args):
        print(f"[{datetime.now():%H:%M:%S}] {fmt % args}")


if __name__ == "__main__":
    port = int(os.environ.get("QUANT_PORT", "8877"))
    print(f"量化分析报告：http://127.0.0.1:{port}")
    print(f"数据文件：{DATA_FILE}")
    bottom_volume_schedule.start_background()
    import bottom_volume_resonance
    bottom_volume_resonance.start_background()
    import sustained_strength
    sustained_strength.start()
    import regulatory_filter
    regulatory_filter.start()
    import strength_concepts
    strength_concepts.start()
    import strength_paper
    strength_paper.start()
    import gold_market
    gold_market.start()
    import gold_context
    gold_context.start()
    opportunity_holdings.start_background()
    triple_volume_holdings.start_background()
    market_warning.start_background()
    import capital_flow_board
    capital_flow_board.start_background()
    import capital_daily_board
    capital_daily_board.start_background()
    opportunity_service.start_background()
    core233.start_background()
    import watch_live
    watch_live.start()
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()

