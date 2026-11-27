"""龙虎榜游资席位追踪。

使用东方财富公开数据中心的全市场龙虎榜买入明细，聚合最近一个交易日
已知活跃游资席位的买入金额，并识别多席位共同买入（抱团/接力）。
龙虎榜通常在收盘后披露，因此盘中只展示最近一次成功抓取的缓存。
"""

from __future__ import annotations

import json
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
CACHE_FILE = ROOT / "data" / "youzi_tracker_cache.json"
CACHE_SECONDS = 300
DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"
_SESSION = requests.Session()
_SESSION.headers.update({"User-Agent": UA, "Referer": "https://data.eastmoney.com/"})
_LAST_CALL = 0.0
_MEM_CACHE = None
_MEM_CACHE_AT = 0.0

# 公开龙虎榜营业部名称中较稳定、且市场常用来指代活跃游资的地址关键词。
# 这是“活跃席位代理”而非官方游资身份认证，页面会明确提示这一点。
KNOWN_SEAT_KEYWORDS = (
    "宛平南路", "拉萨东环路", "拉萨团结路", "桑田路", "上塘路",
    "朱雀大街", "江苏路", "黄陂南路", "荣超商务中心", "佛山",
    "益田路", "解放南路", "金田路", "农业路", "湖里大道",
    "中关村大街", "庆春路", "新闸路", "人民中路", "劳动南路",
    "麓山路", "太平南路", "龙井路", "中山东路",
)


def _em_get(params: dict, timeout: int = 15):
    global _LAST_CALL
    wait = 0.8 - (time.time() - _LAST_CALL)
    if wait > 0:
        time.sleep(wait)
    try:
        return _SESSION.get(DATACENTER_URL, params=params, timeout=timeout)
    finally:
        _LAST_CALL = time.time()


def _query(report_name: str, filter_str: str = "", page_size: int = 500,
           sort_columns: str = "", sort_types: str = "-1") -> list[dict]:
    params = {
        "reportName": report_name, "columns": "ALL", "filter": filter_str,
        "pageNumber": "1", "pageSize": str(page_size),
        "sortColumns": sort_columns, "sortTypes": sort_types,
        "source": "WEB", "client": "WEB",
    }
    response = _em_get(params)
    response.raise_for_status()
    # 东财偶尔把 UTF-8 JSON 声明成 ISO-8859-1，requests.response.json()
    # 会据此产生中文乱码；直接从原始字节按 UTF-8 解码更稳定。
    payload = json.loads(response.content.decode("utf-8"))
    return ((payload.get("result") or {}).get("data") or [])


def _load_cache():
    try:
        payload = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _save_cache(payload: dict) -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _is_known_seat(name: str) -> bool:
    text = str(name or "")
    if not text or any(x in text for x in ("机构专用", "沪股通", "深股通", "专用")):
        return False
    return any(keyword in text for keyword in KNOWN_SEAT_KEYWORDS)


def fetch_youzi_tracker(force: bool = False, allow_network: bool = True) -> dict:
    """返回最近一个交易日游资席位及按股票汇总的进攻/撤退/分歧榜。"""
    global _MEM_CACHE, _MEM_CACHE_AT
    now = time.time()
    if not allow_network:
        if _MEM_CACHE is not None:
            return _MEM_CACHE
        cached = _load_cache()
        if cached:
            _MEM_CACHE, _MEM_CACHE_AT = cached, now
            return cached
        return {"fetched_at": "", "dates": [], "seats": [], "sell_seats": [],
                "attack_stocks": [], "retreat_stocks": [], "dispute_stocks": [],
                "alerts": [], "rows_used": 0, "available": False,
                "note": "盘后休息，尚未建立龙虎榜缓存。"}
    if not force and _MEM_CACHE is not None and now - _MEM_CACHE_AT < CACHE_SECONDS:
        return _MEM_CACHE
    if not force:
        cached = _load_cache()
        if cached and now - float(cached.get("fetched_ts", 0) or 0) < CACHE_SECONDS:
            _MEM_CACHE, _MEM_CACHE_AT = cached, now
            return cached

    try:
        # 按日期倒序取全市场上榜明细，从中提取最近一个实际交易日。
        board_rows = _query("RPT_DAILYBILLBOARD_DETAILSNEW", page_size=500,
                            sort_columns="TRADE_DATE", sort_types="-1")
        dates = []
        for row in board_rows:
            date = str(row.get("TRADE_DATE", ""))[:10]
            if date and date not in dates:
                dates.append(date)
            if len(dates) >= 1:
                break
        if not dates:
            raise RuntimeError("龙虎榜暂无最近交易日数据")

        name_by_code = {}
        for row in board_rows:
            code = str(row.get("SECURITY_CODE", ""))
            if code and row.get("SECURITY_NAME_ABBR"):
                name_by_code[code] = str(row.get("SECURITY_NAME_ABBR"))

        seat_totals = defaultdict(float)
        seat_stocks = defaultdict(lambda: defaultdict(lambda: {"amount": 0.0, "dates": set()}))
        sell_totals = defaultdict(float)
        sell_stocks = defaultdict(lambda: defaultdict(lambda: {"amount": 0.0, "dates": set()}))
        stock_seats = defaultdict(lambda: {"name": "", "amount": 0.0, "seats": set(), "dates": set()})
        stock_flow = defaultdict(lambda: {
            "name": "", "buy": 0.0, "sell": 0.0,
            "buy_seats": set(), "sell_seats": set(),
            "buy_dates": set(), "sell_dates": set(),
        })
        # 同一股票同一席位可能因触发多个龙虎榜原因重复出现；买入明细金额
        # 通常是同一笔统计，按每日/股票/席位保留金额最大的一行，避免重复累加。
        seen = set()
        rows_used = 0
        for date in dates:
            details = _query("RPT_BILLBOARD_DAILYDETAILSBUY",
                             filter_str=f"(TRADE_DATE='{date}')", page_size=500,
                             sort_columns="BUY", sort_types="-1")
            for row in details:
                code = str(row.get("SECURITY_CODE", ""))
                seat = str(row.get("OPERATEDEPT_NAME", "")).strip()
                try:
                    buy = float(row.get("BUY") or 0)
                except (TypeError, ValueError):
                    buy = 0.0
                if not code or not seat or buy <= 0 or not _is_known_seat(seat):
                    continue
                # 某些股票因多条上榜原因会重复返回相同席位，避免重复计入。
                key = (date, code, seat)
                if key in seen:
                    continue
                seen.add(key)
                rows_used += 1
                seat_totals[seat] += buy
                entry = seat_stocks[seat][code]
                entry["amount"] += buy
                entry["dates"].add(date)
                stock = stock_seats[code]
                stock["name"] = name_by_code.get(code, code)
                stock["amount"] += buy
                stock["seats"].add(seat)
                stock["dates"].add(date)
                flow = stock_flow[code]
                flow["name"] = name_by_code.get(code, code)
                flow["buy"] += buy
                flow["buy_seats"].add(seat)
                flow["buy_dates"].add(date)

            sell_details = _query("RPT_BILLBOARD_DAILYDETAILSSELL",
                                  filter_str=f"(TRADE_DATE='{date}')", page_size=500,
                                  sort_columns="SELL", sort_types="-1")
            sell_seen = set()
            for row in sell_details:
                code = str(row.get("SECURITY_CODE", ""))
                seat = str(row.get("OPERATEDEPT_NAME", "")).strip()
                try:
                    sell = float(row.get("SELL") or 0)
                except (TypeError, ValueError):
                    sell = 0.0
                if not code or not seat or sell <= 0 or not _is_known_seat(seat):
                    continue
                key = (date, code, seat)
                if key in sell_seen:
                    continue
                sell_seen.add(key)
                sell_totals[seat] += sell
                entry = sell_stocks[seat][code]
                entry["amount"] += sell
                entry["dates"].add(date)
                flow = stock_flow[code]
                flow["name"] = name_by_code.get(code, code)
                flow["sell"] += sell
                flow["sell_seats"].add(seat)
                flow["sell_dates"].add(date)

        seats = []
        for seat, total in sorted(seat_totals.items(), key=lambda item: item[1], reverse=True)[:5]:
            holdings = []
            for code, detail in sorted(seat_stocks[seat].items(), key=lambda item: item[1]["amount"], reverse=True)[:5]:
                holdings.append({"code": code, "name": name_by_code.get(code, code),
                                 "buy_wan": round(detail["amount"] / 10000, 1),
                                 "dates": sorted(detail["dates"], reverse=True)})
            seats.append({"seat": seat, "buy_wan": round(total / 10000, 1),
                          "stocks": holdings})

        sell_seats = []
        for seat, total in sorted(sell_totals.items(), key=lambda item: item[1], reverse=True)[:5]:
            holdings = []
            for code, detail in sorted(sell_stocks[seat].items(), key=lambda item: item[1]["amount"], reverse=True)[:5]:
                holdings.append({"code": code, "name": name_by_code.get(code, code),
                                 "sell_wan": round(detail["amount"] / 10000, 1),
                                 "dates": sorted(detail["dates"], reverse=True)})
            sell_seats.append({"seat": seat, "sell_wan": round(total / 10000, 1),
                               "stocks": holdings})

        alerts = []
        for code, item in stock_seats.items():
            if len(item["seats"]) < 2:
                continue
            alerts.append({"code": code, "name": item["name"],
                           "seat_count": len(item["seats"]),
                           "buy_wan": round(item["amount"] / 10000, 1),
                           "seats": sorted(item["seats"]),
                           "dates": sorted(item["dates"], reverse=True)})
        alerts.sort(key=lambda item: (item["seat_count"], item["buy_wan"]), reverse=True)
        # 以股票为单位汇总买卖金额，避免同一只股票同时出现在流入和流出主榜。
        # 净额接近零或买卖两侧均有较强席位时，统一归入“分歧对冲”。
        attack_stocks, retreat_stocks, dispute_stocks = [], [], []
        for code, item in stock_flow.items():
            buy, sell = item["buy"], item["sell"]
            gross, net = buy + sell, buy - sell
            if gross <= 0:
                continue
            buy_seat_count, sell_seat_count = len(item["buy_seats"]), len(item["sell_seats"])
            buy_days, sell_days = len(item["buy_dates"]), len(item["sell_dates"])
            balance = abs(net) / gross
            record = {
                "code": code, "name": item["name"] or code,
                "buy_wan": round(buy / 10000, 1), "sell_wan": round(sell / 10000, 1),
                "net_wan": round(net / 10000, 1),
                "buy_seat_count": buy_seat_count, "sell_seat_count": sell_seat_count,
                "buy_days": buy_days, "sell_days": sell_days,
                "buy_dates": sorted(item["buy_dates"], reverse=True),
                "sell_dates": sorted(item["sell_dates"], reverse=True),
                "buy_seats": sorted(item["buy_seats"]), "sell_seats": sorted(item["sell_seats"]),
                "balance": round(balance, 3),
            }
            # 双向金额都较大且净额优势不足，优先提示高换手博弈。
            if buy > 0 and sell > 0 and (balance < 0.25 or (buy_seat_count >= 2 and sell_seat_count >= 2 and balance < 0.4)):
                record["label"] = "席位分歧/高换手"
                dispute_stocks.append(record)
            elif net > 0:
                record["label"] = "净进攻"
                attack_stocks.append(record)
            elif net < 0:
                record["label"] = "净撤退"
                retreat_stocks.append(record)
        attack_stocks.sort(key=lambda x: (x["net_wan"], x["buy_days"], x["buy_seat_count"]), reverse=True)
        retreat_stocks.sort(key=lambda x: (x["net_wan"], x["sell_days"], x["sell_seat_count"]))
        dispute_stocks.sort(key=lambda x: (x["buy_wan"] + x["sell_wan"], x["buy_seat_count"] + x["sell_seat_count"]), reverse=True)
        # 机会等级是“龙虎榜资金结构分”，不包含盘中价格/成交量确认。
        # 净买入优势、席位协同、持续性越强分数越高；单席位集中和明显双向交易扣分。
        max_attack_net = max((x["net_wan"] for x in attack_stocks), default=1.0)
        for item in attack_stocks:
            dominance = max(0.0, min(1.0, item["net_wan"] / max(item["buy_wan"], 1.0)))
            scale = max(0.0, min(1.0, item["net_wan"] / max(max_attack_net, 1.0)))
            seat_score = min(1.0, item["buy_seat_count"] / 3)
            day_score = min(1.0, item["buy_days"] / 1)
            score = 35 * dominance + 25 * scale + 20 * seat_score + 20 * day_score
            if item["buy_seat_count"] == 1:
                score -= 8
            item["flow_score"] = round(max(0.0, min(100.0, score)), 1)
            if score >= 72:
                item["grade"], item["signal"] = "A", "资金强，可等量价确认"
            elif score >= 55:
                item["grade"], item["signal"] = "B", "资金偏强，观察回踩"
            else:
                item["grade"], item["signal"] = "C", "单席位或持续性弱"
        max_retreat_net = max((abs(x["net_wan"]) for x in retreat_stocks), default=1.0)
        for item in retreat_stocks:
            dominance = max(0.0, min(1.0, abs(item["net_wan"]) / max(item["sell_wan"], 1.0)))
            scale = max(0.0, min(1.0, abs(item["net_wan"]) / max(max_retreat_net, 1.0)))
            score = 40 * dominance + 30 * scale + 15 * min(1.0, item["sell_seat_count"] / 3) + 15 * min(1.0, item["sell_days"] / 1)
            item["flow_score"] = round(max(0.0, min(100.0, score)), 1)
            item["grade"] = "高" if score >= 70 else ("中" if score >= 50 else "低")
            item["signal"] = "撤退风险，回避追高" if score >= 70 else "卖出偏强，谨慎观察"
        for item in dispute_stocks:
            item["flow_score"] = round((1 - item["balance"]) * 100, 1)
            # 分歧榜只保留最关键的行动提示，避免右侧单元格过长撑高整行。
            item["grade"], item["signal"] = "分歧", "等待方向"
        payload = {"fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "fetched_ts": now, "dates": dates, "seats": seats,
                   "sell_seats": sell_seats,
                   "attack_stocks": attack_stocks[:10], "retreat_stocks": retreat_stocks[:10],
                   "dispute_stocks": dispute_stocks[:10], "alerts": alerts[:20], "rows_used": rows_used,
                   "available": bool(seats),
                   "note": "按公开营业部地址关键词识别活跃席位并按股票汇总；净额接近零的双向交易归入分歧对冲。龙虎榜通常收盘后披露。"}
    except Exception as exc:
        cached = _load_cache()
        if cached:
            cached["stale"] = True
            cached["error"] = str(exc)
            _MEM_CACHE, _MEM_CACHE_AT = cached, now
            return cached
        payload = {"fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                   "fetched_ts": now, "dates": [], "seats": [], "sell_seats": [],
                   "attack_stocks": [], "retreat_stocks": [], "dispute_stocks": [], "alerts": [],
                   "rows_used": 0, "available": False, "error": str(exc),
                   "note": "龙虎榜数据暂不可用，可能尚未披露或接口暂时受限。"}
    _save_cache(payload)
    _MEM_CACHE, _MEM_CACHE_AT = payload, now
    return payload
