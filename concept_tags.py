"""长线候选的行业/概念标签（东方财富公开 slist）。"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
CACHE_FILE = ROOT / "data" / "stock_concept_tags_cache.json"
CACHE_SECONDS = 24 * 60 * 60

GENERIC_PARTS = (
    "板块", "沪股通", "深股通", "融资融券", "转债标的", "机构重仓",
    "基金重仓", "社保重仓", "养老金", "QFII", "MSCI", "标准普尔",
    "富时罗素", "HS300", "深成500", "深证100", "上证180", "中证100", "AH股",
    "昨日涨停", "昨日连板", "预盈预增", "预亏预减", "扭亏为盈",
    "股权转让", "送转预期", "高送转", "破净股", "低价股", "近期摘帽",
    "中报", "年报", "昨日高", "趋势股", "风格", "小盘股",
)


def _read_cache() -> dict:
    try:
        value = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _save_cache(cache: dict) -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _fetch_one(code: str) -> dict:
    market = "1" if code.startswith("6") else "0"
    params = {
        "fltt": 2, "invt": 2, "secid": f"{market}.{code}",
        "spt": 3, "pi": 0, "pz": 200, "po": 1,
        "fields": "f12,f14,f3,f128",
    }
    url = "https://push2delay.eastmoney.com/api/qt/slist/get?" + urlencode(params)
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
    with urlopen(request, timeout=10) as response:
        payload = json.loads(response.read().decode("utf-8", errors="ignore"))
    diff = ((payload.get("data") or {}).get("diff") or {})
    rows = list(diff.values()) if isinstance(diff, dict) else list(diff)
    names = []
    for row in rows:
        name = str(row.get("f14", "")).strip()
        if name and name not in names:
            names.append(name)

    # 接口通常把行业层级放在最前，取首个作为行业；其余过滤泛化标签后
    # 按接口相关性顺序取两个题材，最终保持表格紧凑。
    industry = re.sub(r"[ⅠⅡⅢ_]+$", "", names[0]) if names else ""
    concepts = []
    # 前三项通常是申万行业的三级/二级/一级层级，从第四项起再选题材，
    # 避免出现“石油石化+炼油化工+炼化及贸易”这类同义堆叠。
    for name in names[3:]:
        if name == industry or any(part in name for part in GENERIC_PARTS):
            continue
        concepts.append(name)
        if len(concepts) >= 2:
            break
    selected = [name for name in [industry, *concepts] if name]
    return {
        "tags": selected,
        "all_tags": names,
        "text": "+".join(selected) if selected else "概念待同步",
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "fetched_ts": time.time(),
        "version": 3,
    }


def fetch_concept_tags(codes: list[str], active: bool = True) -> dict[str, dict]:
    """批量返回概念标签；日内缺失项并行补齐，盘后只读缓存。"""
    normalized = list(dict.fromkeys(str(code).zfill(6) for code in codes if code))
    cache = _read_cache()
    now = time.time()
    missing = [code for code in normalized if not isinstance(cache.get(code), dict)
               or cache[code].get("version") != 3
               or now - float(cache[code].get("fetched_ts", 0) or 0) >= CACHE_SECONDS]
    if active and missing:
        with ThreadPoolExecutor(max_workers=min(8, len(missing))) as pool:
            futures = {pool.submit(_fetch_one, code): code for code in missing}
            try:
                for future in as_completed(futures, timeout=25):
                    code = futures[future]
                    try:
                        item = future.result()
                        if item.get("tags"):
                            cache[code] = item
                    except Exception:
                        continue
            except TimeoutError:
                pass
        _save_cache(cache)
    return {code: cache.get(code, {"tags": [], "all_tags": [], "text": "概念待同步"}) for code in normalized}
