"""Causal swing-entry observations; no orders, targets invented, or exit overrides."""
from datetime import datetime, timedelta
import math

from entry_methods import number
from intraday_trading import latest_slot
from strategy_engine import VERSION, expected_bar_date, quote_fresh
from trial_signals import SLOTS5, SLOTS15, minute_evidence, trading


def valid_bars(raw, now, interval):
    slots = SLOTS5 if interval == 5 else SLOTS15
    bars = {}
    for row in raw or []:
        try:
            stamp = str(row[0])[:12]
            end = datetime.strptime(stamp, '%Y%m%d%H%M')
            o, c, h, low, v = map(float, row[1:6])
            if stamp[8:] not in slots or end + timedelta(minutes=1) > now:
                continue
            if not all(math.isfinite(x) for x in (o, c, h, low, v)):
                continue
            if min(o, c, low, v) <= 0 or h < max(o, c, low) or low > min(o, c):
                continue
            bars[stamp] = (stamp, o, c, h, low, v)
        except (ValueError, TypeError, IndexError):
            continue
    return [bars[k] for k in sorted(bars)]


def setup(frames, now):
    """First current-day volume breakout, then first distinct reduced-volume retest."""
    bars = valid_bars((frames.get('m15') or {}).get('swing_bars'), now, 15)
    five = valid_bars((frames.get('m5') or {}).get('swing_bars'), now, 5)
    if not bars or not five or bars[-1][0] != latest_slot(now, SLOTS15) or five[-1][0] != latest_slot(now, SLOTS5):
        return {}
    for i in range(4, len(bars)):
        b = bars[i]
        if b[0][:8] != now.strftime('%Y%m%d'):
            continue
        trigger = round(max(x[3] for x in bars[i-4:i]) + .01, 2)
        if b[2] < trigger or b[2] <= b[1]:
            continue
        event_time = datetime.strptime(b[0], '%Y%m%d%H%M') + timedelta(minutes=1)
        evidence = minute_evidence(bars[:i+1], event_time, 15)
        if not (evidence.get('available') and evidence.get('rising') and evidence.get('volume_ratio', 0) >= 1.2):
            continue
        later = [x for x in five if x[0] > b[0]]
        result = dict(trigger=trigger, breakout_at=b[0], volume_ratio=evidence['volume_ratio'], retest=False)
        # A failed first breakout is not silently reset into another fresh buy signal.
        if any(x[2] < trigger or x[4] < trigger * .997 for x in later):
            return dict(result, failed=True)
        touch = next((j for j, x in enumerate(later) if x[4] <= trigger * 1.003), None)
        if touch is not None and touch < len(later)-1:
            retest, last, previous = later[touch], later[-1], later[-2]
            # All bars after the breakout must be present, including around lunch.
            expected = [now.strftime('%Y%m%d')+s for s in SLOTS5
                        if b[0] < now.strftime('%Y%m%d')+s <= last[0]]
            continuous = [x[0] for x in later] == expected
            result['retest'] = (continuous and retest[5] <= b[5]/3 * .8
                                and last[2] > last[1] and last[2] > previous[3]
                                and last[2] >= trigger)
            result['retest_at'] = retest[0]
        return result
    return {}


def evaluate(stock, signal, action, now=None):
    """Return a display context only when it is safe to replace a buy/wait context."""
    now = now or datetime.now()
    context = action.get('operation_context') or {}
    label = context.get('label', '')
    allowed = ('', '买入观察', '买入预警', '等待止跌', '买点待确认', '突破保持',
               '突破后观察', '突破后持有观察', '突破回踩观察', '等待信号')
    t = action.get('intraday') or {}
    p = (action.get('entry') or {}).get('primary') or {}
    w = action.get('early_warning') or {}
    if (label not in allowed or action.get('label') in ('退出风险', '止损', '回避')
            or t.get('side') == 'sell' or (w.get('active') and w.get('side') == 'sell')
            or (t.get('side') == 'risk' and t.get('note') != '日线减仓风险优先，暂停日内买点')
            or p.get('actionable') or (t.get('triggered') and t.get('side') == 'buy')):
        return None
    f = signal.get('strategy_features') or {}
    frames = (signal.get('minute_resonance') or {}).get('minute_resonance') or {}
    m5, m15 = frames.get('m5') or {}, frames.get('m15') or {}
    e = m5.get('entry_evidence') or {}
    fresh = (trading(now) and quote_fresh(stock.updated_at, now) and f.get('version') == VERSION
             and f.get('bar_date') == expected_bar_date(now) and m15.get('available')
             and m15.get('last_stamp') == latest_slot(now, SLOTS15)
             and e.get('available') and e.get('stamp') == latest_slot(now, SLOTS5))
    if not fresh:
        return None
    early = label in ('买入观察', '买入预警')
    result = dict(context, label='反弹观察｜初步止跌', tone='neutral', swing=True) if early else None
    if result:
        result['note'] = context.get('note', '') + '；仅有短周期止跌证据，尚未完成波段启动与回踩确认'
    # Missing refreshed daily fields must not become a bullish assumption.
    if not all(k in f for k in ('ma5', 'previous_ma5', 'slope20', 'previous_high')):
        return result
    repaired = (number(f.get('close')) >= number(f['ma5']) > 0
                and (number(f['ma5']) >= number(f['previous_ma5'])
                     or number(f.get('close')) > number(f['previous_high'])))
    if not repaired or m15.get('falling'):
        return result
    event = setup(frames, now)
    if not event or event.get('failed'):
        return result
    levels = action.get('levels') or {}
    stop, price = number(levels.get('stop')), number(stock.price)
    trigger = event['trigger']
    if not (trigger > stop > 0 and price >= trigger and number(e.get('day_low')) > stop):
        return result
    cap = round(trigger + min(number(f.get('atr')) * .25, trigger * .015), 2)
    original_cap = number(levels.get('entry_max'))
    if original_cap > 0:
        cap = min(cap, original_cap)
    if cap < trigger or price > cap:
        return dict(label='波段观察｜等待回踩', tone='neutral', swing=True,
                    summary='已偏离入场区，不追价', note='15分钟放量启动已出现；现价超出固定突破区间，等待回踩后重新确认')
    targets = [number(f.get('pressure')), number(levels.get('reduce')), number(f.get('ma20'))]
    target = min((x for x in targets if x > cap), default=0)
    mode = '弱势反弹' if f['slope20'] < 0 else '趋势波段'
    trial = event['retest'] and number(e.get('volume_ratio')) >= .8 and target > cap
    reason = (f'日线收盘修复5日线；{mode}（20日线斜率）；'
              f"15分钟突破前4根高点 {trigger:.2f}，同时间段量比 {event['volume_ratio']:.2f}；"
              f"启动时间 {event['breakout_at']}；首回踩时间 {event.get('retest_at', '尚未出现')}；"
              '首回踩每分钟成交量≤启动线80%，后续5分钟阳线收复前一根高点才升级试仓；'
              '目标取已知上方压力/20日线的最近值；不设统一1.5倍门槛；参数未经收益回测。'
              '日内信号仅供试仓观察，A股T+1可能无法当天止损。')
    return dict(label='波段试仓｜回踩承接' if trial else '波段启动观察', tone='up' if trial else 'neutral',
                swing=True, lower=trigger, upper=cap, stop=stop, target=target,
                space_hint=mode, note=reason, stamp=e['stamp'],
                swing_stage='trial' if trial else 'start')


def apply(stock, signal, action, now=None):
    now = now or datetime.now()
    result = evaluate(stock, signal, action, now)
    if result:
        if result.get('swing_stage'):
            from observation_rules import remember
            if not remember(stock.code, now.strftime('%Y-%m-%d'), 'buy', result['stamp']):
                return
        action['operation_context'] = result
