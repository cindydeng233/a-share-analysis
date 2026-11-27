"""基于腾讯公开 5 分钟 K 线的持仓日内价位参考。

只输出条件触发价，不执行任何交易。接口不可用时返回 available=False，
页面继续展示其他分析结果。
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from urllib.parse import quote
from urllib.request import Request, urlopen


_CACHE: dict[str, tuple[float, dict]] = {}
_CACHE_SECONDS = 30


def _market(code: str) -> str:
    code = str(code).strip().zfill(6)
    return "sh" if code.startswith("6") else "sz"


def _round_tick(value: float) -> float:
    return round(max(0.01, value) + 1e-9, 2)


def _ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    alpha = 2 / (period + 1)
    out = [values[0]]
    for value in values[1:]:
        out.append(alpha * value + (1 - alpha) * out[-1])
    return out


def _fetch_bars(code: str, interval: str = "m5") -> list[list]:
    symbol = f"{_market(code)}{str(code).zfill(6)}"
    interval = interval if interval in {"m5", "m15", "m60"} else "m5"
    url = f"https://ifzq.gtimg.cn/appstock/app/kline/mkline?param={quote(symbol)},{interval},,320"
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
    with urlopen(request, timeout=8) as response:
        payload = json.loads(response.read().decode("utf-8", errors="ignore"))
    return ((payload.get("data") or {}).get(symbol) or {}).get(interval) or []


def _parse_bars(raw: list[list]) -> list[tuple[str, float, float, float, float, float]]:
    bars = []
    for row in raw:
        if len(row) < 6:
            continue
        stamp = str(row[0])
        if len(stamp) < 12:
            continue
        try:
            bars.append((stamp, float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])))
        except (TypeError, ValueError):
            continue
    return bars


def _local_extrema_divergence(prices: list[float], oscillator: list[float], window: int = 2) -> tuple[bool, bool]:
    """识别最近一组确认的局部高低点背离，并限制在近期窗口内。"""
    if len(prices) != len(oscillator) or len(prices) < window * 2 + 8:
        return False, False
    lows, highs = [], []
    for index in range(window, len(prices) - window):
        p = prices[index]
        if p <= min(prices[index - window:index]) and p <= min(prices[index + 1:index + window + 1]):
            lows.append(index)
        if p >= max(prices[index - window:index]) and p >= max(prices[index + 1:index + window + 1]):
            highs.append(index)
    bullish = bearish = False
    if len(lows) >= 2:
        first, second = lows[-2], lows[-1]
        bullish = second >= len(prices) - 24 and prices[second] < prices[first] * 0.995 and oscillator[second] > oscillator[first]
    if len(highs) >= 2:
        first, second = highs[-2], highs[-1]
        bearish = second >= len(prices) - 24 and prices[second] > prices[first] * 1.005 and oscillator[second] < oscillator[first]
    return bullish, bearish


def _macd_frame(bars: list[tuple[str, float, float, float, float, float]]) -> dict:
    closes = [item[2] for item in bars]
    if len(closes) < 35:
        return {"available": False, "reason": "分钟K线不足以计算MACD"}
    ema12, ema26 = _ema(closes, 12), _ema(closes, 26)
    dif = [a - b for a, b in zip(ema12, ema26)]
    dea = _ema(dif, 9)
    hist = [a - b for a, b in zip(dif, dea)]
    bullish_div, bearish_div = _local_extrema_divergence(closes, dif)
    golden = dif[-2] <= dea[-2] and dif[-1] > dea[-1]
    death = dif[-2] >= dea[-2] and dif[-1] < dea[-1]
    rising = dif[-1] > dif[-3] and hist[-1] >= hist[-2]
    falling = dif[-1] < dif[-3] and hist[-1] <= hist[-2]
    return {"available": True, "latest": closes[-1], "dif": dif[-1], "dea": dea[-1], "hist": hist[-1], "golden_cross": golden, "death_cross": death, "rising": rising, "falling": falling, "bullish_divergence": bullish_div, "bearish_divergence": bearish_div, "bars": len(bars), "session": bars[-1][0][:8], "last_stamp": bars[-1][0]}


def _calculate_minute_resonance(code: str) -> dict:
    try:
        def completed(interval):
            raw = _fetch_bars(code, interval)
            bars = _parse_bars(raw)
            if interval in ('m60', 'm15', 'm5'):
                from trial_signals import minute_evidence
                evidence = minute_evidence(raw, datetime.now(), int(interval[1:]))
            # Use only bars whose end time is at least one minute ago.
            from datetime import timedelta
            cutoff = (datetime.now()-timedelta(minutes=1)).strftime('%Y%m%d%H%M')
            bars = [b for b in bars if b[0][:12] <= cutoff]
            frame = _macd_frame(bars)
            if interval == 'm5':
                from intraday_trading import context_from_bars
                frame['trade_context'] = context_from_bars(bars, datetime.now())
            if interval in ('m60', 'm15', 'm5'):
                frame['entry_evidence'] = evidence
            if interval in ('m15', 'm5'):
                from swing_entry import valid_bars
                frame['swing_bars'] = valid_bars(raw, datetime.now(), int(interval[1:]))[-320:]
            return frame
        m60 = completed("m60")
        m15 = completed("m15")
        m5 = completed("m5")
        if not m15.get("available") or not m5.get("available"):
            return {"available": False, "reason": "15分钟或5分钟K线不足", "m60": m60, "m15": m15, "m5": m5}
        buy = bool(m15.get("rising") and m15.get("bullish_divergence") and m5.get("golden_cross"))
        sell = bool(m15.get("falling") and m15.get("bearish_divergence") and m5.get("death_cross"))
        if buy and not sell:
            label, tone = "日内买入共振", "buy"
        elif sell and not buy:
            label, tone = "日内卖出共振", "sell"
        elif m15.get("bullish_divergence"):
            label, tone = "15分钟底背离，等待5分钟金叉", "watch"
        elif m15.get("bearish_divergence"):
            label, tone = "15分钟顶背离，等待5分钟死叉", "watch"
        elif m5.get("golden_cross"):
            label, tone = "5分钟金叉，等待15分钟确认", "watch"
        elif m5.get("death_cross"):
            label, tone = "5分钟死叉，等待15分钟确认", "watch"
        else:
            label, tone = "日内信号未共振", "watch"
        return {"available": True, "label": label, "tone": tone, "m60": m60, "m15": m15, "m5": m5, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    except Exception:
        return {"available": False, "reason": "分钟数据源暂不可用"}


def _calculate(code: str, current_price: float = 0.0, daily_ma20: float = 0.0, daily_ma60: float = 0.0, main_net_ratio: float = 0.0) -> dict:
    cached = _CACHE.get(code)
    if cached and time.time() - cached[0] < _CACHE_SECONDS:
        result = dict(cached[1])
        if current_price > 0:
            result["latest"] = current_price
        if "minute_resonance" not in result:
            result["minute_resonance"] = _calculate_minute_resonance(code)
        return result
    try:
        raw = _fetch_bars(code)
        bars = []
        for row in raw:
            if len(row) < 6:
                continue
            stamp = str(row[0])
            if len(stamp) < 12:
                continue
            bars.append((stamp, float(row[1]), float(row[2]), float(row[3]), float(row[4]), float(row[5])))
        if not bars:
            return {"code": code, "available": False, "reason": "暂无分钟数据"}
        session = max(item[0][:8] for item in bars)
        today = [item for item in bars if item[0][:8] == session]
        if not today:
            return {"code": code, "available": False, "reason": "暂无当日分钟数据"}
        high = max(item[3] for item in today)
        low = min(item[4] for item in today)
        volume = sum(max(0.0, item[5]) for item in today)
        vwap = sum(item[2] * max(0.0, item[5]) for item in today) / volume if volume else sum(item[2] for item in today) / len(today)
        latest = current_price if current_price > 0 else today[-1][2]
        # 使用最近 20 根 5 分钟收盘计算布林带，不把当日最高价直接当成压力位。
        closes = [item[2] for item in today]
        window = closes[-20:] if len(closes) >= 20 else closes
        middle = sum(window) / len(window)
        variance = sum((value - middle) ** 2 for value in window) / len(window)
        deviation = max(variance ** 0.5, latest * 0.002, 0.01)
        boll_lower = middle - 2 * deviation
        boll_upper = middle + 2 * deviation
        ma5_intraday = sum(closes[-5:]) / min(5, len(closes))
        ema12 = _ema(closes, 12)
        ema26 = _ema(closes, 26)
        macd_series = [a - b for a, b in zip(ema12, ema26)]
        macd_value = macd_series[-1]
        macd_signal = _ema(macd_series, 9)[-1]
        gains, losses = [], []
        for before, after in zip(closes[-15:-1], closes[-14:]):
            delta = after - before
            gains.append(max(delta, 0))
            losses.append(max(-delta, 0))
        avg_gain = sum(gains) / max(1, len(gains))
        avg_loss = sum(losses) / max(1, len(losses))
        rsi_intraday = 100.0 if avg_loss == 0 and avg_gain > 0 else (50.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss))
        recent_volumes = [item[5] for item in today]
        avg_volume = sum(recent_volumes[-21:-1]) / max(1, len(recent_volumes[-21:-1]))
        volume_ratio_intraday = recent_volumes[-1] / avg_volume if avg_volume else 1.0
        # 支撑优先参考布林下轨；若日线 MA20 位于中轨下方，则将其作为更稳健的均线锚点。
        if daily_ma20 > 0:
            support = max(boll_lower, min(middle, daily_ma20))
        else:
            support = boll_lower
        support = max(0.01, support)
        # 若日线 MA20 位于盘中布林中轨上方，也视为上方均线压力，取两者更高者，
        # 防止把尚未突破的均线压制漏掉；均线在中轨下方时则由布林上轨主导。
        ma_resistance = daily_ma20 if daily_ma20 > middle else boll_upper
        resistance = max(support + 0.01, boll_upper, ma_resistance)
        pivot = middle
        buy_point = _round_tick(support)
        sell_point = _round_tick(resistance)
        # 多指标共振：技术面至少满足 3 项，量能/资金作为确认项；缺少资金字段时不补猜。
        buy_reasons = []
        sell_reasons = []
        if latest <= boll_lower * 1.01:
            buy_reasons.append("接近布林下轨")
        if rsi_intraday < 35:
            buy_reasons.append("RSI 超卖")
        if macd_value > macd_signal and macd_value >= 0:
            buy_reasons.append("MACD 金叉/零轴上方")
        if ma5_intraday > middle and (daily_ma20 <= 0 or daily_ma20 >= daily_ma60):
            buy_reasons.append("短均线上穿中轨")
        if volume_ratio_intraday >= 1.2:
            buy_reasons.append("放量确认")
        if main_net_ratio > 0:
            buy_reasons.append("主力资金流入")
        else:
            buy_reasons.append("主力资金未确认")
        if latest >= boll_upper * 0.99:
            sell_reasons.append("接近布林上轨")
        if rsi_intraday > 70:
            sell_reasons.append("RSI 超买")
        if macd_value < macd_signal or macd_value < 0:
            sell_reasons.append("MACD 死叉/弱于零轴")
        if ma5_intraday < middle and daily_ma20 > 0 and daily_ma20 < daily_ma60:
            sell_reasons.append("均线走弱")
        if volume_ratio_intraday >= 1.5 and latest < today[-1][1]:
            sell_reasons.append("放量下跌")
        if main_net_ratio < 0:
            sell_reasons.append("主力资金流出")
        buy_signal = len([x for x in buy_reasons if x not in {"主力资金未确认"}]) >= 4 and "放量确认" in buy_reasons and main_net_ratio > 0
        sell_signal = len(sell_reasons) >= 3
        signal = "buy" if buy_signal and not sell_signal else ("sell" if sell_signal else "")
        signal_reasons = buy_reasons if signal == "buy" else sell_reasons if signal == "sell" else []
        # 若行情仍在区间中部，给出等待提示；触及布林上下轨才提示观察动作。
        if signal == "buy":
            action = "买入"
            reason = "；".join(signal_reasons)
        elif signal == "sell":
            action = "卖出"
            reason = "；".join(signal_reasons)
        elif latest <= buy_point * 1.002:
            action = "低吸观察"
            reason = "现价接近布林下轨/均线支撑，等待止跌确认"
        elif latest >= sell_point * 0.998:
            action = "分批卖出观察"
            reason = "现价接近布林上轨压力，考虑分批止盈但避免过早卖出"
        elif latest < vwap:
            action = "持有等待"
            reason = "现价低于 VWAP，尚未到布林下轨支撑触发区"
        else:
            action = "持有等待"
            reason = "现价高于 VWAP，尚未到布林上轨压力触发区"
        minute_resonance = _calculate_minute_resonance(code)
        result = {
            "code": code,
            "available": True,
            "session": f"{session[:4]}-{session[4:6]}-{session[6:8]}",
            "latest": round(latest, 2),
            "high": round(high, 2),
            "low": round(low, 2),
            "vwap": round(vwap, 2),
            "pivot": round(pivot, 2),
            "support": round(support, 2),
            "resistance": round(resistance, 2),
            "ma20": round(daily_ma20, 2),
            "ma60": round(daily_ma60, 2),
            "boll_middle": round(middle, 2),
            "boll_upper": round(boll_upper, 2),
            "boll_lower": round(boll_lower, 2),
            "ma5_intraday": round(ma5_intraday, 2),
            "macd_intraday": round(macd_value, 4),
            "macd_signal": round(macd_signal, 4),
            "rsi_intraday": round(rsi_intraday, 2),
            "volume_ratio_intraday": round(volume_ratio_intraday, 2),
            "signal": signal,
            "signal_reasons": signal_reasons,
            "buy_point": buy_point,
            "sell_point": sell_point,
            "action": action,
            "reason": reason,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "minute_resonance": minute_resonance,
        }
        _CACHE[code] = (time.time(), result)
        return result
    except Exception:
        return {"code": code, "available": False, "reason": "分钟数据源暂不可用"}


def fetch_intraday_signals(stocks: list, max_workers: int = 8) -> dict[str, dict]:
    """批量获取股票日内价位，单次调用最多等待 25 秒。"""
    if not stocks:
        return {}
    results: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=min(max_workers, len(stocks))) as pool:
        futures = {pool.submit(_calculate, stock.code, stock.price, getattr(stock, "ma20", 0.0), getattr(stock, "ma60", 0.0), getattr(stock, "main_net_ratio", 0.0)): stock.code for stock in stocks}
        try:
            for future in as_completed(futures, timeout=25):
                code = futures[future]
                try:
                    results[code] = future.result()
                except Exception:
                    results[code] = {"code": code, "available": False, "reason": "分钟数据源暂不可用"}
        except TimeoutError:
            for future in futures:
                future.cancel()
    for stock in stocks:
        results.setdefault(stock.code, {"code": stock.code, "available": False, "reason": "分钟数据请求超时"})
    return results
