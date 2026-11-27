"""全市场「今日买点」扫描：每天把沪深主板全部股票扫一遍。

收盘后（15:05）后台线程一次性扫完全部主板股票，直接回答“今天有没有适合
买入的股票”。本版按【日线 MACD 底背离 + 底部三倍量点火】合并口径判定：

1. 形态：股价创阶段新低，但 DIF 未同步创新低（底部抬升/绿柱缩短）。
2. 点火：最近若干交易日内若出现低位三倍量强阳线，并突破前 20 日箱体，作为强共振优先。
3. 位置：DIF/DEA 均在零轴下（长期下跌低位区），且下跌周期充分。
4. 辅助：背离两个低点之间量能萎缩，当前量能健康；周线 MACD 低位震荡/企稳作为加分项。
5. 风控：剔除 ST/*ST、剔除近一年连续跌停、20 日均成交额 >= 5000 万元。
6. 输出：最符合条件的 5 只，并给出形态特征、支撑位/止损位、潜在风险点。

阈值都在本文件顶部常量里，改一个值即可调整。所有结论均为规则化研究提示，
不构成投资建议。
"""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

import swing_points as SP

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "data" / "daily_pick_state.json"
UNIVERSE_FILE = ROOT / "data" / "main_board_universe_cache.json"

WORKERS = 12                  # 全市场扫描并发；日线单请求下实测 100% 成功
MIN_BARS = 120                # 少于该数量视为数据不足，不参与判定
PIVOT_WINDOW = 2              # 局部高低点确认窗口
DIVERGENCE_WINDOW = 120       # 只在最近这段K线里找背离枢轴，避免翻出很早以前的老低点

DIVERGENCE_MIN_GAP = 5        # 两个低点至少间隔的交易日数
DIVERGENCE_MAX_AGE = 30       # 第二个低点距今天数上限
REQUIRE_MACD_ZERO_AXIS = True # 是否要求 DIF/DEA 均在零轴下

DIVERGENCE_VOLUME_SHRINK_MAX = 0.95  # 第二低点附近量 / 第一低点附近量，超过视为未明显缩量

MIN_VOLUME_RATIO = 0.6        # 当前K线量比下限（当日量 / 前 5 日均量）；点火后的缩量回踩也允许
MAX_VOLUME_RATIO = 6.0        # 当前K线量比上限，避免极端爆量冲高回落

MIN_AVG_AMOUNT_WAN = 5000.0     # 20 日均成交额下限（万元）
LIMIT_DOWN_PCT = -0.095         # 主板连续跌停判定阈值（ST 已在股票池排除）
MAX_CONSECUTIVE_LIMIT_DOWN = 1  # 近 250 日允许的最大连续跌停天数（>=2 即排除）
STOP_BUFFER_PCT = 5.0           # 止损位于底背离最低价下方 5%（落在 3%~5% 区间）
WEEKLY_BONUS_POINTS = 10.0      # 周线 MACD 低位震荡/企稳的共振加分
TRIPLE_VOLUME_LOOKBACK = 30     # 只接受最近 N 个交易日内的三倍量点火，太久的点火不再代表当下资金
TRIPLE_VOLUME_MA_PERIOD = 5
TRIPLE_VOLUME_MULTIPLE = 3.0
TRIPLE_MIN_GAIN_PCT = 3.0
TRIPLE_LOW_POSITION_MULTIPLE = 1.5
TRIPLE_REQUIRE_ABOVE_MA60 = False
TRIPLE_MAX_POSITION_PERCENTILE = 60.0
TRIPLE_VOLUME_BONUS = 18.0
BOX_LOOKBACK = 20               # 箱体上沿回看交易日数（不含突破日）
BOX_BREAKOUT_LOOKBACK = 30      # 在最近多少根K线内寻找箱体突破
BOX_PULLBACK_BONUS = 20.0       # 回踩企稳最优买点的排序加分
BOX_BREAKOUT_BONUS = 8.0        # 已突破箱体但尚未回踩企稳的排序加分

CLOSED_BAR_CUTOFF = "15:05"   # 交易日该时刻之后，当天K线视为已定型
RESCAN_SECONDS = 900          # 后台检查间隔（仅到点才真扫，盘中不重扫）
RETRY_ONCE = True             # 单只失败后重试一次

_state: dict = {
    "updated_at": "",
    "bar_date": "",
    "universe_size": 0,
    "scanned": 0,
    "ok": 0,
    "failed": 0,
    "picks": [],
    "funnel": {},
    "elapsed": 0.0,
    "running": False,
    "message": "尚未扫描",
    "last_close_attempt_date": "",
}
_lock = threading.Lock()
_scan_requested = threading.Event()


def _today_bar_closed(now: datetime | None = None) -> bool:
    """交易日收盘后当天K线才算定型；盘中和周末都不算。"""
    moment = now or datetime.now()
    if moment.weekday() >= 5:
        return False
    return moment.strftime("%H:%M") >= CLOSED_BAR_CUTOFF


def _closed_bars(code: str) -> list[tuple[str, float, float, float, float, float]]:
    """取已收盘日线，返回（日期、开、高、低、收、量）。

    swing_points._fetch 统一返回“日期、开、收、高、低、量”，这里换成更直观的列序；
    盘中最后一根是未收盘K线，直接剔除，收盘后才纳入判断。
    """
    today = datetime.now().strftime("%Y%m%d")
    bars: list[tuple[str, float, float, float, float, float]] = []
    for row in SP._fetch(code):
        if len(row) < 6:
            continue
        try:
            bars.append((str(row[0])[:10].replace("-", ""), float(row[1]), float(row[3]), float(row[4]), float(row[2]), float(row[5])))
        except (TypeError, ValueError):
            continue
    if bars and bars[-1][0] == today and not _today_bar_closed():
        bars = bars[:-1]
    return bars


def _series(bars: list[tuple]) -> dict:
    """把日线序列摊平成指标数组。

    EMA 以首值为种子递推，所以整条序列算出来的第 t 个值，和只用前 t+1 根K线
    算出来的结果完全一致——回测可以直接复用同一条序列，不必逐日重算。
    """
    closes = [b[4] for b in bars]
    ema12, ema26 = SP._ema(closes, 12), SP._ema(closes, 26)
    dif = [a - b for a, b in zip(ema12, ema26)]
    return {
        "dates": [b[0] for b in bars],
        "opens": [b[1] for b in bars],
        "highs": [b[2] for b in bars],
        "lows": [b[3] for b in bars],
        "closes": closes,
        "volumes": [b[5] for b in bars],
        "dif": dif,
        "dea": SP._ema(dif, 9),
    }


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _pivot_volume_shrink(series: dict, index: int, start: int, pivot_lows: list[int]) -> float | None:
    """返回底背离第二个低点附近量能相对第一个低点的比值；无法计算时返回 None。"""
    if len(pivot_lows) < 2:
        return None
    volumes = series["volumes"]
    first = start + pivot_lows[-2]
    second = start + pivot_lows[-1]

    def nearby_average(pos: int) -> float:
        left = max(0, pos - 8)
        right = min(index, pos + 1)
        return _mean(volumes[left:right + 1])

    first_volume = nearby_average(first)
    second_volume = nearby_average(second)
    if first_volume <= 0:
        return None
    return second_volume / first_volume


def _avg_amount_wan(series: dict, index: int, window: int = 20) -> float:
    """按 量(手) × 100 × 收盘价 估算近 window 个交易日平均成交额（万元）。"""
    closes, volumes = series["closes"], series["volumes"]
    start = max(0, index - window + 1)
    amounts = [volumes[i] * 100 * closes[i] / 10000 for i in range(start, index + 1)]
    return _mean(amounts)


def _position_percentile(closes: list[float], index: int, value: float | None = None, window: int = 250) -> float:
    """当前价在近 window 个收盘价中的分位，越低越接近底部区域。"""
    close = closes[index] if value is None else float(value)
    history = closes[max(0, index - window + 1):index + 1]
    if not history:
        return 100.0
    return sum(1 for item in history if item <= close) / len(history) * 100


def _recent_triple_volume(series: dict, index: int) -> dict | None:
    """寻找最近一次“底部三倍量 + 强阳 + 箱体突破”的点火K线。"""
    opens = series["opens"]
    highs = series["highs"]
    lows = series["lows"]
    closes = series["closes"]
    volumes = series["volumes"]
    dates = series["dates"]
    first = max(60, index - TRIPLE_VOLUME_LOOKBACK + 1)
    for cursor in range(index, first - 1, -1):
        if cursor < max(60, BOX_LOOKBACK, TRIPLE_VOLUME_MA_PERIOD) or closes[cursor - 1] <= 0:
            continue
        prior = volumes[cursor - TRIPLE_VOLUME_MA_PERIOD:cursor]
        average = _mean(prior)
        if average <= 0:
            continue
        volume_ratio = volumes[cursor] / average
        gain_pct = (closes[cursor] / closes[cursor - 1] - 1) * 100
        ma60 = _mean(closes[cursor - 59:cursor + 1])
        if volume_ratio < TRIPLE_VOLUME_MULTIPLE:
            continue
        if closes[cursor] <= opens[cursor] or gain_pct <= TRIPLE_MIN_GAIN_PCT:
            continue
        if closes[cursor] >= ma60 * TRIPLE_LOW_POSITION_MULTIPLE:
            continue
        if TRIPLE_REQUIRE_ABOVE_MA60 and closes[cursor] <= ma60:
            continue
        box_high = max(highs[cursor - BOX_LOOKBACK:cursor])
        box_low = min(lows[cursor - BOX_LOOKBACK:cursor])
        if box_high <= 0 or box_low <= 0 or closes[cursor] <= box_high:
            continue
        percentile = _position_percentile(closes, cursor, closes[cursor])
        if percentile > TRIPLE_MAX_POSITION_PERCENTILE:
            continue
        return {
            "triple_volume_date": dates[cursor],
            "triple_volume_age": index - cursor,
            "triple_volume_ratio": round(volume_ratio, 2),
            "triple_gain_pct": round(gain_pct, 2),
            "triple_close": round(closes[cursor], 2),
            "triple_high": round(highs[cursor], 2),
            "triple_low": round(lows[cursor], 2),
            "triple_box_high": round(box_high, 2),
            "triple_box_breakout_pct": round((closes[cursor] / box_high - 1) * 100, 1),
            "triple_position_250": round(percentile, 1),
        }
    return None


def _max_consecutive_limit_down(closes: list[float], index: int, lookback: int = 250) -> int:
    """返回近 lookback 个交易日内最大的连续跌停天数。"""
    start = max(1, index - lookback + 1)
    streak = 0
    max_streak = 0
    for i in range(start, index + 1):
        prev = closes[i - 1]
        if prev > 0 and closes[i] / prev - 1 <= LIMIT_DOWN_PCT:
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0
    return max_streak


def _weekly_low_ok(weekly: dict | None) -> bool:
    """周线 MACD 零轴下低位震荡或企稳：DIF/DEA<0，且柱线转正/金叉/周线底背离至少一项。"""
    if not weekly:
        return False
    dif = float(weekly.get("macd", 0) or 0)
    dea = float(weekly.get("macd_signal", 0) or 0)
    hist = float(weekly.get("macd_hist", 0) or 0)
    if dif >= 0 or dea >= 0:
        return False
    return bool(hist >= 0 or weekly.get("macd_golden_cross") or weekly.get("macd_bullish_divergence"))


def _daily_is_shrink(series: dict, cursor: int, period: int = 5) -> bool:
    """判断 cursor 当日是否缩量：当日量不超过前 period 日均量。"""
    volumes = series["volumes"]
    if cursor < period:
        return False
    prior = volumes[cursor - period:cursor]
    average = sum(prior) / period if prior else 0.0
    return average > 0 and volumes[cursor] <= average


def _daily_stabilized(series: dict, cursor: int) -> bool:
    """企稳口径：止跌 / 缩量 / 承接，满足两条以上算企稳。"""
    if cursor < 1:
        return False
    opens, highs, lows, closes = series["opens"], series["highs"], series["lows"], series["closes"]
    open_p, high, low, close = opens[cursor], highs[cursor], lows[cursor], closes[cursor]
    prev_close = closes[cursor - 1]
    stop_fall = True
    if cursor >= 3:
        recent_low = min(lows[cursor - 3:cursor])
        stop_fall = low >= recent_low
    stop_fall = bool(stop_fall) and close >= prev_close
    shrink = _daily_is_shrink(series, cursor)
    amplitude = high - low
    lower_shadow = min(open_p, close) - low
    support = (close > open_p) or (amplitude > 0 and lower_shadow >= amplitude / 3)
    return sum([bool(stop_fall), bool(shrink), bool(support)]) >= 2


def _box_pullback_state(series: dict, index: int) -> dict:
    """识别最近箱体突破及突破后的回踩企稳状态。"""
    closes, highs, lows = series["closes"], series["highs"], series["lows"]
    dates = series["dates"]
    breakout_idx = None
    box_high = 0.0
    earliest = max(BOX_LOOKBACK, index - BOX_BREAKOUT_LOOKBACK)
    for bar_index in range(index, earliest - 1, -1):
        if bar_index < BOX_LOOKBACK:
            break
        window = highs[bar_index - BOX_LOOKBACK:bar_index]
        if window and closes[bar_index] > max(window):
            breakout_idx = bar_index
            box_high = max(window)
            break
    if breakout_idx is None:
        return {"box_state": "未突破", "box_ok": False, "box_high": 0.0,
                "box_breakout_date": "", "box_pullback_date": "", "box_support": 0.0}
    breakout_low = lows[breakout_idx]
    support = max(box_high, breakout_low)
    for cursor in range(breakout_idx + 1, index):
        if closes[cursor] >= closes[cursor - 1]:
            continue
        if lows[cursor] <= support:
            continue
        if not _daily_is_shrink(series, cursor):
            continue
        next_cursor = cursor + 1
        if next_cursor > index:
            break
        if _daily_stabilized(series, next_cursor) and lows[next_cursor] > support:
            return {"box_state": "回踩企稳", "box_ok": True, "box_high": round(box_high, 2),
                    "box_breakout_date": dates[breakout_idx], "box_pullback_date": dates[next_cursor],
                    "box_support": round(support, 2)}
    return {"box_state": "箱体突破", "box_ok": True, "box_high": round(box_high, 2),
            "box_breakout_date": dates[breakout_idx], "box_pullback_date": "",
            "box_support": round(support, 2)}


def _buy_score(age: int, gap: int, shrink_ratio: float, volume_ratio: float, percentile: float) -> float:
    """买入优先排序分：只做同档内排序，不代表上涨概率。"""
    score = max(0.0, 20.0 - age * 0.5)                       # 新鲜度：第二个低点距今越近越好
    score += min(15.0, max(0.0, gap) * 0.5)                  # 背离结构：两个低点跨度越充分越稳
    score += max(0.0, (1.0 - shrink_ratio) * 30.0)           # 缩量越明显越好
    score += max(0.0, 15.0 - abs(volume_ratio - 1.5) * 10.0) # 量能：温和放量 1.5 倍附近最好
    score += max(0.0, 15.0 - percentile * 0.15)              # 低位程度：250 日分位越低越好
    return round(max(0.0, min(100.0, score)), 1)


def signal_at(series: dict, index: int, funnel: dict | None = None) -> dict | None:
    """在第 index 根已收盘K线上做买入判定；不满足返回 None。

    funnel 传入时逐级累加计数，用来在页面上还原“全市场 → 最终入选”的漏斗。
    回测可以直接传同一条 series 和历史下标，复用同一套口径。
    """
    def bump(key: str) -> None:
        if funnel is not None:
            funnel[key] = funnel.get(key, 0) + 1

    if index < MIN_BARS - 1:
        return None
    closes, volumes = series["closes"], series["volumes"]
    close = closes[index]
    if close <= 0:
        return None

    start = max(0, index - DIVERGENCE_WINDOW + 1)
    window_closes = closes[start:index + 1]
    window_dif = series["dif"][start:index + 1]
    detail = SP._divergence_detail(window_closes, window_dif, PIVOT_WINDOW)
    if not detail["bullish"]:
        return None
    bump("divergence")

    gap, age = int(detail["bullish_gap"]), int(detail["bullish_age"])
    if gap < DIVERGENCE_MIN_GAP or age > DIVERGENCE_MAX_AGE:
        return None
    bump("fresh")

    dif, dea = series["dif"][index], series["dea"][index]
    if REQUIRE_MACD_ZERO_AXIS and (dif >= 0 or dea >= 0):
        return None
    bump("zero_axis")

    pivot_lows, _ = SP._divergence_pivots(window_closes, PIVOT_WINDOW)
    shrink_ratio = _pivot_volume_shrink(series, index, start, pivot_lows)
    if shrink_ratio is None or shrink_ratio > DIVERGENCE_VOLUME_SHRINK_MAX:
        return None
    bump("volume_shrink")

    prev_volumes = volumes[max(0, index - 5):index]
    volume_ratio = volumes[index] / _mean(prev_volumes) if _mean(prev_volumes) > 0 else 0.0
    if volume_ratio < MIN_VOLUME_RATIO or volume_ratio > MAX_VOLUME_RATIO:
        return None
    bump("volume_expand")

    triple = _recent_triple_volume(series, index)
    if triple:
        bump("triple_volume")

    if _avg_amount_wan(series, index) < MIN_AVG_AMOUNT_WAN:
        return None
    bump("liquidity")

    if _max_consecutive_limit_down(closes, index) > MAX_CONSECUTIVE_LIMIT_DOWN:
        return None
    bump("risk_pass")

    percentile = _position_percentile(closes, index, close)
    divergence_low = window_closes[pivot_lows[-1]] if pivot_lows else close
    support = divergence_low
    stop = support * (1 - STOP_BUFFER_PCT / 100)
    prev_close = closes[index - 1] if index >= 1 else close
    risk_flags = []
    if detail["bearish"]:
        risk_flags.append("同时存在顶背离，防二次回落")
    if volume_ratio > 2.0:
        risk_flags.append("当前放量偏大，防冲高回落")
    if triple and int(triple.get("triple_volume_age", 0) or 0) > 3:
        risk_flags.append("三倍量点火已过3日，注意资金持续性")
    if percentile > 60:
        risk_flags.append("250日分位偏高，非绝对低位")
    if gap < 8:
        risk_flags.append("背离结构偏短")
    box_info = _box_pullback_state(series, index)
    box_state = str(box_info.get("box_state", "未突破"))
    if box_state == "未突破":
        return None
    box_bonus = BOX_PULLBACK_BONUS if box_state == "回踩企稳" else BOX_BREAKOUT_BONUS
    triple_age = int((triple or {}).get("triple_volume_age", 0) or 0)
    triple_ratio = float((triple or {}).get("triple_volume_ratio", 0) or 0)
    triple_bonus = 0.0
    if triple:
        triple_bonus = max(0.0, TRIPLE_VOLUME_BONUS - triple_age * 2.0) + min(6.0, max(0.0, triple_ratio - 3.0) * 2.0)
    buy_score = round(max(0.0, min(100.0, _buy_score(age, gap, shrink_ratio, volume_ratio, percentile) + box_bonus + triple_bonus)), 1)
    return {
        "bar_date": series["dates"][index],
        "close": round(close, 2),
        "gain_pct": round((close / prev_close - 1) * 100 if prev_close > 0 else 0.0, 2),
        "dif": round(dif, 4),
        "dea": round(dea, 4),
        "divergence_gap": gap,
        "divergence_age": age,
        "divergence_low": round(divergence_low, 2),
        "support": round(support, 2),
        "stop": round(stop, 2),
        "volume_ratio": round(volume_ratio, 2),
        "volume_shrink_ratio": round(shrink_ratio, 2),
        "position_250": round(percentile, 1),
        "ma20": round(_mean(closes[max(0, index - 19):index + 1]), 2),
        "ma60": round(_mean(closes[max(0, index - 59):index + 1]), 2),
        "box_state": box_state,
        "box_ok": bool(box_info.get("box_ok")),
        "box_high": float(box_info.get("box_high", 0) or 0),
        "box_support": float(box_info.get("box_support", 0) or 0),
        "box_breakout_date": str(box_info.get("box_breakout_date", "")),
        "box_pullback_date": str(box_info.get("box_pullback_date", "")),
        "triple_volume_confirmed": bool(triple),
        **(triple or {}),
        "risk_flags": risk_flags,
        "buy_score": buy_score,
    }


def analyze(code: str, name: str = "", price: float = 0.0) -> tuple[dict | None, dict]:
    """扫描单只股票，返回（买点或 None、漏斗计数）。"""
    funnel: dict = {}
    bars = _closed_bars(code)
    if len(bars) < MIN_BARS and RETRY_ONCE:
        time.sleep(0.4)
        bars = _closed_bars(code)
    if len(bars) < MIN_BARS:
        return None, {"failed": 1}
    series = _series(bars)
    signal = signal_at(series, len(bars) - 1, funnel)
    funnel["ok"] = 1
    funnel["bar_date"] = series["dates"][-1]
    if not signal:
        return None, funnel
    weekly_ok = False
    weekly = SP._weekly_stage(code)
    if _weekly_low_ok(weekly):
        weekly_ok = True
        funnel["weekly_low"] = 1
    else:
        funnel["weekly_low"] = 0
    signal["weekly_low_ok"] = weekly_ok
    signal["buy_score"] = round(min(100.0, float(signal.get("buy_score", 0) or 0) + (WEEKLY_BONUS_POINTS if weekly_ok else 0.0)), 1)
    risk_flags = list(signal.get("risk_flags", []) or [])
    if not weekly_ok:
        risk_flags.append("周线MACD未共振")
    signal["risk_flags"] = risk_flags
    signal["risk_note"] = "；".join(risk_flags) if risk_flags else "暂无显著风险"
    return {"code": code, "name": name, "price": round(float(price or signal["close"]), 2), **signal}, funnel


def _universe() -> list[dict]:
    try:
        rows = json.loads(UNIVERSE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [
        item for item in rows
        if isinstance(item, dict)
        and item.get("code")
        and not any(tag in str(item.get("name", "")).upper() for tag in ("ST", "退", "停"))
    ]


def scan_once(save: bool = True) -> dict:
    """把主板股票池完整扫一遍，结果写进状态文件。"""
    universe = _universe()
    started = time.time()
    picks: list[dict] = []
    funnel = {
        "scanned": 0, "divergence": 0, "fresh": 0,
        "zero_axis": 0, "volume_shrink": 0, "volume_expand": 0,
        "triple_volume": 0, "liquidity": 0, "risk_pass": 0,
        "weekly_low": 0,
    }
    ok = failed = 0
    bar_date = ""
    with _lock:
        _state.update({"universe_size": len(universe), "scanned": 0, "running": True, "message": "全市场扫描进行中"})
    if not universe:
        with _lock:
            _state.update({"running": False, "message": "股票池缓存缺失，等下一轮重试"})
        return pick_status()
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {
            pool.submit(analyze, item.get("code", ""), item.get("name", ""), item.get("price", 0.0)): item
            for item in universe
        }
        for count, future in enumerate(as_completed(futures), start=1):
            try:
                pick, counters = future.result()
            except Exception:
                pick, counters = None, {"failed": 1}
            funnel["scanned"] += 1
            for key, value in counters.items():
                if key == "bar_date":
                    bar_date = max(bar_date, str(value))
                elif key == "ok":
                    ok += 1
                elif key == "failed":
                    failed += 1
                else:
                    funnel[key] = funnel.get(key, 0) + value
            if pick:
                picks.append(pick)
            if count % 300 == 0:
                with _lock:
                    _state["scanned"] = count
    picks.sort(key=lambda item: float(item.get("buy_score", 0) or 0), reverse=True)
    elapsed = round(time.time() - started, 1)
    with _lock:
        _state.update({
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "bar_date": bar_date or _state.get("bar_date", ""),
            "scanned": funnel["scanned"],
            "ok": ok,
            "failed": failed,
            "picks": picks,
            "funnel": funnel,
            "elapsed": elapsed,
            "running": False,
            "message": f"全市场 {funnel['scanned']} 只扫描完成，用时 {elapsed} 秒，今日买点 {len(picks)} 只",
        })
        if datetime.now().strftime("%H:%M") >= CLOSED_BAR_CUTOFF:
            _state["last_close_attempt_date"] = datetime.now().strftime("%Y-%m-%d")
        if save:
            _save_state()
    return pick_status()


def _save_state() -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(_state, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _load_state() -> None:
    try:
        payload = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(payload, dict):
        with _lock:
            _state.update({key: payload.get(key, _state[key]) for key in list(_state)})


def _needs_scan(now: datetime | None = None) -> bool:
    """判断现在要不要重扫全市场。

    盘中不重扫：当天K线还在跳，扫出来的买点会反复变化，对数据源也不友好。
    收盘后（15:05）扫一次即可，之后整个交易日不再重复。

    判定依据是「已经拿到的K线日期（bar_date）」而不是上次扫描时间：
    只要 bar_date 还不是今天，收盘后就该补扫一次。这样盘中手动触发过扫描、
    或状态文件被重建，都不会顶掉当天收盘后的那次重扫。
    节假日等拿不到当天K线的情况，用 last_close_attempt_date 记录当天已尝试过，
    避免后台线程每 900 秒空转重扫。
    """
    moment = now or datetime.now()
    if not _state.get("bar_date"):
        return True
    if moment.weekday() >= 5:
        return False
    if moment.strftime("%H:%M") < CLOSED_BAR_CUTOFF:
        return False
    if str(_state.get("bar_date") or "") == moment.strftime("%Y%m%d"):
        return False
    return str(_state.get("last_close_attempt_date") or "") != moment.strftime("%Y-%m-%d")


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
            with _lock:
                _state.update({"running": False, "message": "扫描异常，稍后自动重试"})
        time.sleep(RESCAN_SECONDS)


def start_background() -> None:
    """启动后台扫描线程；app.py 在服务启动时调用一次。"""
    _load_state()
    threading.Thread(target=_worker, name="daily-pick-scan", daemon=True).start()


_last_quote_refresh = 0.0


def refresh_quotes(limit: int = 20, min_interval: float = 30.0) -> None:
    """用实时报价刷新入选股票的现价；页面每次刷新都会调用，这里做节流。"""
    global _last_quote_refresh
    if time.time() - _last_quote_refresh < min_interval:
        return
    try:
        from live_quotes import fetch_realtime_quotes
    except Exception:
        return
    with _lock:
        display = _state.get("picks", [])[:limit]
        if not display:
            return
    quotes = fetch_realtime_quotes([item.get("code", "") for item in display])
    if not quotes:
        return
    for item in display:
        quote = quotes.get(item.get("code", ""))
        if not quote or not quote.get("price"):
            continue
        item["price"] = quote["price"]
        item["change_pct"] = quote.get("change_pct", 0)
        item["quote_updated_at"] = quote.get("updated_at", "")
    _last_quote_refresh = time.time()
    with _lock:
        _save_state()


def top_picks(limit: int = 10) -> list[dict]:
    with _lock:
        return [dict(item) for item in _state.get("picks", [])[:limit]]


def pick_status() -> dict:
    with _lock:
        state = {key: value for key, value in _state.items()}
    return {
        "updated_at": state.get("updated_at", ""),
        "bar_date": state.get("bar_date", ""),
        "universe_size": int(state.get("universe_size", 0) or 0),
        "scanned": int(state.get("scanned", 0) or 0),
        "ok": int(state.get("ok", 0) or 0),
        "failed": int(state.get("failed", 0) or 0),
        "pick_count": len(state.get("picks", []) or []),
        "funnel": dict(state.get("funnel", {}) or {}),
        "elapsed": float(state.get("elapsed", 0) or 0),
        "running": bool(state.get("running", False)),
        "message": str(state.get("message", "")),
    }
