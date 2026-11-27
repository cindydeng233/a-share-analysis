"""主板长线扫描器。

股票池与周K分离缓存；每次交易时段只扫描一批，持续轮换覆盖主板，避免单次请求数过大。
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from swing_points import _calculate as _daily_signal, _weekly_stage
from capital_rank import fetch_stock_fund_flow
from live_quotes import fetch_realtime_quotes
from core_signals import calculate_core_signals, combine_recommendation

ROOT = Path(__file__).resolve().parent
UNIVERSE_FILE = ROOT / "data" / "main_board_universe_cache.json"
RESULT_FILE = ROOT / "data" / "long_term_candidates_cache.json"
PREFIXES = ("000", "001", "002", "003", "600", "601", "603", "605")
_CACHE_SECONDS = 300
_FULL_SCAN_WORKERS = 8        # K线自带连接池与5分钟缓存，8 线程实测全市场 60 秒、失败 6/2991；再往上加收益很小
_SCAN_RETRY_ONCE = True       # 取数失败的多半是被限流，歇一下降并发补一遍
CLOSED_BAR_CUTOFF = "15:05"   # 交易日该时刻之后，当天K线视为已定型
RESCAN_SECONDS = 900          # 后台检查间隔（只在收盘后且当天没扫过时才真扫）
STATE_FILE = ROOT / "data" / "long_term_scan_state.json"

# 榜单口径（四条硬条件同时成立）：日线 MACD 底背离 + 日线布林中下轨 + 背离够新鲜 + DIF>DEA 动能转正。
BOLL_POSITION_MAX = 50.0   # 布林位置上限（0=下轨、50=中轨、100=上轨），<= 该值记为中下轨
DIVERGENCE_MIN_GAP = 5     # 两个低点至少间隔的交易日数，间隔过短视为噪声级背离
DIVERGENCE_MAX_AGE = 30    # 第二低点距今天数上限，超过说明底背离已经陈旧
_STAGE_RANK = {2: 4, 1: 3, 3: 2, 4: 1}  # 同级分数下优先展示更早期的周线阶段（2 > 1 > 3 > 4）
# 回测结论：底背离本身只是“跌不动”，DIF 上穿 DEA（动能转正）才是“开始往上走”。
# 240 只主板股、5045 个样本里，DIF>DEA 的 20 日均涨 +3.26%/胜率 59.1%，DIF<DEA 只有 +0.24%/45.5%，
# 因此把“动能已转正”和“背离两点不过近/不过旧”一起升级为硬条件。
REQUIRE_MACD_MOMENTUM = True
_scan_meta: dict = {"running": False, "scanned": 0, "universe_size": 0, "bar_date": "", "message": ""}
_scan_requested = threading.Event()
_last_quote_refresh = 0.0
_last_universe_refresh = 0.0
_UNIVERSE_RETRY_SECONDS = 900


def _refresh_display_quotes(candidates: list[dict], limit: int) -> None:
    """刷新即将展示的候选现价，避免把股票池建立时的旧价当成现价。"""
    global _last_quote_refresh
    display = candidates[:limit]
    if not display or time.time() - _last_quote_refresh < 30:
        return
    quotes = fetch_realtime_quotes([item.get("code", "") for item in display])
    if not quotes:
        return
    for item in display:
        quote = quotes.get(item.get("code", ""))
        if not quote:
            continue
        item["price"] = quote["price"]
        item["change_pct"] = quote["change_pct"]
        item["quote_updated_at"] = quote["updated_at"]
        item["best_buy_price"] = best_buy_price(item)
    try:
        RESULT_FILE.write_text(json.dumps(candidates, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    _last_quote_refresh = time.time()


def _setup(item: dict) -> tuple[str, list[str]]:
    """将第二阶段股票分成突破、回踩、启动三类，避免只给笼统的观察结论。"""
    stage = int(item.get("stage_code", 0) or 0)
    close = float(item.get("weekly_close", item.get("price", 0)) or 0)
    ma30 = float(item.get("ma30_week", 0) or 0)
    high20 = float(item.get("high20_week", 0) or 0)
    slope = float(item.get("ma30_slope", 0) or 0)
    volume = float(item.get("volume_ratio_week", 0) or 0)
    gain13 = float(item.get("gain13_week", 0) or 0)
    if stage != 2 or close <= 0 or ma30 <= 0:
        return ("等待启动" if stage == 1 else "趋势不合格"), []
    reasons: list[str] = []
    near_ma = abs(close / ma30 - 1) <= 0.06
    if bool(item.get("breakout_week")) and not bool(item.get("far_from_breakout")):
        reasons.extend(["放量突破近20周高点", f"周线量比 {volume:.2f}"])
        return "突破确认", reasons
    # 上升阶段回到30周线附近且缩量，优先作为低追高风险的回踩候选。
    if near_ma and volume <= 1.20 and not bool(item.get("far_from_breakout")):
        reasons.extend(["回踩30周线附近", "周线缩量"])
        return "趋势回踩", reasons
    # 刚转强但尚未严重加速，作为启动候选；顶背离或远离突破点不升级。
    if not bool(item.get("far_from_breakout")) and slope > 0.30 and (bool(item.get("macd_golden_cross")) or float(item.get("macd_hist", 0) or 0) > 0 or 5 <= gain13 <= 18):
        reasons.extend(["30周线转强", "动能修复/启动"])
        return "趋势启动", reasons
    return "趋势强但不追高", ["第二阶段但缺少安全触发"]


def _boll_position(item: dict, key: str = "daily_boll_position") -> float:
    """读取日线布林位置（0=下轨、50=中轨、100=上轨）。

    缺失或异常时返回 100，表示“不在中下轨”，避免把没有数据的股票误判为符合条件。
    这里不能写成 `value or 100`，否则位置恰好为 0（贴下轨）时会被当成缺失。
    """
    try:
        return float(item.get(key))
    except (TypeError, ValueError):
        return 100.0


def _macd_momentum_ok(item: dict) -> bool:
    """日线 DIF 是否已经上穿 DEA（MACD 金叉/动能转正）。"""
    return float(item.get("daily_macd", 0) or 0) > float(item.get("daily_macd_signal", 0) or 0)


def _divergence_fresh(item: dict) -> bool:
    """背离两点间隔与新鲜度是否达标，避免噪声级和过期信号。"""
    if not item.get("daily_macd_bullish_divergence"):
        return False
    gap = int(item.get("daily_macd_bullish_divergence_gap", 0) or 0)
    age = int(item.get("daily_macd_bullish_divergence_age", 0) or 0)
    return gap >= DIVERGENCE_MIN_GAP and age <= DIVERGENCE_MAX_AGE


def _hard_conditions_ok(item: dict) -> bool:
    """榜单硬条件：底背离 + 中下轨 + 无顶背离 + 背离够新鲜 + 动能已转正。

    `_score_components` 与 `scan_status` 共用本函数，避免页面漏斗数字和实际榜单口径漂移。
    """
    return bool(
        item.get("daily_macd_bullish_divergence")
        and _boll_position(item) <= BOLL_POSITION_MAX
        and not item.get("daily_macd_bearish_divergence")
        and _divergence_fresh(item)
        and (not REQUIRE_MACD_MOMENTUM or _macd_momentum_ok(item))
    )


def _daily_divergence_setup(item: dict) -> tuple[str, list[str]]:
    """日线底背离与布林中下轨的分层：硬条件满足的部分给出买点分级。"""
    confirmed = bool(item.get("daily_macd_bullish_divergence"))
    potential = bool(item.get("daily_potential_bottom"))
    position = _boll_position(item)
    in_band = position <= BOLL_POSITION_MAX
    volume = float(item.get("daily_volume_ratio", 0) or 0)
    breakout = bool(item.get("daily_breakout"))
    if confirmed and in_band:
        reasons = [f"日线MACD底背离", f"布林位置 {position:.0f}%，处于中下轨"]
        if breakout:
            return "底背离+中下轨+放量突破", reasons + [f"放量突破20日高点，量比 {volume:.2f}"]
        if volume >= 1.2:
            return "底背离+中下轨+放量确认", reasons + [f"日线量比 {volume:.2f}，尚未突破20日高点"]
        return "底背离+中下轨待放量", reasons + [f"日线量比 {volume:.2f}，等待放量突破"]
    if confirmed:
        return "底背离尚未回到中下轨", [f"日线MACD底背离", f"布林位置 {position:.0f}%，仍在中轨上方"]
    if in_band:
        return "中下轨等待底背离", [f"布林位置 {position:.0f}%，处于中下轨", "日线MACD尚未确认底背离"]
    if potential:
        return "潜在底部待确认", ["接近20日低点且MACD动能修复，尚未构成底背离"]
    return "非底背离", ["未发现已确认的日线MACD底背离"]


def recommendation_score(item: dict) -> tuple[float, str, list[str]]:
    """计算趋势基础分；最终分数还会叠加 MACD、形态、资金和市场环境。"""
    stage = int(item.get("stage_code", 0) or 0)
    slope = float(item.get("ma30_slope", 0) or 0)
    gain13 = float(item.get("gain13_week", 0) or 0)
    range20 = float(item.get("range20_week", 0) or 0)
    volume_ratio = float(item.get("volume_ratio_week", 0) or 0)
    close = float(item.get("weekly_close", item.get("price", 0)) or 0)
    high20 = float(item.get("high20_week", 0) or 0)
    score = 45.0 if stage == 2 else (25.0 if stage == 1 else 0.0)
    reasons: list[str] = []

    if stage == 2:
        reasons.append("第二阶段上升")
        # 30周线向上是长线趋势的核心，避免极端斜率无限加分。
        slope_points = min(20.0, max(0.0, slope * 1.5))
        score += slope_points
        if slope_points >= 8:
            reasons.append("30周线向上")
    elif stage == 1:
        reasons.append("第一阶段筑底")
        score += min(8.0, max(0.0, (25.0 - range20) * 0.32))
        if range20 <= 25:
            reasons.append("20周波动收窄")

    # 13周涨幅适度转强加分，过热时不继续奖励，避免追高。
    if 5 <= gain13 <= 30:
        score += min(12.0, (gain13 - 5) * 0.48)
        reasons.append("13周涨幅适中")
    elif gain13 > 60:
        score -= 5.0
        reasons.append("13周涨幅过高")
    elif stage == 1 and gain13 < 0:
        score -= 3.0
        reasons.append("筑底期动能偏弱")

    if item.get("breakout_week"):
        score += 10.0
        reasons.append("放量突破20周高点")
    elif high20 and close >= high20 * 0.97:
        score += 5.0
        reasons.append("接近20周高点")

    if item.get("far_from_breakout"):
        score -= 20.0
        reasons.append("远离突破点，不追高")
    elif stage == 2 and high20 and close > 0 and close / high20 >= 0.94:
        score += 2.0

    score = round(max(0.0, min(100.0, score)), 1)
    level = "趋势基础"
    return score, level, reasons


def best_buy_price(item: dict) -> float:
    """计算长线回踩参考价，不把当前高位价格直接当作买入价。"""
    ma30 = float(item.get("ma30_week", 0) or 0)
    high20 = float(item.get("high20_week", 0) or 0)
    current = float(item.get("price", item.get("weekly_close", 0)) or 0)
    stage = int(item.get("stage_code", 0) or 0)
    if ma30 <= 0:
        return 0.0
    if stage == 1:
        target = ma30 * 1.02
    elif high20 > 0:
        # 上升阶段以近20周高点下方约8%作为突破后的回踩区，
        # 同时不低于30周线，避免追在高点或把价位设得过低。
        target = max(ma30 * 1.02, high20 * 0.92)
    else:
        target = ma30 * 1.02
    if current > 0 and target >= current:
        target = min(target, current * 0.98)
    return round(max(0.01, target), 2)


def _score_components(item: dict, core: dict, market_score: float) -> tuple[float, dict, str, list[str]]:
    """返回日线底背离 + 布林中下轨的综合评分。

    权重：趋势 25%、日线 MACD 25%、布林位置 20%、量能 10%、资金 10%、大盘 10%。
    其中只有“日线确认底背离 + 处于布林中下轨 + 无日线顶背离”是硬条件，
    周线阶段、大盘环境、资金强弱都只参与打分和风险提示，不再一票否决。
    """
    stage = int(item.get("stage_code", 0) or 0)
    close = float(item.get("daily_close", item.get("price", 0)) or 0)
    ma30 = float(item.get("ma30_week", 0) or 0)
    slope = float(item.get("ma30_slope", 0) or 0)
    high20 = float(item.get("high20_week", 0) or 0)
    range20 = float(item.get("range20_week", 0) or 0)
    setup, setup_reasons = _setup(item)
    daily_setup, daily_setup_reasons = _daily_divergence_setup(item)

    # 1) 趋势：周线阶段与 30 周线斜率，只作为权重项。
    trend = 25.0
    if stage == 2:
        trend = 70.0 + min(20.0, max(0.0, slope * 2.0))
        if close > ma30 > 0:
            trend += 5.0
    elif stage == 1:
        trend = 62.0 + min(10.0, max(0.0, (25.0 - range20) * 0.4))
    elif stage == 3:
        trend = 42.0
    trend = max(0.0, min(100.0, trend))

    # 2) 日线 MACD：动能修复程度与底背离质量。
    macd = 38.0
    dif, dea = float(item.get("daily_macd", 0) or 0), float(item.get("daily_macd_signal", 0) or 0)
    hist, prev_hist = float(item.get("daily_macd_hist", 0) or 0), float(item.get("daily_macd_hist_prev", 0) or 0)
    if dif > dea:
        macd += 14
    if hist > prev_hist:
        macd += 12
    if item.get("daily_macd_golden_cross"):
        macd += 12
    if item.get("daily_macd_bullish_divergence"):
        macd += 24
        gap = int(item.get("daily_macd_bullish_divergence_gap", 0) or 0)
        age = int(item.get("daily_macd_bullish_divergence_age", 0) or 0)
        if gap >= 8:
            macd += 6
        if age <= 10:
            macd += 6
    if item.get("daily_macd_bearish_divergence"):
        macd -= 30
    macd = max(0.0, min(100.0, macd))

    # 3) 布林位置：越靠近下轨越高分，跌破下轨只给次高分并提示。
    position = _boll_position(item)
    if position < 0:
        band = 80.0
    else:
        band = max(0.0, min(100.0, 100.0 - (position - 5.0) * 1.5))

    # 4) 量能：温和放量优先，放量下跌直接降级。
    volume = float(item.get("daily_volume_ratio", 0) or 0)
    if volume < 0.8:
        energy = 60.0
    elif volume < 1.2:
        energy = 66.0
    elif volume < 2.0:
        energy = 82.0
    else:
        energy = 88.0
    if float(item.get("daily_macd_hist", 0) or 0) < float(item.get("daily_macd_hist_prev", 0) or 0) and volume >= 2.0:
        energy = 40.0

    capital = float(core.get("capital", {}).get("score", 50) or 50)
    market = max(0.0, min(100.0, float(market_score or 50)))
    score = round(trend * 0.25 + macd * 0.25 + band * 0.20 + energy * 0.10 + capital * 0.10 + market * 0.10, 1)

    # 风险项只用于提示和降级说明，不参与是否入选的判定。
    risk_flags: list[str] = []
    if not item.get("daily_macd_bullish_divergence"):
        risk_flags.append("日线未确认底背离")
    if position > BOLL_POSITION_MAX:
        risk_flags.append("尚未回到布林中下轨")
    if REQUIRE_MACD_MOMENTUM and not _macd_momentum_ok(item):
        risk_flags.append("动能尚未转正（DIF 仍在 DEA 下方），等金叉再动手")
    if item.get("daily_macd_bearish_divergence"):
        risk_flags.append("日线MACD顶背离，方向冲突")
    if stage in {3, 4}:
        risk_flags.append(f"周线处于{str(item.get('stage', '')).split(' ')[0]}，趋势尚未转好")
    if market < 40:
        risk_flags.append("大盘环境偏弱，建议降低仓位")
    if item.get("far_from_breakout"):
        risk_flags.append("周线远离突破点，不追高")
    capital_score = float(core.get("capital", {}).get("score", 50) or 50)
    if capital_score <= 35 or (float(item.get("main_net_inflow", 0) or 0) < 0 and float(item.get("five_day_main_net", 0) or 0) < 0):
        risk_flags.append("资金持续偏弱")
    gap = int(item.get("daily_macd_bullish_divergence_gap", 0) or 0)
    age = int(item.get("daily_macd_bullish_divergence_age", 0) or 0)
    if item.get("daily_macd_bullish_divergence") and gap < DIVERGENCE_MIN_GAP:
        risk_flags.append(f"底背离两点仅间隔 {gap} 个交易日，偏噪声")
    if item.get("daily_macd_bullish_divergence") and age > DIVERGENCE_MAX_AGE:
        risk_flags.append(f"底背离距今 {age} 个交易日，信号偏旧")
    if position < 0:
        risk_flags.append("已跌破布林下轨，等待收回")

    eligible = _hard_conditions_ok(item)
    status = daily_setup if eligible else ("已排除" if item.get("daily_macd_bearish_divergence") else daily_setup)
    components = {
        "trend": round(trend, 1),
        "macd": round(macd, 1),
        "band": round(band, 1),
        "energy": round(energy, 1),
        "capital": round(capital, 1),
        "market": round(market, 1),
        "eligible": eligible,
        "risk_flags": risk_flags,
    }
    return score, components, status, setup_reasons + daily_setup_reasons


def _rank_candidates(candidates: list[dict], market_score: float = 50.0) -> list[dict]:
    for item in candidates:
        trend_score, _, reasons = recommendation_score(item)
        item["trend_score"] = trend_score
        core = calculate_core_signals(item, market_score=market_score)
        combined = combine_recommendation(item, core)
        score, components, status, setup_reasons = _score_components(item, core, market_score)
        item["recommendation_score"] = score
        # 级别同时看评分和风险项数量：评分够高但风险项很多时降一级，避免“高分陷阱”。
        risk_count = len(components["risk_flags"])
        if not components["eligible"]:
            item["recommendation_level"] = "回避" if item.get("daily_macd_bearish_divergence") else "观察"
        elif score >= 58 and risk_count <= 2:
            item["recommendation_level"] = "重点关注"
        elif score >= 52 and risk_count <= 4:
            item["recommendation_level"] = "关注"
        else:
            item["recommendation_level"] = "观察"
        # GS 为 S（趋势转弱）或三指标风险共振时，最高只给“关注”，避免逆势推前排。
        gs_label = str((core.get("gs") or {}).get("label", ""))
        if gs_label == "S" or str(core.get("resonance", "")) == "风险共振":
            if item["recommendation_level"] == "重点关注":
                item["recommendation_level"] = "关注"
        item["recommendation_basis"] = status
        item["selection_status"] = status
        item["daily_signal_text"] = status
        item["score_components"] = components
        reason_parts = reasons + setup_reasons
        if components["risk_flags"]:
            reason_parts.extend(components["risk_flags"])
        item["recommendation_reason"] = "；".join(dict.fromkeys(reason_parts))
        item["core_resonance"] = core.get("resonance", "等待确认")
        item["core_score"] = combined["core_score"]
        item["best_buy_price"] = best_buy_price(item)
    candidates.sort(
        key=lambda x: (
            bool(x.get("score_components", {}).get("eligible")),
            float(x.get("recommendation_score", 0) or 0),
            _STAGE_RANK.get(int(x.get("stage_code", 0) or 0), 0),
        ),
        reverse=True,
    )
    return candidates


def _display_candidates(candidates: list[dict], limit: int) -> list[dict]:
    """只把通过市场/趋势/触发三层硬条件的股票放入推荐榜，不为凑数降低标准。"""
    qualified = [item for item in candidates if item.get("score_components", {}).get("eligible")]
    return qualified[:limit]


def _read_json(path: Path, default):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value
    except (OSError, ValueError, TypeError):
        return default


def _fetch_universe_page(page: int) -> list[dict]:
    # m:0+t:6 为深市主板/原中小板，m:1+t:2 为沪市主板；不包含创业板和科创板。
    params = {"pn": page, "pz": 100, "po": 1, "np": 1, "ut": "bd1d9ddb04089700cf9c27f6f7426281", "fltt": 2, "invt": 2, "fid": "f3", "fs": "m:0+t:6,m:1+t:2", "fields": "f2,f3,f12,f14"}
    url = "https://push2.eastmoney.com/api/qt/clist/get?" + urlencode(params)
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"})
    try:
        with urlopen(request, timeout=8) as response:
            data = (json.loads(response.read().decode("utf-8", errors="ignore")).get("data") or {})
        return data.get("diff") or []
    except Exception:
        return []


def _load_universe(force: bool = False) -> list[dict]:
    global _last_universe_refresh
    cached = _read_json(UNIVERSE_FILE, [])
    # 旧版本缓存只有深圳股票；检测到缺少沪市主板时自动重建，避免继续使用不完整股票池。
    if cached and not any(str(item.get("code", "")).startswith(("600", "601", "603", "605")) for item in cached):
        # 网络接口暂时被限流时不要每次页面刷新都重打 40 个请求，先继续使用上一份缓存。
        if time.time() - _last_universe_refresh < _UNIVERSE_RETRY_SECONDS:
            return cached
        force = True
    if cached and not force:
        return cached
    _last_universe_refresh = time.time()
    pages: list[list[dict]] = [[] for _ in range(40)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(_fetch_universe_page, page): page for page in range(1, 41)}
        try:
            completed = as_completed(futures, timeout=30)
            for future in completed:
                try:
                    pages[futures[future] - 1] = future.result()
                except Exception:
                    continue
        except TimeoutError:
            pass
    rows = []
    seen = set()
    for page in pages:
        for item in page:
            code = str(item.get("f12", "")).zfill(6)
            name = str(item.get("f14", "未知"))
            if not code.startswith(PREFIXES) or code in seen or any(tag in name.upper() for tag in ("ST", "退", "停")):
                continue
            seen.add(code)
            try:
                price, change = float(item.get("f2") or 0), float(item.get("f3") or 0)
            except (TypeError, ValueError):
                continue
            if price > 0:
                rows.append({"code": code, "name": name, "price": price, "change_pct": change})
    if rows:
        try:
            UNIVERSE_FILE.parent.mkdir(parents=True, exist_ok=True)
            UNIVERSE_FILE.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    # 刷新失败时保留旧缓存，待下一个重试窗口再获取沪深完整股票池。
    return rows or cached


def _to_item(item: dict, stage: dict) -> dict:
    """把 swing_points._calculate 的结果映射成本榜使用的字段。

    _calculate 同时包含周线阶段字段和日线字段；日线字段显式加 daily_ 前缀，
    避免与周线 MACD 字段混用（原来这段映射写在 scan_main_board 里）。
    """
    return {
        **item,
        **stage,
        "daily_close": stage.get("latest", item.get("price", 0)),
        "daily_macd": stage.get("macd", 0),
        "daily_macd_signal": stage.get("macd_signal", 0),
        "daily_macd_hist": stage.get("macd_hist", 0),
        "daily_macd_hist_prev": stage.get("macd_hist_prev", 0),
        "daily_macd_golden_cross": stage.get("macd_golden_cross", False),
        "daily_macd_death_cross": stage.get("macd_death_cross", False),
        "daily_macd_bullish_divergence": stage.get("macd_bullish_divergence", False),
        "daily_macd_bearish_divergence": stage.get("macd_bearish_divergence", False),
        "daily_volume_ratio": stage.get("volume_ratio", 0),
        "daily_prior_high20": stage.get("daily_prior_high20", 0),
        "daily_prior_low20": stage.get("daily_prior_low20", 0),
        "daily_breakout": stage.get("daily_breakout", False),
        "daily_macd_bullish_divergence_gap": stage.get("macd_bullish_divergence_gap", 0),
        "daily_macd_bullish_divergence_age": stage.get("macd_bullish_divergence_age", 0),
        "daily_potential_bottom": stage.get("daily_potential_bottom", False),
        "daily_near_low": stage.get("daily_near_low", False),
        "daily_boll_position": stage.get("boll_position", 50.0),
        "daily_boll_mid": stage.get("boll_mid", 0),
        "daily_boll_upper": stage.get("boll_upper", 0),
        "daily_boll_lower": stage.get("boll_lower", 0),
        "daily_ma20": stage.get("ma20", 0),
        "daily_ma60": stage.get("ma60", 0),
        "daily_rsi": stage.get("rsi", 0),
        "daily_updated_at": stage.get("updated_at", ""),
    }


def _funnel(item: dict, counts: dict) -> None:
    """按全市场漏斗逐级累加计数，口径与 _hard_conditions_ok 逐条对应。"""
    if not item.get("daily_macd_bullish_divergence"):
        return
    counts["divergence"] += 1
    if not _divergence_fresh(item):
        return
    counts["fresh"] += 1
    if item.get("daily_macd_bearish_divergence"):
        return
    counts["no_bearish"] += 1
    if _boll_position(item) > BOLL_POSITION_MAX:
        return
    counts["in_band"] += 1
    if REQUIRE_MACD_MOMENTUM and not _macd_momentum_ok(item):
        return
    counts["momentum"] += 1
    counts["eligible"] += 1


def scan_once(limit: int | None = None, save: bool = True) -> dict:
    """把沪深主板股票池完整扫一遍，只保留通过四条硬条件的股票。

    旧版每次页面请求只扫 80 只、靠自动刷新轮换覆盖，一天下来不一定扫完整；
    现在由后台线程一次性扫完（实测 8 线程约 2~3 分钟），漏斗数字才是全市场真实覆盖。
    """
    universe = _load_universe()
    if limit:
        universe = universe[:limit]
    if not universe:
        return scan_status()
    started = time.time()
    counts = {"scanned": len(universe), "divergence": 0, "fresh": 0, "no_bearish": 0, "in_band": 0, "momentum": 0, "eligible": 0}
    results: dict[str, dict] = {}
    progress = {"done": 0}
    bar_date = ""

    def apply(item: dict, stage: dict) -> bool:
        nonlocal bar_date
        if not stage or not stage.get("available"):
            return False
        bar_date = max(bar_date, str(stage.get("bar_date") or ""))
        record = _to_item(item, stage)
        _funnel(record, counts)
        if _hard_conditions_ok(record):
            results[str(item.get("code", ""))] = record
        return True

    def sweep(items: list[dict], workers: int, track: bool) -> list[dict]:
        """跑一批取数，返回仍然失败的股票。"""
        missing: list[dict] = []
        if not items:
            return missing
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_daily_signal, entry.get("code", ""), entry.get("price", 0)): entry for entry in items}
            for future in as_completed(futures):
                entry = futures[future]
                try:
                    stage = future.result()
                except Exception:
                    stage = {}
                if not apply(entry, stage):
                    missing.append(entry)
                if track:
                    progress["done"] += 1
                    if progress["done"] % 300 == 0:
                        _scan_meta.update({"scanned": progress["done"]})
        return missing

    _scan_meta.update({"running": True, "scanned": 0, "universe_size": len(universe), "message": "全市场扫描进行中"})
    pending = sweep(universe, _FULL_SCAN_WORKERS, True)
    if pending and _SCAN_RETRY_ONCE:
        # 失败基本是被限流；歇一下、降并发补一遍，避免漏斗被漏扫扭曲。
        time.sleep(1.0)
        pending = sweep(pending, max(2, _FULL_SCAN_WORKERS // 2), False)
    failed = len(pending)
    if results:
        # 只给最终入选的股票补查资金流：全市场都查既慢又没必要。
        for record in results.values():
            record["flow_available"] = False
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(fetch_stock_fund_flow, code): code for code in results}
            try:
                for future in as_completed(futures, timeout=25):
                    code = futures[future]
                    try:
                        results[code].update(future.result())
                    except Exception:
                        results[code]["flow_available"] = False
            except TimeoutError:
                pass
    elapsed = round(time.time() - started, 1)
    payload = {
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "bar_date": bar_date,
        "universe_size": len(universe),
        "scanned": counts["scanned"],
        "ok": counts["scanned"] - failed,
        "failed": failed,
        "elapsed": elapsed,
        "counts": counts,
        "results": results,
        "coverage_count": counts["scanned"] - failed,
        "cycle_completed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "scanned_codes": [],
    }
    if save:
        try:
            STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            STATE_FILE.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            RESULT_FILE.write_text(json.dumps(_rank_candidates(list(results.values())), ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
    _scan_meta.update({
        "running": False,
        "scanned": counts["scanned"],
        "bar_date": bar_date,
        "message": f"全市场 {counts['scanned']} 只扫描完成，用时 {elapsed} 秒，四条硬条件同时成立 {counts['eligible']} 只",
    })
    return scan_status()


def _needs_scan(now: datetime | None = None) -> bool:
    """收盘后扫一次即可；盘中不重扫，当天K线还在跳、信号会反复变化。"""
    state = _read_json(STATE_FILE, {})
    if not state.get("bar_date"):
        return True
    moment = now or datetime.now()
    if moment.weekday() >= 5:
        return False
    if moment.strftime("%H:%M") < CLOSED_BAR_CUTOFF:
        return False
    return not str(state.get("updated_at") or "").startswith(moment.strftime("%Y-%m-%d"))


def request_scan() -> None:
    """手动触发一次全市场扫描。"""
    _scan_requested.set()


def _worker() -> None:
    while True:
        try:
            if _scan_requested.is_set() or _needs_scan():
                _scan_requested.clear()
                scan_once()
        except Exception:
            _scan_meta.update({"running": False, "message": "扫描异常，稍后自动重试"})
        time.sleep(RESCAN_SECONDS)


def start_background() -> None:
    """启动后台全市场扫描线程；app.py 在服务启动时调用一次。"""
    threading.Thread(target=_worker, name="long-term-scan", daemon=True).start()


def scan_main_board(limit: int = 20, active: bool = True, market_score: float = 50.0) -> list[dict]:
    """返回底背离榜的展示行。

    扫描已经挪到后台线程做全市场覆盖，这里只负责读结果、排序和刷新现价，
    不再在页面请求里同步抓数据。
    """
    state = _read_json(STATE_FILE, {})
    candidates = list((state.get("results") or {}).values())
    if not candidates:
        cached = _read_json(RESULT_FILE, [])
        candidates = cached if isinstance(cached, list) else []
    if not candidates:
        return []
    _rank_candidates(candidates, market_score)
    if active:
        _refresh_display_quotes(candidates, limit)
    return _display_candidates(candidates, limit)


def scan_status() -> dict:
    state = _read_json(STATE_FILE, {})
    counts = state.get("counts") or {}
    results = state.get("results") or {}
    return {
        "scanned": state.get("scanned", 0),
        "coverage_count": state.get("coverage_count", state.get("scanned", 0)),
        "universe_size": state.get("universe_size", 0),
        "updated_at": state.get("updated_at", ""),
        "bar_date": state.get("bar_date", ""),
        "cycle_completed_at": state.get("cycle_completed_at", ""),
        "running": bool(_scan_meta.get("running")),
        "progress": int(_scan_meta.get("scanned", 0) or 0),
        "elapsed": float(state.get("elapsed", 0) or 0),
        "ok": int(state.get("ok", 0) or 0),
        "failed": int(state.get("failed", 0) or 0),
        "pool_size": len(results),
        "divergence_count": int(counts.get("divergence", 0) or 0),
        "fresh_count": int(counts.get("fresh", 0) or 0),
        "no_bearish_count": int(counts.get("no_bearish", 0) or 0),
        "in_band_count": int(counts.get("in_band", 0) or 0),
        "momentum_count": int(counts.get("momentum", 0) or 0),
        "eligible_count": int(counts.get("eligible", len(results)) or 0),
    }
