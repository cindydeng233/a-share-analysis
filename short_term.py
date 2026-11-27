"""集合竞价短线候选扫描（只读公开行情）。"""
from __future__ import annotations
import json, time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PREFIXES = ("000", "001", "002", "003", "600", "601", "603", "605")
_CACHE: tuple[float, list[dict]] | None = None
_CACHE_SECONDS = 86400  # 集合竞价候选每天扫描一次，避免盘中反复变化
_FILE = Path(__file__).resolve().parent / "data" / "short_term_candidates_cache.json"

def _page(page: int) -> list[dict]:
    params = {"pn": page, "pz": 100, "po": 1, "np": 1, "ut": "bd1d9ddb04089700cf9c27f6f7426281", "fltt": 2, "invt": 2, "fid": "f10", "fs": "m:0+t:6,m:0+t:80", "fields": "f2,f3,f10,f12,f14,f62,f184"}
    url = "https://push2.eastmoney.com/api/qt/clist/get?" + urlencode(params)
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
    try:
        with urlopen(request, timeout=8) as response:
            data = (json.loads(response.read().decode("utf-8", errors="ignore")).get("data") or {})
        return data.get("diff") or []
    except Exception:
        return []

def fetch_short_term_candidates(limit: int = 20) -> list[dict]:
    global _CACHE
    if _CACHE and time.time() - _CACHE[0] < _CACHE_SECONDS:
        return _CACHE[1][:limit]
    try:
        first = _page(1)
        total = 0
        # total is returned only by a successful page; cap at 31 pages (~3100 A股).
        if first:
            params_total = first
        pages = [first] + [[] for _ in range(30)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(_page, n): n for n in range(2, 32)}
            for future in as_completed(futures, timeout=25):
                try: pages[futures[future] - 1] = future.result()
                except Exception: pass
        rows = [item for page in pages for item in page]
        out = []
        for item in rows:
            code = str(item.get("f12", "")).zfill(6)
            try: volume_ratio, main_ratio, price = float(item.get("f10") or 0), float(item.get("f184") or 0), float(item.get("f2") or 0)
            except (TypeError, ValueError): continue
            # 零轴附近：MACD 未随接口公开，使用主力净额占比方向和涨跌幅接近 0 的集合竞价代理，报告中明确标注。
            change = float(item.get("f3") or 0)
            if code.startswith(PREFIXES) and volume_ratio >= 20 and main_ratio >= 20 and abs(change) <= 3 and price > 0:
                out.append({"code": code, "name": str(item.get("f14", "未知")), "price": price, "change_pct": change, "volume_ratio": volume_ratio, "main_net_ratio": main_ratio, "reason": "集合竞价量比≥20、主力净额占比≥20%，涨跌幅接近零轴；待开盘确认"})
        out.sort(key=lambda x: (x["main_net_ratio"], x["volume_ratio"]), reverse=True)
        _CACHE = (time.time(), out)
        try: _FILE.parent.mkdir(parents=True, exist_ok=True); _FILE.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        except OSError: pass
        return out[:limit]
    except Exception:
        try: return json.loads(_FILE.read_text(encoding="utf-8"))[:limit]
        except Exception: return []
