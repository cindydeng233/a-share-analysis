"""Live confirmation overlay for stable daily triple-volume candidates."""
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
import threading
import time
import json
import os
import tempfile
from pathlib import Path
from strategy_engine import closed_rows, expected_bar_date, quote_fresh
from trial_signals import minute_evidence, trading
from triple_stop_confirmation import confirm

_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='triple-trial')
_lock = threading.Lock()
_cache, _pending = {}, set()
FILE = Path(__file__).resolve().parent/'data/bottom_volume_trial_state.json'
_saved = None


def evaluate(p, quote, daily, m15, m5, now=None):
    now = now or datetime.now()
    def state(label, note, tone='neutral', **extra):
        return dict(label=label, note=note, tone=tone, actionable=False, **extra)
    stop = float(p.get('stop') or 0)
    price = float(quote.get('price') or 0)
    fresh = quote_fresh(quote.get('updated_at'), now)
    history = closed_rows(daily, now)
    start = p.get('stop_date') or p.get('signal_date', '')
    broken = next((b for b in history if b[0] > start and b[2] < stop), None)
    failure = confirm(m5, stop, now) if stop > 0 else {}
    if p.get('broken') or broken or failure.get('confirmed'):
        return state('有效跌破｜本次计划失效', '保护位已失效，旧回踩信号不恢复；持仓按退出规则处理', 'down')
    if fresh and 0 < price <= stop:
        return state('跌破保护位｜暂停入场', '现价低于保护位，等待有效跌破确认', 'down')
    if not history or history[-1][0] != expected_bar_date(now):
        return state('历史候选｜日线待更新', '保留名单；日线未对齐，暂停试仓推荐')
    day = p.get('pullback_day')
    bar = next((b for b in history if b[0] == day), None)
    confirmed_day = p.get('pullback_date', '')
    if not bar or not confirmed_day or confirmed_day > history[-1][0]:
        return state('等待回踩确认', '尚无完整的缩量回踩与后续企稳记录')
    trigger = bar[3]  # normalized daily columns: date/open/close/high/low/volume
    # Fix this limit to the historical pullback high, never to current price.
    cap = round(trigger * 1.015, 2)
    if not (0 < stop < trigger):
        return state('入场区间待评估', '保护价与回踩高点不构成有效买入区间')
    base = dict(trigger=trigger, upper=cap, stop=stop, pullback_day=day)
    if not trading(now):
        return state('回踩记录｜非交易时段', '保留日线候选；开盘后重新确认价格和量能', **base)
    if not fresh:
        return state('回踩守住｜报价待更新', '实时价格未对齐，不升级试仓', **base)
    e = minute_evidence(m15, now, 15)
    if not e.get('available'):
        return state('回踩守住｜等待转强', e.get('reason', '分钟数据待更新'), **base)
    if not failure.get('available'):
        return state('回踩守住｜等待转强', '5分钟风控数据待更新，不升级试仓', **base)
    if float(e.get('day_low', 0)) <= stop:
        return state('盘中触及保护位｜暂停试仓', '今日曾触及保护位，等待新的完整确认', **base)
    if price > cap:
        return state('等待回踩｜不追价', '现价超过固定试仓上限', **base)
    if e['close'] <= trigger or price <= trigger:
        return state('回踩守住｜等待转强', '等待15分钟收盘站上回踩日高点', **base)
    if e['close'] > cap:
        return state('已转强｜等待回踩', '确认收盘已超过试仓上限，等待区间内重新确认', **base)
    if e['volume_ratio'] < 1.2:
        return state('突破待确认｜量能不足', '同时间段量比未达到1.2倍', **base)
    return dict(label='回踩转强｜试仓观察', tone='up', actionable=True,
                note=f"回踩日 {day} 高点 {trigger:.2f}；15分钟收盘 {e['close']:.2f}；同时间量比 {e['volume_ratio']:.2f}（至少3日）；确认 {e['stamp']}；上限固定为高点上方1.5%，参数待回测；T+1下当天新买通常不可当天卖出",
                stamp=e['stamp'], **base)


def _fetch(code):
    import swing_points
    import intraday_points
    try:
        daily = swing_points._fetch(code, 'day')
        m15 = intraday_points._fetch_bars(code, 'm15')
        m5 = intraday_points._fetch_bars(code, 'm5')
        with _lock:
            _cache[code] = (time.time(), daily, m15, m5)
    except Exception:
        # Failed fetches do not replace previously valid data or block the page.
        pass
    finally:
        with _lock:
            _pending.discard(code)


def snapshot(p, quote=None):
    global _saved
    code = p['code']
    with _lock:
        cached = _cache.get(code)
        if (not cached or time.time()-cached[0] > 30) and code not in _pending:
            _pending.add(code)
            _pool.submit(_fetch, code)
    data = cached[1:] if cached else ([], [], [])
    result = evaluate(p, quote or {}, *data)
    key = '|'.join(str(p.get(k,'')) for k in ('code','signal_date','pullback_day','stop_date','stop'))
    with _lock:
        if _saved is None:
            try: _saved=json.loads(FILE.read_text(encoding='utf8'))
            except (OSError,ValueError): _saved={}
        old = _saved.get(key,{})
        if old.get('label')=='有效跌破｜本次计划失效':
            return dict(old, actionable=False)
        if result.get('actionable') or result['label']=='有效跌破｜本次计划失效':
            if old != result:
                _saved[key] = result
                try:
                    FILE.parent.mkdir(parents=True,exist_ok=True)
                    with tempfile.NamedTemporaryFile('w',encoding='utf8',dir=FILE.parent,delete=False) as f:
                        json.dump(_saved,f,ensure_ascii=False);temp=f.name
                    os.replace(temp,FILE)
                except OSError:
                    pass
        elif result['label']=='回踩记录｜非交易时段' and old.get('actionable'):
            return dict(old,label='最近试仓信号｜非实时',actionable=False,tone='neutral',
                        note=old.get('note','')+'；非交易时段保留记录，开盘重新确认')
    return result
