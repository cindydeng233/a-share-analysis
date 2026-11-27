"""市场情绪指标：以主要指数为主，叠加全市场涨跌广度。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from statistics import mean
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def _clip(value: float, low: float = 0, high: float = 100) -> float:
    return max(low, min(high, value))


_BREADTH_CACHE: tuple[float, dict] | None = None
_BREADTH_SECONDS = 45
_BREADTH_FILE = Path(__file__).resolve().parent / "data" / "market_breadth_cache.json"


def _load_breadth_cache() -> dict | None:
    try:
        payload = json.loads(_BREADTH_FILE.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) and payload.get("total", 0) > 0 else None
    except (OSError, ValueError, TypeError):
        return None


def fetch_market_breadth() -> dict | None:
    """读取东方财富公开全市场涨跌家数，失败时返回 None。"""
    global _BREADTH_CACHE
    if _BREADTH_CACHE and time.time() - _BREADTH_CACHE[0] < _BREADTH_SECONDS:
        return dict(_BREADTH_CACHE[1])
    # 指数行情接口直接提供沪深市场上涨/下跌/平盘家数（f104/f105/f106），
    # 比逐只下载三千余只股票更稳定，也不会给交易时段增加大量请求。
    params = {"fltt": 2, "secids": "1.000001,0.399001", "fields": "f2,f3,f104,f105,f106"}
    url = "https://push2.eastmoney.com/api/qt/ulist.np/get?" + urlencode(params)
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
    try:
        payload = None
        for _ in range(2):
            try:
                with urlopen(request, timeout=8) as response:
                    payload = json.loads(response.read().decode("utf-8", errors="ignore"))
                break
            except Exception:
                continue
        if payload is None:
            return _load_breadth_cache()
        rows = (payload.get("data") or {}).get("diff") or []
        if not rows:
            return None
        up = down = flat = total = 0
        index_changes = []
        for item in rows:
            try:
                price, change = float(item.get("f2") or 0), float(item.get("f3") or 0)
                row_up = int(item.get("f104") or 0)
                row_down = int(item.get("f105") or 0)
                row_flat = int(item.get("f106") or 0)
            except (TypeError, ValueError):
                continue
            if price > 0:
                up += row_up
                down += row_down
                flat += row_flat
                total += row_up + row_down + row_flat
                index_changes.append(change)
        if not total:
            return None
        result = {
            "up": up, "down": down, "flat": flat, "total": total,
            "limit_up": None, "limit_down": None,
            "avg_change": round(mean(index_changes), 2) if index_changes else 0,
            "source": "东方财富沪深市场涨跌家数",
        }
        _BREADTH_CACHE = (time.time(), result)
        try:
            _BREADTH_FILE.parent.mkdir(parents=True, exist_ok=True)
            _BREADTH_FILE.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return dict(result)
    except Exception:
        return _load_breadth_cache()


def calculate_sentiment(results: list[dict], indexes: list) -> dict:
    pool_changes = [r["stock"].change_pct for r in results if r["stock"].price > 0]
    pool_up = sum(1 for value in pool_changes if value > 0.15)
    pool_down = sum(1 for value in pool_changes if value < -0.15)
    pool_flat = max(0, len(pool_changes) - pool_up - pool_down)
    breadth = fetch_market_breadth()
    if breadth:
        up, down, flat = breadth["up"], breadth["down"], breadth["flat"]
        breadth_total, avg_change = breadth["total"], breadth["avg_change"]
        breadth_score = _clip(50 + (up - down) / max(1, breadth_total) * 50)
        limit_up, limit_down = breadth["limit_up"], breadth["limit_down"]
        scope = "全市场 A 股涨跌家数（东方财富公开行情）"
    else:
        up, down, flat = pool_up, pool_down, pool_flat
        breadth_total, avg_change = len(pool_changes), mean(pool_changes) if pool_changes else 0
        breadth_score = 50 if not pool_changes else _clip(50 + (up - down) / len(pool_changes) * 50)
        limit_up = limit_down = None
        scope = "当前自选/分析池（全市场数据暂不可用）"
    index_changes = [item.change_pct for item in indexes]
    index_score = 50 if not index_changes else _clip(50 + mean(index_changes) * 10)
    trend_values = []
    for item in indexes:
        ma20, ma60 = getattr(item, "ma20", 0), getattr(item, "ma60", 0)
        if ma20 > 0 and ma60 > 0:
            trend_values.append(1 if item.price >= ma20 >= ma60 else (-1 if item.price < ma20 and ma20 < ma60 else 0))
    trend_score = _clip(50 + (mean(trend_values) * 50 if trend_values else 0))
    # 指数表现为主体，涨跌广度作确认，均线趋势作小幅修正。
    score = round(index_score * 0.55 + breadth_score * 0.35 + trend_score * 0.10, 1)
    if score >= 80:
        label = "火热"
    elif score >= 65:
        label = "偏强"
    elif score <= 25:
        label = "极弱"
    elif score <= 40:
        label = "偏弱"
    else:
        label = "中性"
    return {
        "score": score,
        "label": label,
        "up": up,
        "down": down,
        "flat": flat,
        "pool_size": breadth_total,
        "avg_change": round(avg_change, 2),
        "breadth_score": round(breadth_score, 1),
        "index_score": round(index_score, 1),
        "trend_score": round(trend_score, 1),
        "limit_up": limit_up,
        "limit_down": limit_down,
        "scope": scope,
    }
