"""主要 A 股指数的公开行情读取。"""

from __future__ import annotations

import re
import json
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote
from urllib.request import Request, urlopen


@dataclass
class IndexQuote:
    code: str
    name: str
    price: float
    prev_close: float
    change_pct: float
    high: float
    low: float
    updated_at: str
    # 日线关键指标；默认值保证旧版缓存仍可读取。
    ma5: float = 0.0
    ma10: float = 0.0
    ma20: float = 0.0
    ma60: float = 0.0
    ma250: float = 0.0
    macd: float = 0.0
    macd_signal: float = 0.0
    rsi: float = 50.0
    boll_upper: float = 0.0
    boll_lower: float = 0.0
    alerts: tuple[str, ...] = ()


INDEXES = [
    ("sh000001", "上证指数", "000001.SH"),
    ("sz399001", "深证成指", "399001.SZ"),
    ("sz399006", "创业板指", "399006.SZ"),
    ("sh000688", "科创50", "000688.SH"),
]


def _ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    alpha = 2 / (period + 1)
    result = [values[0]]
    for value in values[1:]:
        result.append(alpha * value + (1 - alpha) * result[-1])
    return result


def _fetch_history(symbol: str) -> list[list]:
    """腾讯公开指数日线，约 320 个交易日，供均线和指标计算。"""
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={quote(symbol)},day,,,320,qfq"
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8", errors="ignore"))
        node = payload.get("data", {}).get(symbol, {})
        rows = node.get("qfqday", []) or node.get("day", []) or []
        if rows:
            return rows
    except Exception:
        pass

    # 腾讯指数历史接口偶发返回 501/空响应时，使用新浪公开指数日线备用源。
    # 新浪字段为 day/open/high/low/close/volume，转换为本模块统一的
    # 日期、开、收、高、低、量格式。
    sina_url = (
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        f"CN_MarketData.getKLineData?symbol={symbol}&scale=240&ma=no&datalen=320"
    )
    sina_request = Request(sina_url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"})
    try:
        with urlopen(sina_request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8", errors="ignore"))
    except Exception:
        return []
    converted = []
    for item in payload if isinstance(payload, list) else []:
        try:
            converted.append([
                str(item["day"]), float(item["open"]), float(item["close"]),
                float(item["high"]), float(item["low"]), float(item.get("volume", 0) or 0),
            ])
        except (KeyError, TypeError, ValueError):
            continue
    return converted


def _indicators(symbol: str, price: float) -> dict:
    rows = _fetch_history(symbol)
    closes: list[float] = []
    for row in rows:
        try:
            if len(row) >= 4:
                closes.append(float(row[2]))
        except (TypeError, ValueError):
            continue
    if len(closes) < 20:
        return {}
    def ma(period: int) -> float:
        window = closes[-period:]
        return sum(window) / len(window) if window else 0.0
    ma5, ma10, ma20, ma60, ma250 = (ma(p) for p in (5, 10, 20, 60, 250))
    ema12, ema26 = _ema(closes, 12), _ema(closes, 26)
    dif_series = [a - b for a, b in zip(ema12, ema26)]
    dea_series = _ema(dif_series, 9)
    macd, macd_signal = dif_series[-1], dea_series[-1]
    changes = [b - a for a, b in zip(closes[-15:-1], closes[-14:])]
    gains = [max(x, 0.0) for x in changes]
    losses = [max(-x, 0.0) for x in changes]
    avg_gain, avg_loss = sum(gains) / max(1, len(gains)), sum(losses) / max(1, len(losses))
    rsi = 100.0 if avg_loss == 0 and avg_gain > 0 else (50.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss))
    window = closes[-20:]
    middle = sum(window) / len(window)
    deviation = math.sqrt(sum((x - middle) ** 2 for x in window) / len(window))
    boll_upper, boll_lower = middle + 2 * deviation, middle - 2 * deviation
    alerts: list[str] = []
    def near(level: float, pct: float = 0.006) -> bool:
        return level > 0 and abs(price - level) / level <= pct
    if near(ma5): alerts.append(f"接近5日线 {ma5:.2f}")
    if near(ma10): alerts.append(f"接近10日线 {ma10:.2f}")
    if near(ma20): alerts.append(f"接近20日线 {ma20:.2f}")
    if near(ma60): alerts.append(f"接近60日线 {ma60:.2f}")
    if near(ma250): alerts.append(f"接近年线 {ma250:.2f}")
    if price < ma20 and price < ma60:
        alerts.append("跌破20日/60日线，趋势转弱")
    elif price > ma20 and price > ma60 and ma20 >= ma60:
        alerts.append("站上20日/60日线，多头结构")
    if len(dif_series) >= 2 and len(dea_series) >= 2:
        if dif_series[-2] <= dea_series[-2] and macd > macd_signal:
            alerts.append("MACD金叉")
        elif dif_series[-2] >= dea_series[-2] and macd < macd_signal:
            alerts.append("MACD死叉")
    if rsi >= 70: alerts.append(f"RSI超买 {rsi:.1f}")
    elif rsi <= 30: alerts.append(f"RSI超卖 {rsi:.1f}")
    if boll_upper > 0 and price >= boll_upper * 0.995: alerts.append("触及布林上轨")
    elif boll_lower > 0 and price <= boll_lower * 1.005: alerts.append("触及布林下轨")
    return {"ma5": round(ma5, 2), "ma10": round(ma10, 2), "ma20": round(ma20, 2), "ma60": round(ma60, 2), "ma250": round(ma250, 2), "macd": round(macd, 4), "macd_signal": round(macd_signal, 4), "rsi": round(rsi, 2), "boll_upper": round(boll_upper, 2), "boll_lower": round(boll_lower, 2), "alerts": tuple(alerts)}


def _fetch(symbol: str, name: str, code: str) -> IndexQuote | None:
    request = Request(
        f"https://qt.gtimg.cn/q={symbol}",
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"},
    )
    try:
        with urlopen(request, timeout=8) as response:
            text = response.read().decode("gbk", errors="ignore")
        match = re.search(r'="(.*?)"', text)
        if not match:
            return None
        fields = match.group(1).split("~")
        if len(fields) < 35:
            return None
        price, prev = float(fields[3]), float(fields[4])
        indicators = _indicators(symbol, price)
        # 指数报价的日内高低位于扩展字段（约 67/68）；部分响应版本仍使用 33/34。
        def _num_at(index: int, fallback: int) -> float:
            try:
                value = float(fields[index])
                return value if value > 0 else float(fields[fallback])
            except (ValueError, IndexError):
                return 0.0
        return IndexQuote(
            code=code,
            name=name,
            price=price,
            prev_close=prev,
            change_pct=(price / prev - 1) * 100 if prev else 0,
            high=_num_at(67, 33),
            low=_num_at(68, 34),
            updated_at=fields[30] if len(fields) > 30 else datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            **indicators,
        )
    except (OSError, ValueError, IndexError):
        return None


def fetch_indexes() -> list[IndexQuote]:
    # 指数报价和历史指标并行请求，避免单个上游超时拖慢整张大盘卡片。
    results: list[IndexQuote] = []
    with ThreadPoolExecutor(max_workers=len(INDEXES)) as pool:
        futures = [pool.submit(_fetch, symbol, name, code) for symbol, name, code in INDEXES]
        for future in as_completed(futures):
            try:
                quote = future.result()
            except Exception:
                quote = None
            if quote is not None:
                results.append(quote)
    order = {code: index for index, (_, _, code) in enumerate(INDEXES)}
    return sorted(results, key=lambda item: order.get(item.code, len(order)))
