"""腾讯财经公开行情适配器。

只读取公开报价字段（现价、昨收、更新时间），失败时保留 CSV 数据。
它不是主力资金接口；资金字段仍由 CSV 或其他授权数据源提供。
"""

from __future__ import annotations

import re
import json
import time
import threading
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime
from urllib.request import Request, urlopen

from quant_core import Stock


def _market(code: str) -> str:
    code = code.strip().zfill(6)
    if code.startswith("6"):
        return "sh"
    if code.startswith(("4", "8", "9")):
        return "bj"
    return "sz"


def _quote(code: str) -> dict | None:
    symbol = f"{_market(code)}{code}"
    request = Request(
        f"https://qt.gtimg.cn/q={symbol}",
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"},
    )
    try:
        with urlopen(request, timeout=8) as response:
            text = response.read().decode("gbk", errors="ignore")
    except Exception:
        return None
    match = re.search(r'="(.*?)"', text)
    if not match:
        return None
    fields = match.group(1).split("~")
    if len(fields) < 35 or not fields[3]:
        return None
    try:
        return {
            "name": fields[1] or code,
            "price": float(fields[3]),
            "prev_close": float(fields[4]),
            "updated_at": fields[30] if len(fields) > 30 else datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
    except (TypeError, ValueError, IndexError):
        return None


def lookup_stock_name(code: str) -> str | None:
    quote = _quote(code)
    return quote.get("name") if quote else None


def fetch_realtime_quotes(codes: list[str]) -> dict[str, dict]:
    """批量读取腾讯实时行情，供扫描结果刷新现价使用。"""
    normalized = [str(code).strip().zfill(6) for code in codes if str(code).strip()]
    symbols = [f"{_market(code)}{code}" for code in normalized]
    if not symbols:
        return {}
    request = Request(
        "https://qt.gtimg.cn/q=" + ",".join(symbols),
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"},
    )
    try:
        with urlopen(request, timeout=8) as response:
            text = response.read().decode("gbk", errors="ignore")
    except Exception:
        return {}
    result = {}
    for line in text.splitlines():
        match = re.search(r'v_(?:sh|sz|bj)(\d{6})="(.*?)"', line)
        if not match:
            continue
        code, raw = match.groups()
        fields = raw.split("~")
        if len(fields) < 31 or not fields[3]:
            continue
        try:
            price = float(fields[3])
            prev_close = float(fields[4])
            if price <= 0:
                continue
            result[code] = {
                "name": fields[1] or code,
                "price": price,
                "prev_close": prev_close,
                "change_pct": (price / prev_close - 1) * 100 if prev_close > 0 else 0.0,
                "updated_at": fields[30],
                "low": float(fields[34]) if len(fields) > 34 and fields[34] else 0.0,
            }
        except (TypeError, ValueError, IndexError):
            continue
    return result


def _history(code: str) -> list[list[str]]:
    """读取腾讯公开前复权日线，返回日期、开高低收、成交量。"""
    symbol = f"{_market(code)}{code}"
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={symbol},day,,,320,qfq"
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8", errors="ignore"))
        node = payload.get("data", {}).get(symbol, {})
        return node.get("qfqday", []) or node.get("day", []) or []
    except Exception:
        return []


def _ema(values: list[float], period: int) -> float:
    if not values:
        return 0.0
    alpha = 2 / (period + 1)
    value = values[0]
    for item in values[1:]:
        value = alpha * item + (1 - alpha) * value
    return value


def _apply_indicators(stock: Stock, rows: list[list[str]]) -> None:
    if len(rows) < 2:
        return
    try:
        parsed = [(float(r[2]), float(r[3]), float(r[4]), float(r[5])) for r in rows if len(r) >= 6]
    except (TypeError, ValueError):
        return
    if len(parsed) < 2:
        return
    closes = [x[0] for x in parsed]
    highs = [x[1] for x in parsed]
    lows = [x[2] for x in parsed]
    volumes = [x[3] for x in parsed]
    stock.ma5 = sum(closes[-5:]) / min(5, len(closes))
    stock.ma20 = sum(closes[-20:]) / min(20, len(closes))
    stock.ma60 = sum(closes[-60:]) / min(60, len(closes))
    stock.macd = _ema(closes[-60:], 12) - _ema(closes[-60:], 26)
    gains, losses = [], []
    for before, after in zip(closes[-15:-1], closes[-14:]):
        delta = after - before
        gains.append(max(delta, 0))
        losses.append(max(-delta, 0))
    avg_gain, avg_loss = sum(gains) / max(1, len(gains)), sum(losses) / max(1, len(losses))
    stock.rsi = 100.0 if avg_loss == 0 and avg_gain > 0 else (50.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss))
    true_ranges = []
    for i in range(1, len(parsed)):
        prev_close = closes[i - 1]
        true_ranges.append(max(highs[i] - lows[i], abs(highs[i] - prev_close), abs(lows[i] - prev_close)))
    stock.atr20 = sum(true_ranges[-20:]) / min(20, len(true_ranges)) if true_ranges else stock.atr20
    stock.high20 = max(highs[-20:])
    stock.low20 = min(lows[-20:])
    if len(volumes) >= 21:
        average_volume = sum(volumes[-21:-1]) / 20
        stock.volume_ratio = volumes[-1] / average_volume if average_volume else 1.0
_indicator_cache = {}
_indicator_lock = threading.Lock()
_indicator_pool = ThreadPoolExecutor(max_workers=6)
_indicator_pending = {}

def _cached_history(code):
    rows = _history(code)
    if rows:
        with _indicator_lock:
            _indicator_cache[code] = (time.monotonic(), rows)
    return rows

def apply_live_quotes(stocks: list[Stock]) -> tuple[list[Stock], int]:
    # Bound page waiting. Pending histories continue in one shared pool; repeated
    # requests reuse them rather than creating more downloads for the same stock.
    with _indicator_lock:
        for stock in stocks:
            cached = _indicator_cache.get(stock.code)
            pending = _indicator_pending.get(stock.code)
            if (not cached or time.monotonic()-cached[0]>300) and (not pending or pending.done()):
                _indicator_pending[stock.code] = _indicator_pool.submit(_cached_history, stock.code)
        jobs = [_indicator_pending[s.code] for s in stocks if s.code in _indicator_pending]
    quotes = fetch_realtime_quotes([s.code for s in stocks])
    if jobs:
        wait(jobs, timeout=2)
    count = 0
    for stock in stocks:
        with _indicator_lock:
            cached = _indicator_cache.get(stock.code)
        if cached:
            _apply_indicators(stock, cached[1])
        quote = quotes.get(stock.code)
        if not quote:
            continue
        stock.price = quote["price"]
        stock.prev_close = quote["prev_close"]
        stock.updated_at = quote["updated_at"]
        count += 1
    return stocks, count
