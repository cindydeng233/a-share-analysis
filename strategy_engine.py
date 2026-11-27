"""Closed-bar strategy rules shared by screening, plans and historical replay."""
from __future__ import annotations

from datetime import datetime, timedelta
import math

VERSION = 3

# Exchange holidays needed for date freshness; weekends are handled separately.
# Keep this list explicit and extend it from the official SSE/SZSE calendar each year.
EXCHANGE_HOLIDAYS = {
    '20260925',  # 2026 Mid-Autumn Festival
    '20261001', '20261002', '20261003', '20261004', '20261005', '20261006', '20261007',
}

def is_exchange_holiday(day):
    return str(day).replace('-', '')[:8] in EXCHANGE_HOLIDAYS

def is_trading_day(day):
    return day.weekday() < 5 and not is_exchange_holiday(day.strftime('%Y%m%d'))
STRATEGIES = {"trend": "趋势整理再启动", "platform": "平台蓄势突破", "reversal": "低位反转"}


def mean(values):
    return sum(values) / len(values) if values else 0.0


def ema(values, period):
    result = []
    for value in values:
        result.append(value if not result else result[-1] + 2 / (period + 1) * (value - result[-1]))
    return result


def normalize(rows):
    """Source columns: date, open, close, high, low, volume (lots)."""
    bars = {}
    for row in rows:
        try:
            day = str(row[0])[:10].replace("-", "")
            if len(day) != 8 or not day.isdigit():
                continue
            o, c, h, low, v = map(float, row[1:6])
            if not all(math.isfinite(x) for x in (o, c, h, low, v)):
                continue
            if min(o, c, h, low) <= 0 or v < 0 or h < max(o, c, low) or low > min(o, c):
                continue
            bars[day] = (day, o, c, h, low, v)
        except (ValueError, TypeError, IndexError):
            continue
    return [bars[key] for key in sorted(bars)]


def closed_rows(rows, now=None):
    now = now or datetime.now()
    today = now.strftime("%Y%m%d")
    return [b for b in normalize(rows) if b[0] < today or
            (b[0] == today and now.weekday() < 5 and now.strftime("%H:%M") >= "15:05")]


def expected_bar_date(now=None):
    now = now or datetime.now()
    day = now if now.strftime("%H:%M") >= "15:05" else now - timedelta(days=1)
    while not is_trading_day(day):
        day -= timedelta(days=1)
    return day.strftime("%Y%m%d")


def quote_fresh(stamp, now=None, max_age=180):
    digits = "".join(c for c in str(stamp) if c.isdigit())
    if len(digits) == 12:
        digits += "00"
    try:
        from fast_dates import minute_date
        if len(digits) < 14:
            return False
        updated = minute_date(digits[:12]).replace(second=int(digits[12:14]))
        age = ((now or datetime.now()) - updated).total_seconds()
        return -30 <= age <= max_age
    except ValueError:
        return False


def prepare(rows):
    bars = normalize(rows)
    close = [b[2] for b in bars]
    dif = [a - b for a, b in zip(ema(close, 12), ema(close, 26))]
    return {"bars": bars, "close": close, "dif": dif, "dea": ema(dif, 9)}


def features(series, index=None):
    index = len(series["bars"]) - 1 if index is None else index
    if index < 119:
        return None
    bars = series["bars"][:index + 1]
    c = series["close"][:index + 1]
    dif, dea = series["dif"][:index + 1], series["dea"][:index + 1]
    ma20, ma60 = mean(c[-20:]), mean(c[-60:])
    slope = ma60 / mean(c[-65:-5]) - 1
    hist = dif[-1] - dea[-1]
    rising = dif[-1] > dif[-3] and hist >= dif[-2] - dea[-2]
    prior = bars[-21:-1]
    upper, lower = max(b[3] for b in prior), min(b[4] for b in prior)
    atr = mean([max(bars[i][3] - bars[i][4], abs(bars[i][3] - c[i-1]), abs(bars[i][4] - c[i-1]))
                for i in range(len(bars)-14, len(bars))])
    vr = bars[-1][5] / max(mean([b[5] for b in bars[-21:-1]]), 1)
    short_range = max(b[3] for b in bars[-6:-1]) - min(b[4] for b in bars[-6:-1])
    long_range = upper - lower
    shrink = mean([b[5] for b in bars[-6:-1]]) <= mean([b[5] for b in bars[-21:-6]]) * 0.95
    contract = short_range <= long_range * 0.65
    stop = min(b[4] for b in bars[-6:]) - atr * 0.35
    anchors = [min(b[4] for b in bars[-6:]), ma20, ma60]
    support = max(x for x in anchors if x <= c[-1])
    pivot_highs = [bars[i][3] for i in range(len(bars)-60, len(bars)-2)
                  if bars[i][3] >= max(b[3] for b in bars[i-2:i])
                  and bars[i][3] >= max(b[3] for b in bars[i+1:i+3])]
    overhead = [v for v in pivot_highs + [max(b[3] for b in bars[-6:-1])] if v > c[-1]]
    trend = "上升" if c[-1] > ma60 and ma20 >= ma60 and slope > 0 else (
        "下降" if c[-1] < ma60 and slope < 0 else ("修复" if rising else "整理"))
    # Pivots need two later bars; they only become visible at their confirmation date.
    pivots = [i for i in range(max(2, len(c)-120), len(c)-2)
              if c[i] <= min(c[i-2:i]) and c[i] <= min(c[i+1:i+3])]
    divergence = False
    if len(pivots) >= 2:
        a, b = pivots[-2:]
        divergence = 5 <= b-a and len(c)-1-b <= 30 and c[b] < c[a] and dif[b] > dif[a]
    from pullback_structure import support as structural_support
    return {"pullback_structure": structural_support(bars, trend, ma20),
            "bar_date": bars[-1][0], "close": c[-1], "ma20": ma20, "ma60": ma60,
            "ma5": mean(c[-5:]), "previous_ma5": mean(c[-6:-1]),
            "previous_high": bars[-2][3], "previous_close": c[-2],
            "slope20": ma20 / mean(c[-21:-1]) - 1,
            "slope60": slope, "trend": trend, "trigger": round(upper + 0.01, 2),
            "support": round(support, 2), "stop": round(max(0.01, stop), 2),
            "pressure": round(min(overhead), 2) if overhead else 0.0, "atr": atr,
            "volume_ratio": vr, "shrink": shrink, "contract": contract,
            "width": upper / lower - 1, "rising": rising, "dif": dif[-1], "dea": dea[-1],
            "divergence": divergence, "return20": c[-1] / c[-21] - 1,
            "amount20": mean([b[2]*b[5]*100 for b in bars[-20:]]),
            "liquid": bars[-1][5] > 0, "version": VERSION}


def candidates_at(series, index=None, relaxed_trial=False):
    f = features(series, index)
    if not f or not f["liquid"] or f["amount20"] < 50_000_000:
        return []
    price, trigger = f["close"], f["trigger"]
    if price > trigger * 1.06 or price < trigger * 0.90 or f["stop"] >= price:
        return []
    if (trigger - f["stop"]) / trigger > 0.12:
        return []
    matches = []
    if f["trend"] == "上升" and f["contract"] and f["shrink"] and f["rising"]:
        matches.append(("trend", "60日线向上；整理缩量收窄；MACD动能回升"))
    if f["width"] <= 0.16 and f["slope60"] >= -0.005 and f["contract"] and f["rising"]:
        matches.append(("platform", "平台收窄；60日线走平或向上；动能改善"))
    if f["divergence"] and f["rising"] and price >= f["ma20"]:
        matches.append(("reversal", "已确认底背离；站回20日线；动能修复"))
    if relaxed_trial and not matches and f['trend'] == '上升' and f['rising'] and (f['contract'] or f['shrink']):
        matches.append(('trend', '60日线向上；缩量或收窄满足一项；动能改善'))
    stage = "收盘确认" if price >= trigger and f["volume_ratio"] >= 1.5 else (
        "突破待量能" if price >= trigger else ("接近触发" if price >= trigger * 0.98 else "蓄势观察"))
    score = round(min(100, 50 + 10*f["contract"] + 10*f["shrink"] + 10*f["rising"]
                      + max(0, 20 - abs(price/trigger - 1)*300)), 1)
    return [{**f, "strategy": key, "strategy_name": STRATEGIES[key], "reason": reason,
             "stage": stage, "score": score, "risk_note": "事件与行业强度未核验",
             "entry_max": round(trigger + min(f["atr"] * 0.5, trigger * 0.03), 2)}
            for key, reason in matches]


def candidate_state(item, quote=None, now=None):
    now = now or datetime.now()
    result = dict(item)
    result["price"] = item["close"]
    result["quote_updated_at"] = item["bar_date"] + " 收盘"
    result["actionable"] = False
    result["action_note"] = "等待盘中触发"
    if item["close"] <= item["stop"]:
        result["stage"] = "收盘失效"
    elif item["close"] > item["entry_max"]:
        result["stage"] = "已远离买区"
    if item["bar_date"] != expected_bar_date(now):
        result["stage"] = "日线待更新"
    if quote and quote.get("price", 0) > 0:
        result.update(price=quote["price"], quote_updated_at=quote.get("updated_at", ""))
        if not quote_fresh(quote.get("updated_at"), now):
            result["stage"] = "报价待更新"
            result["action_note"] = "报价超过有效时间，暂不判断今日买点"
        elif item["bar_date"] == expected_bar_date(now):
            price = quote["price"]
            if price <= item["stop"]:
                result["stage"] = "盘中失效"
                result["action_note"] = "跌破预设失效位，取消本次计划"
            elif price > item["entry_max"]:
                result["stage"] = "已远离买区"
                result["action_note"] = "价格已高于计划买入上限，不追价"
            elif price >= item["trigger"]:
                result["stage"] = "价格触发·待量能"
                result["action_note"] = "已越过触发位，等待收盘与量能确认"
            elif price >= item["trigger"] * 0.98:
                result["stage"] = "接近触发"
                result["action_note"] = "接近触发不等于买点，等待已完成分钟周期确认"
            else:
                result["stage"] = "蓄势观察"
                result["action_note"] = "尚未进入计划买区，等待价格接近触发位"
    return result
