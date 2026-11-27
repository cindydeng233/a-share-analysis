"""东方财富公开资金流向排行榜适配器。

该接口只用于低频、只读的个人研究展示；失败时返回空列表，页面继续显示其他报告。
金额统一转换为亿元，原始主力净流入字段为元。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen


@dataclass
class CapitalFlow:
    rank: int
    code: str
    name: str
    price: float
    change_pct: float
    main_net_inflow: float
    main_net_ratio: float
    super_large_net: float
    updated_at: str
    sustained_days: int = 0
    history_dates: str = ''
    history_source: str = ''
    flow_version: int = 0
    current_net: float | None = None
    current_ratio: float | None = None
    current_at: str = ''
    history_note: str = '' 


_cache: dict[str, tuple[float, list[CapitalFlow]]] = {}
_CACHE_SECONDS = 45
_CACHE_FILE = Path(__file__).resolve().parent / "data" / "capital_rank_cache.json"
_FLOW_CACHE: dict[str, tuple[float, dict]] = {}
_FLOW_CACHE_SECONDS = 900
_SUSTAINED_CACHE: dict[str, tuple[float, list[CapitalFlow]]] = {}
_SUSTAINED_CACHE_SECONDS = 900


def read_sustained_capital_cache(flow: str) -> list[CapitalFlow]:
    try:
        signed = _CACHE_FILE.with_name(f"capital_signed_{flow}.json")
        if signed.exists():
            return [CapitalFlow(**item) for item in json.loads(signed.read_text(encoding='utf8')).get('items',[])]
        path = _CACHE_FILE.with_name(f"capital_sustained_{flow}_cache.json")
        return [CapitalFlow(**item) for item in json.loads(path.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        return []


def fetch_stock_fund_flow(code: str, force: bool = False) -> dict:
    """读取单只股票近期主力/超大单日级资金流，返回可供长线确认的汇总。"""
    cached = _FLOW_CACHE.get(code)
    if cached and not force and time.time() - cached[0] < _FLOW_CACHE_SECONDS:
        return dict(cached[1])
    secid = f"1.{code}" if str(code).zfill(6).startswith("6") else f"0.{str(code).zfill(6)}"
    params = {"secid": secid, "fields1": "f1,f2,f3,f7", "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65", "lmt": "30"}
    url = "https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get?" + urlencode(params)
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/", "Origin": "https://quote.eastmoney.com"})
    result = {"main_net_inflow": 0.0, "main_net_ratio": 0.0, "super_large_net": 0.0, "five_day_main_net": 0.0, "flow_available": False}
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8", errors="ignore"))
        lines = ((payload.get("data") or {}).get("klines") or [])[-30:]
        parsed = []
        for line in lines:
            parts = str(line).split(",")
            if len(parts) >= 7:
                try:
                    parsed.append((float(parts[1]) if parts[1] != "-" else 0.0, float(parts[5]) if parts[5] != "-" else 0.0, float(parts[6]) if parts[6] != "-" else 0.0))
                except (TypeError, ValueError):
                    continue
        if parsed:
            result.update(main_net_inflow=parsed[-1][0], main_net_ratio=parsed[-1][2], super_large_net=parsed[-1][1], five_day_main_net=sum(x[0] for x in parsed[-5:]), flow_available=True)
        _FLOW_CACHE[code] = (time.time(), result)
    except Exception:
        # 东财 push2his 偶发连接级限流，降级到新浪公开日度资金流。
        try:
            prefix = "sh" if str(code).zfill(6).startswith("6") else "sz"
            fallback_url = f"https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/MoneyFlow.ssl_qsfx_zjlrqs?page=1&num=30&sort=opendate&asc=0&daima={prefix}{str(code).zfill(6)}"
            fallback_request = Request(fallback_url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"})
            with urlopen(fallback_request, timeout=10) as response:
                rows = json.loads(response.read().decode("utf-8", errors="ignore"))
            values = []
            latest_ratio = 0.0
            for row in rows or []:
                raw = row.get("netamount")
                if raw is None:
                    continue
                values.append(float(str(raw).replace(",", "")))
                if len(values) == 1:
                    try:
                        latest_ratio = float(row.get("ratioamount") or 0) * 100
                    except (TypeError, ValueError):
                        latest_ratio = 0.0
            if values:
                result.update(main_net_inflow=values[0], main_net_ratio=latest_ratio, five_day_main_net=sum(values[:5]), flow_available=True)
                _FLOW_CACHE[code] = (time.time(), result)
        except Exception:
            pass
    return dict(result)


def _read_disk_cache(flow: str) -> list[CapitalFlow]:
    try:
        path = _CACHE_FILE.with_name(f"capital_rank_{flow}_cache.json")
        if flow == "inflow" and not path.exists():
            path = _CACHE_FILE
        payload = json.loads(path.read_text(encoding="utf-8"))
        return [CapitalFlow(**item) for item in payload]
    except (OSError, ValueError, TypeError):
        return []


def fetch_capital_rank(limit: int = 20, force: bool = False, flow: str = "inflow") -> list[CapitalFlow]:
    """flow=inflow 返回净流入最多，flow=outflow 返回净流出最多。"""
    if flow not in {"inflow", "outflow"}:
        raise ValueError("flow 必须是 inflow 或 outflow")
    cached = _cache.get(flow)
    if not force and cached and time.time() - cached[0] < _CACHE_SECONDS:
        return cached[1][:limit]
    params = {
        "pn": 1, "pz": max(20, min(limit, 100)), "po": 1 if flow == "inflow" else 0, "np": 1,
        "ut": "bd1d9ddb04089700cf9c27f6f7426281", "fltt": 2, "invt": 2,
        "fid": "f62", "fs": "m:0+t:6,m:0+t:80",
        "fields": "f12,f14,f2,f3,f62,f184,f66",
    }
    url = "https://push2.eastmoney.com/api/qt/clist/get?" + urlencode(params)
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
    try:
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8", errors="ignore"))
        diff = (payload.get("data") or {}).get("diff") or []
        result = []
        for index, item in enumerate(diff[:limit], 1):
            net = item.get("f62")
            if net is None:
                continue
            result.append(CapitalFlow(
                rank=index,
                code=str(item.get("f12", "")).zfill(6),
                name=str(item.get("f14", "未知")),
                price=float(item.get("f2") or 0),
                change_pct=float(item.get("f3") or 0),
                main_net_inflow=float(net),
                main_net_ratio=float(item.get("f184") or 0),
                super_large_net=float(item.get("f66") or 0),
                updated_at=time.strftime("%Y-%m-%d %H:%M:%S"),
            ))
        _cache[flow] = (time.time(), result)
        try:
            _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            cache_path = _CACHE_FILE.with_name(f"capital_rank_{flow}_cache.json")
            cache_path.write_text(json.dumps([item.__dict__ for item in result], ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        return result
    except Exception:
        stale = _read_disk_cache(flow)
        return stale[:limit]


def fetch_sustained_capital_rank(limit: int = 10, force: bool = False,
                                 flow: str = "inflow") -> list[CapitalFlow]:
    from capital_flow_board import fetch
    return fetch(limit, force, flow)
