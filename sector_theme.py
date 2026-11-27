"""主题板块指数与资金概览（东方财富公开板块行情）。"""
from __future__ import annotations

import json
import time
import math
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
CACHE_FILE = ROOT / "data" / "sector_theme_cache.json"
_CACHE: tuple[float, list[dict]] | None = None
_CACHE_SECONDS = 180
CROWD_HISTORY = ROOT / 'data' / 'theme_crowding_history.json'


def crowding_view(item):
    """Compare theme turnover share with prior completed daily snapshots."""
    try:
        history = json.loads(CROWD_HISTORY.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        history = {}
    stamp = str(item.get('updated_at', ''))
    day = stamp[:10]
    share = item.get('amount_share')
    if not isinstance(share, (int,float)) or not math.isfinite(share) or share <= 0:
        return {'label':'数据不足','class':'position-middle','note':'有效成交额占比缺失'}
    prior = sorted((d,v) for d,v in history.get(item.get('theme'),{}).items()
                   if d < day and isinstance(v,(int,float)) and math.isfinite(v) and v > 0)[-60:]
    note = f"成交额占比 {share:.2f}%；历史收盘样本 {len(prior)}/20（至少20日，最多60日）。"
    note += '相对于已获取行业板块成交额合计；板块可能重叠，不代表全市场独立资金或机构持仓拥挤。'
    if len(prior)<20:
        return {'label':'待积累','class':'position-middle','note':note}
    percentile = 100*sum(v<share for _,v in prior)/len(prior)
    percentile += 50*sum(v==share for _,v in prior)/len(prior)
    label, css = ('高','position-high') if percentile>=80 else (('低','position-low') if percentile<=20 else ('中','position-middle'))
    return {'label':f'{label} · {percentile:.0f}分位','class':css,'note':note+'按当前快照估算，历史分位不预测涨跌。'}


def record_crowding_close(rows):
    """Do not turn intraday cached snapshots into daily observations."""
    now = datetime.now()
    if now.weekday()>=5 or now.strftime('%H:%M')<'15:05':
        return
    try:
        history=json.loads(CROWD_HISTORY.read_text(encoding='utf-8'))
    except (OSError,ValueError):
        history={}
    for item in rows:
        stamp=str(item.get('updated_at',''))
        value=item.get('amount_share',0)
        if stamp[:10]!=now.strftime('%Y-%m-%d') or stamp[11:16]<'15:05' or not value>0:
            continue
        samples=history.setdefault(item['theme'],{})
        samples[stamp[:10]]=value
        history[item['theme']]=dict(sorted(samples.items())[-90:])
    if history:
        CROWD_HISTORY.parent.mkdir(parents=True,exist_ok=True)
        temp=CROWD_HISTORY.with_suffix('.tmp')
        temp.write_text(json.dumps(history,ensure_ascii=False),encoding='utf-8')
        temp.replace(CROWD_HISTORY)

THEMES = [
    ("泛科技", ("半导体", "光学光电子", "通信设备", "软件开发", "计算机设备", "电子元件", "互联网服务")),
    ("泛消费", ("食品饮料", "酿酒行业", "房地产开发", "房地产服务", "家电行业", "商业百货", "旅游酒店")),
    ("泛周期", ("贵金属", "有色金属", "钢铁行业", "煤炭行业", "石油行业", "采掘行业", "化纤行业")),
    ("高端制造", ("电源设备", "电池", "专用设备", "通用设备", "汽车零部件", "航空机场", "电机")),
    ("医药健康", ("生物制品", "化学制药", "中药", "医疗器械", "医疗服务", "化学制品")),
]

THEME_FUNDAMENTALS = {
    "泛科技": ("AI算力、国产替代与企业IT资本开支是核心驱动", "高估值、技术迭代和资本开支不及预期"),
    "泛消费": ("居民收入预期、地产企稳与渠道去库存决定修复斜率", "需求恢复偏弱、价格竞争和地产信用风险"),
    "泛周期": ("全球补库、供给约束与商品价格上行带来盈利弹性", "商品价格回落、美元走强和产能释放"),
    "高端制造": ("设备更新、出口与新能源/航空订单支撑中期景气", "订单波动、价格战和应收账款压力"),
    "医药健康": ("创新药兑现、老龄化需求和政策边际改善", "集采降价、研发失败和医保控费"),
}


def _read_cache() -> list[dict]:
    try:
        value = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return value if isinstance(value, list) else []
    except (OSError, ValueError, TypeError):
        return []


def _fetch_boards() -> list[dict]:
    rows = []
    for page in range(1, 7):
        params = {"pn": page, "pz": 100, "po": 1, "np": 1, "ut": "bd1d9ddb04089700cf9c27f6f7426281", "fltt": 2, "invt": 2, "fid": "f3", "fs": "m:90+t:2", "fields": "f12,f14,f2,f3,f6,f9,f23,f62,f184,f66,f104,f105,f109,f164,f165,f174,f175"}
        url = "https://push2delay.eastmoney.com/api/qt/clist/get?" + urlencode(params)
        req = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
        try:
            with urlopen(req, timeout=12) as response:
                payload = json.loads(response.read().decode("utf-8", errors="ignore"))
        except Exception:
            continue
        for item in ((payload.get("data") or {}).get("diff") or []):
            try:
                def number(key):
                    raw = item.get(key)
                    return float(raw) if raw not in (None, "", "-") else 0.0
                rows.append({"code": str(item.get("f12", "")), "name": str(item.get("f14", "未知")), "price": number("f2"), "change_pct": number("f3"), "change_5d": number("f109"), "amount": number("f6"), "pe": number("f9"), "pb": number("f23"), "main_net": number("f62"), "main_ratio": number("f184"), "main_net_5d": number("f164"), "main_ratio_5d": number("f165"), "main_net_10d": number("f174"), "main_ratio_10d": number("f175"), "up_count": number("f104"), "down_count": number("f105"), "super_large": number("f66")})
            except (TypeError, ValueError):
                continue
    return rows


def _position(change: float, flow: float) -> tuple[str, str]:
    if change >= 2 and flow > 0:
        return "高位偏强", "position-high"
    if change >= 2 and flow <= 0:
        return "高位分歧", "position-high"
    if change <= -1 and flow > 0:
        return "低位承接", "position-low"
    if change <= -1 and flow <= 0:
        return "低位走弱", "position-low"
    return "中位震荡", "position-middle"


def fetch_theme_sectors(active: bool = True) -> list[dict]:
    global _CACHE
    if _CACHE and time.time() - _CACHE[0] < _CACHE_SECONDS:
        return [dict(item) for item in _CACHE[1]]
    if not active:
        return _read_cache()
    try:
        boards = _fetch_boards()
    except Exception:
        stale = _read_cache()
        return stale
    result = []
    total_amount = sum(row.get("amount", 0.0) for row in boards)
    all_pe = sorted(row["pe"] for row in boards if row.get("pe", 0) > 0)
    for theme, keywords in THEMES:
        members = [row for row in boards if any(keyword in row["name"] for keyword in keywords)]
        if not members:
            continue
        change = sum(row["change_pct"] for row in members) / len(members)
        change_5d = sum(row.get("change_5d", 0) for row in members) / len(members)
        flow = sum(row["main_net"] for row in members)
        flow_5d = sum(row.get("main_net_5d", 0) for row in members)
        flow_10d = sum(row.get("main_net_10d", 0) for row in members)
        ratio = sum(row["main_ratio"] for row in members) / len(members)
        amount = sum(row.get("amount", 0.0) for row in members)
        valid_pe = [row["pe"] for row in members if row.get("pe", 0) > 0]
        valid_pb = [row["pb"] for row in members if row.get("pb", 0) > 0]
        # 中位数比简单平均更不易被极端高估值成分扭曲；市场分位是
        # 当前横截面相对位置，不冒充缺失的五年历史分位。
        pe = sorted(valid_pe)[len(valid_pe) // 2] if valid_pe else 0.0
        pb = sorted(valid_pb)[len(valid_pb) // 2] if valid_pb else 0.0
        pe_market_percentile = (sum(v <= pe for v in all_pe) / len(all_pe) * 100) if (pe and all_pe) else None
        up_count = sum(row.get("up_count", 0) for row in members)
        down_count = sum(row.get("down_count", 0) for row in members)
        position, position_class = _position(change, flow)
        if change >= 1 and flow > 0:
            consensus = "偏乐观（价涨且资金流入）"
        elif change <= -1 and flow < 0:
            consensus = "偏谨慎（价跌且资金流出）"
        else:
            consensus = "分歧（价格与资金未完全同向）"
        opportunity, risk = THEME_FUNDAMENTALS.get(theme, ("关注盈利与需求边际改善", "关注估值与盈利不匹配"))
        result.append({"theme": theme, "change_pct": round(change, 2), "change_5d": round(change_5d, 2), "main_net": round(flow, 2), "main_net_5d": round(flow_5d, 2), "main_net_10d": round(flow_10d, 2), "main_ratio": round(ratio, 2), "amount": round(amount, 2), "amount_share": round(amount / total_amount * 100, 2) if total_amount else 0.0, "pe": round(pe, 2) if pe else None, "pb": round(pb, 2) if pb else None, "pe_coverage": round(len(valid_pe) / len(members) * 100, 1), "pb_coverage": round(len(valid_pb) / len(members) * 100, 1), "pe_market_percentile": round(pe_market_percentile, 1) if pe_market_percentile is not None else None, "up_count": up_count, "down_count": down_count, "consensus": consensus, "position": position, "position_class": position_class, "opportunity": opportunity, "risk": risk, "members": [row["name"] for row in members[:8]], "member_count": len(members), "updated_at": time.strftime("%Y-%m-%d %H:%M:%S")})
    if result:
        if len(boards) >= 50:
            record_crowding_close(result)
        try:
            CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            CACHE_FILE.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    _CACHE = (time.time(), result)
    return [dict(item) for item in result]
