"""三倍量点火选股扫描器（统一启动标准 + 左右侧买点跟踪）。

原始公式：

    N := 5;
    三倍量条件: VOL >= MA(VOL, N) * 3;
    底部位置:   C > O AND (C - REF(C, 1)) / REF(C, 1) * 100 > 3;
    非高位过滤: C < MA(C, 60) * 1.8 且近 250 日收盘分位 <= 75;
    XG: 三倍量条件 AND 强阳线 AND 突破箱体 AND 非高位过滤;

在本模块中额外跟踪信号出现之后的交易计划：

- 左侧买点：信号日之后回调、且收盘价不破三倍量当日最低价，可视为回调上车点；
- 右侧买点：收盘后突破三倍量当日最高价，或突破日之后的回踩不破突破日最低价；
- 动态止损：从信号日起，取成交量最大的阳线的最低价，随新的更大量阳线单向上移。

只读取公开日线并且只使用已收盘K线，所以当日信号要等到收盘之后才会进入榜单；
扫描方式与长线选股一致，按批次轮换覆盖沪深主板股票池，结果写入本地缓存。
"""

from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from capital_rank import fetch_stock_fund_flow
from live_quotes import fetch_realtime_quotes
from long_term_scan import _load_universe
import swing_points as SP
from swing_points import _fetch

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "data" / "bottom_volume_scan_state.json"
RESULT_FILE = ROOT / "data" / "bottom_volume_signals_cache.json"

VOLUME_MA_PERIOD = 5         # N：成交量均线周期
VOLUME_MULTIPLE = 3.0        # 当日成交量 >= N 日均量的倍数
MIN_GAIN_PCT = 3.0           # 信号日涨幅下限（%）
LOW_POSITION_MULTIPLE = 1.8  # 非高位过滤：C < MA(C, 60) * 1.8
REQUIRE_ABOVE_MA60 = False   # 不再要求站上 MA60，允许刚启动的右侧票进入
SIGNAL_LOOKBACK = 30         # 只保留最近 30 个已收盘交易日内的信号
BOX_LOOKBACK = 20            # 箱体上沿/下沿的回看交易日数（不含信号日）
REQUIRE_BOX_BREAKOUT = True  # 信号日收盘价必须突破前 BOX_LOOKBACK 日箱体上沿
BOX_WIDTH_MAX_PCT = 25.0     # 理想箱体宽度上限，仅作为排序质量分，不作为硬过滤
MAX_SIGNAL_AGE = 8           # 推荐榜只保留 T+N 且 N <= 该值的新鲜信号
BUY_PRIORITY_FIRST = True    # True：榜单按“买入优先”排序，已出现买点的信号排在仅等待买点的信号之前
STATE_PRIORITY = {"pullback": 3.0, "right": 2.8, "left": 2.0, "wait": 1.0, "broken": 0.0}  # 买点状态的排序档位
EXCLUDE_BROKEN = True       # True：已破位（跌破止损）的信号视为失效，不进榜单，只留在扫描状态里备查
MAX_POSITION_PERCENTILE = 75.0  # 仅过滤高位放量：近 250 日收盘分位不得高于此值
MACD_LOOKBACK = 120
MACD_PIVOT_WINDOW = 2
MACD_BONUS = 15.0              # 底背离/动能修复只加分，不做硬过滤
CHASE_GAP_PCT = 15.0        # 现价高出有效止损超过该比例，视为已远离买点（追高）
FAR_GAP_PCT = 25.0          # 追高幅度超过该比例，降权更多
TIGHT_STOP_GAP_PCT = 1.5    # 现价距有效止损不足该比例，容易被扫损
ENTRY_READY_GAP_MAX = 10.0  # 现价高出有效止损超过该比例，视为已经走高，建议等回踩而不是直接追
ENTRY_HOT_CHANGE_PCT = 7.0  # 当日实时涨幅超过该比例视为当天冲高，追进去容易被次日回踩洗掉
FLOW_BONUS_MAIN = 2.0       # 当日主力净流入的次级排序分（只在其余条件打平时才参与比较）
FLOW_BONUS_FIVE = 1.0       # 近 5 日主力净流入的次级排序分
_DISPLAY_FACTOR = 3         # 展示前多刷新几行：盘中跌破止损的标的不再占用推荐名额
CLOSED_BAR_CUTOFF = "15:05"  # 交易日该时刻之后，当天K线视为已收盘，可参与信号判断

_BATCH_SIZE = 150
_CACHE_SECONDS = 300
_COLD_RETRY_SECONDS = 600
_STALE_SECONDS = 96 * 3600
_QUOTE_REFRESH_SECONDS = 30
FLOW_RETRY_SECONDS = 120   # 资金取数失败后隔多久重试，避免一次失败把这列钉死 5 分钟

_last_scan: tuple[float, list[dict]] | None = None
_last_quote_refresh = 0.0
_cold_attempt_at = 0.0
_last_live_broken = 0  # 最近一次展示中被实时价跌破止损、临时移出推荐位的标的数
_last_tier_counts = {3: 0, 2: 0, 1: 0, 0: 0}  # 推荐位附近各层标的数：可入场 / 等回踩企稳 / 等买点 / 已失效


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return default


def _write_json(path: Path, payload) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _today_bar_closed(now: datetime | None = None) -> bool:
    """交易日收盘后当天K线才算走完；盘中和周末都不算。

    盘中最后一根日线仍在跳动，用它判断信号会反复变化；收盘（默认 15:05）之后
    当天K线已经定型，纳入判断才能让“今天的信号”当天出现在榜单里。
    """
    moment = now or datetime.now()
    if moment.weekday() >= 5:
        return False
    return moment.strftime("%H:%M") >= CLOSED_BAR_CUTOFF


def _closed_bars(code: str) -> list[tuple[str, float, float, float, float, float]]:
    """取已收盘日线，返回（日期、开、高、低、收、量）。

    swing_points._fetch 统一返回“日期、开、收、高、低、量”，这里换成更直观的列序。
    盘中最后一根是未收盘K线，直接剔除；收盘后当天K线已经定型，纳入判断，
    这样收盘后当天的信号当天就能出现在榜单里。
    """
    today = datetime.now().strftime("%Y%m%d")
    bars: list[tuple[str, float, float, float, float, float]] = []
    for row in _fetch(code):
        if len(row) < 6:
            continue
        try:
            bars.append((str(row[0])[:10].replace("-", ""), float(row[1]), float(row[3]), float(row[4]), float(row[2]), float(row[5])))
        except (TypeError, ValueError):
            continue
    if bars and bars[-1][0] == today and not _today_bar_closed():
        bars = bars[:-1]
    return bars


def _find_signal(bars: list[tuple]) -> tuple[int, float, float, float, float, float, float] | None:
    """在回看窗口内寻找最近一次“三倍量强阳突破箱体”信号。

    返回：(下标、MA60、前N日均量、箱体上沿、箱体下沿、箱体宽度%、突破上沿%)。
    找不到满足条件的信号时返回 None。
    """
    opens = [b[1] for b in bars]
    highs = [b[2] for b in bars]
    lows = [b[3] for b in bars]
    closes = [b[4] for b in bars]
    volumes = [b[5] for b in bars]
    first = max(60, len(bars) - 1 - SIGNAL_LOOKBACK)
    for index in range(len(bars) - 1, first - 1, -1):
        window = closes[index - 59:index + 1]
        prior = volumes[index - VOLUME_MA_PERIOD:index]
        if len(window) < 60 or len(prior) < VOLUME_MA_PERIOD or closes[index - 1] <= 0 or index < BOX_LOOKBACK:
            continue
        ma60 = sum(window) / len(window)
        average = sum(prior) / len(prior)
        if average <= 0:
            continue
        gain = (closes[index] / closes[index - 1] - 1) * 100
        if volumes[index] < average * VOLUME_MULTIPLE:
            continue
        if closes[index] <= opens[index] or gain <= MIN_GAIN_PCT:
            continue
        if closes[index] >= ma60 * LOW_POSITION_MULTIPLE:
            continue
        if REQUIRE_ABOVE_MA60 and closes[index] <= ma60:
            continue
        # 箱体：只看信号日之前的 BOX_LOOKBACK 根K线，用最高/最低价界定平台。
        box_high = max(highs[index - BOX_LOOKBACK:index])
        box_low = min(lows[index - BOX_LOOKBACK:index])
        if box_high <= 0 or box_low <= 0:
            continue
        box_width_pct = (box_high / box_low - 1) * 100
        breakout_pct = (closes[index] / box_high - 1) * 100
        if REQUIRE_BOX_BREAKOUT and closes[index] <= box_high:
            continue
        # 非高位过滤：不要求绝对底部，但高位三倍量更容易是派发，先挡在榜外。
        window = closes[max(0, index - 249):index + 1]
        percentile = sum(1 for value in window if value < closes[index]) / len(window) * 100
        if percentile > MAX_POSITION_PERCENTILE:
            continue
        return index, ma60, average, box_high, box_low, box_width_pct, breakout_pct
    return None


def _entry_note(gap_pct: float) -> str:
    """现价相对有效止损的距离提示：已跌破＝破位，太远＝已追高，太近＝容易被扫损。"""
    if gap_pct <= 0:
        return "已破止损"
    if gap_pct > CHASE_GAP_PCT:
        return "已远离买点"
    if gap_pct < TIGHT_STOP_GAP_PCT:
        return "贴近止损"
    return ""


def _entry_gap_pct(item: dict) -> float | None:
    """现价距有效止损的百分比；取不到价格或止损时返回 None，表示不参与降权。"""
    # 优先用展示中的实时价算出的距离；没有实时数据时退回已收盘K线的距离。
    for key in ("price_vs_stop_pct", "entry_gap_pct"):
        raw = item.get(key)
        if raw is None:
            continue
        try:
            return float(raw)
        except (TypeError, ValueError):
            continue
    stop = float(item.get("stop", 0) or 0)
    price = float(item.get("price", item.get("latest_close", 0)) or 0)
    if stop <= 0 or price <= 0:
        return None
    return (price / stop - 1) * 100


def _is_shrink(bars: list[tuple], cursor: int, period: int = VOLUME_MA_PERIOD) -> bool:
    """判断 cursor 当日是否缩量：当日量不超过前 period 日均量。"""
    if cursor < period:
        return False
    prior = [float(bars[i][5]) for i in range(cursor - period, cursor)]
    average = sum(prior) / period if prior else 0.0
    return average > 0 and float(bars[cursor][5]) <= average


def _stabilized(bars: list[tuple], cursor: int) -> bool:
    """企稳口径：止跌 / 缩量 / 承接，满足两条以上算企稳。"""
    if cursor < 1:
        return False
    open_p, high, low, close, _volume = bars[cursor][1], bars[cursor][2], bars[cursor][3], bars[cursor][4], bars[cursor][5]
    prev_close = bars[cursor - 1][4]
    stop_fall = True
    if cursor >= 3:
        recent_low = min(float(bars[i][3]) for i in range(cursor - 3, cursor))
        stop_fall = low >= recent_low
    stop_fall = bool(stop_fall) and close >= prev_close
    shrink = _is_shrink(bars, cursor, VOLUME_MA_PERIOD)
    amplitude = high - low
    lower_shadow = min(open_p, close) - low
    support = (close > open_p) or (amplitude > 0 and lower_shadow >= amplitude / 3)
    return sum([bool(stop_fall), bool(shrink), bool(support)]) >= 2


def pullback_confirmation(bars, index, box_high, signal_low, signal_high):
    """Walk forward using only support levels known by each pullback day."""
    breakout_low = signal_low
    breakout_seen = False
    for cursor in range(index + 1, len(bars)):
        if cursor + 1 < len(bars):
            support = max(box_high, breakout_low)
            today, previous, following = bars[cursor], bars[cursor-1], bars[cursor+1]
            if (today[4] < previous[4] and today[3] >= support
                    and _is_shrink(bars, cursor) and following[3] >= support
                    and _stabilized(bars, cursor+1)):
                return True, following[0], support, today[0]
        # A later breakout low cannot be applied retrospectively to an earlier pullback.
        if not breakout_seen and bars[cursor][2] > signal_high:
            breakout_low = bars[cursor][3]
            breakout_seen = True
    return False, '', 0.0, ''


def _macd_context(closes: list[float], index: int) -> dict:
    """MACD 只做节奏加分：底背离/金叉/柱体修复会提高排序，不做硬过滤。"""
    if index < 35:
        return {
            "macd_available": False,
            "macd_bonus": 0.0,
            "macd_note": "MACD数据不足",
        }
    ema12, ema26 = SP._ema(closes[:index + 1], 12), SP._ema(closes[:index + 1], 26)
    dif_series = [a - b for a, b in zip(ema12, ema26)]
    dea_series = SP._ema(dif_series, 9)
    dif, dea = dif_series[index], dea_series[index]
    hist = dif - dea
    prev_dif = dif_series[index - 1] if index >= 1 else dif
    prev_dea = dea_series[index - 1] if index >= 1 else dea
    prev_hist = prev_dif - prev_dea
    golden = prev_dif <= prev_dea and dif > dea
    rising = hist > prev_hist
    start = max(0, index - MACD_LOOKBACK + 1)
    detail = SP._divergence_detail(closes[start:index + 1], dif_series[start:index + 1], MACD_PIVOT_WINDOW)
    bullish_div = bool(detail.get("bullish"))
    bonus = 0.0
    notes = []
    if bullish_div:
        bonus += MACD_BONUS
        notes.append(f"底背离 间隔{int(detail.get('bullish_gap', 0) or 0)}日")
    if golden:
        bonus += 8.0
        notes.append("MACD金叉")
    if rising:
        bonus += 5.0
        notes.append("柱体修复")
    if dif > dea:
        bonus += 4.0
        notes.append("DIF在DEA上方")
    if dif >= 0 and dea >= 0:
        bonus += 4.0
        notes.append("零轴上方")
    elif dif < 0 and rising:
        notes.append("零轴下修复")
    return {
        "macd_available": True,
        "macd_dif": round(dif, 4),
        "macd_dea": round(dea, 4),
        "macd_hist": round(hist, 4),
        "macd_hist_prev": round(prev_hist, 4),
        "macd_golden_cross": golden,
        "macd_hist_rising": rising,
        "macd_bullish_divergence": bullish_div,
        "macd_bullish_divergence_gap": int(detail.get("bullish_gap", 0) or 0) if bullish_div else 0,
        "macd_bullish_divergence_age": int(detail.get("bullish_age", 0) or 0) if bullish_div else 0,
        "macd_bonus": round(min(25.0, bonus), 1),
        "macd_note": "、".join(notes) if notes else "MACD未共振",
    }


def _entry_penalty(gap_pct: float | None) -> float:
    """同档内的降权分：远离买点的追高信号扣得多，贴近止损的扣得少。"""
    if gap_pct is None:
        return 0.0
    if gap_pct > FAR_GAP_PCT:
        return 20.0
    if gap_pct > CHASE_GAP_PCT:
        return 10.0
    if gap_pct < TIGHT_STOP_GAP_PCT:
        return 5.0
    return 0.0


def _live_change_pct(item: dict) -> float | None:
    """今日涨跌幅：交易时段用实时快照，非交易时段退回最近一根已收盘K线。"""
    for key in ("change_pct", "latest_gain_pct"):
        raw = item.get(key)
        if raw is None:
            continue
        try:
            return float(raw)
        except (TypeError, ValueError):
            continue
    return None


def _flow_bonus(item: dict) -> float:
    """资金确认加分：当日与近 5 日主力净流入同时为正的信号优先展示。"""
    if not item.get("flow_available"):
        return 0.0
    bonus = 0.0
    if float(item.get("main_net_inflow", 0) or 0) > 0:
        bonus += FLOW_BONUS_MAIN
    if float(item.get("five_day_main_net", 0) or 0) > 0:
        bonus += FLOW_BONUS_FIVE
    return bonus


def entry_advice(item: dict) -> dict:
    """把「信号 + 买点 + 现价」翻译成一条可以照着执行的今日动作。

    分层（tier 越大越优先，榜单与“今日结论”都用它）：
      3 可入场  买点已成立、现价距止损在合理区间、今天没有冲高，可以按现价参考入场；
      2 等回踩  买点成立但已经走高（当天冲高或距止损过远），等回踩买点附近再动手；
      2 等企稳  买点成立但现价贴着止损，容易被扫损，等收盘企稳不破止损再看；
      1 等买点  信号成立但买点还没触发，等突破或回调；
      0 已失效  现价（含盘中实时价）已经跌破有效止损，本轮作废，不再占用推荐位。
    """
    stop = float(item.get("stop", 0) or 0)
    price = float(item.get("price", item.get("latest_close", 0)) or 0)
    gap = _entry_gap_pct(item)
    signal_low = float(item.get("signal_low", 0) or 0)
    signal_high = float(item.get("signal_high", 0) or 0)
    tone = str(item.get("tone", ""))
    if tone == "right":
        trigger = signal_high
    elif tone == "pullback":
        trigger = float(item.get("pullback_support", signal_low) or 0) or signal_low
    else:
        trigger = signal_low
    if stop <= 0 or price <= 0 or gap is None:
        return {
            "label": "待确认",
            "tier": 1,
            "text": "数据不足，等收盘后再看",
            "detail": "缺少现价或有效止损，暂时无法判断可入场位置。",
        }
    if gap <= 0:
        return {
            "label": "已失效",
            "tier": 0,
            "text": f"已跌破止损 {stop:.2f}，本轮作废",
            "detail": (
                f"现价 {price:.2f} 低于有效止损 {stop:.2f}（{gap:+.2f}%），按计划不该再买；"
                f"要重新站上止损并走强，才值得重新评估。"
            ),
        }
    if tone == "wait":
        return {
            "label": "等买点",
            "tier": 1,
            "text": f"等突破 {signal_high:.2f} 或回调不破 {signal_low:.2f}",
            "detail": (
                f"信号日之后还没出现买点：右侧要收盘突破 {signal_high:.2f}，"
                f"左侧要回调不破 {signal_low:.2f}，两条满足一条再考虑。"
            ),
        }
    if gap < TIGHT_STOP_GAP_PCT:
        return {
            "label": "等企稳",
            "tier": 2,
            "text": f"贴止损，等企稳站上 {stop:.2f} 再看",
            "detail": (
                f"买点已成立，但现价 {price:.2f} 距止损 {stop:.2f} 只有 {gap:+.2f}%，"
                f"任何一次正常回踩都可能被扫损；等收盘不破止损、重新走强再动手更稳。"
            ),
        }
    change = _live_change_pct(item)
    if change is not None and change >= ENTRY_HOT_CHANGE_PCT:
        return {
            "label": "等回踩",
            "tier": 2,
            "text": f"今日 {change:+.1f}% 冲高不追，等回踩 {trigger:.2f}",
            "detail": (
                f"买点已成立，但今天已经涨了 {change:+.1f}%，追进去等于把止损拉得很远；"
                f"等回踩买点 {trigger:.2f} 附近再看。"
            ),
        }
    if gap > ENTRY_READY_GAP_MAX:
        return {
            "label": "等回踩",
            "tier": 2,
            "text": f"已走高 {gap:+.1f}%，等回踩 {trigger:.2f}",
            "detail": (
                f"现价 {price:.2f} 高出止损 {stop:.2f} 已达 {gap:+.1f}%，买点已经走远；"
                f"等回踩 {trigger:.2f} 附近、止损风险重新变小时再上车。"
            ),
        }
    risk = (stop / price - 1) * 100
    return {
        "label": "可入场",
        "tier": 3,
        "text": f"现价可入场，止损 {stop:.2f}（风险 {risk:.1f}%）",
        "detail": (
            f"买点已成立，现价 {price:.2f} 距有效止损 {stop:.2f} 为 {gap:+.2f}%，"
            f"止损空间属于可接受区间：可按现价参考入场，收盘跌破 {stop:.2f} 离场。"
        ),
    }


def analyze(code: str, name: str = "", bars=None, volume_average=None) -> dict | None:
    """识别一只股票的底部三倍量信号并跟踪其买点与止损状态。"""
    bars = _closed_bars(code) if bars is None else bars
    if len(bars) < 70:
        return None
    if volume_average is not None:
        # Use same-session volume only for the current candidate, preserving real bars.
        adjusted = list(bars)
        for i in range(len(bars)-6, len(bars)-1):
            adjusted[i] = (*bars[i][:5], volume_average)
        found = _find_signal(adjusted)
        if not found or found[0] != len(bars)-1:
            return None
    else:
        found = _find_signal(bars)
    if not found:
        return None
    index, ma60, average, box_high, box_low, box_width_pct, box_breakout_pct = found
    dates = [b[0] for b in bars]
    opens = [b[1] for b in bars]
    highs = [b[2] for b in bars]
    lows = [b[3] for b in bars]
    closes = [b[4] for b in bars]
    volumes = [b[5] for b in bars]

    signal_low, signal_high, signal_close, signal_volume = lows[index], highs[index], closes[index], volumes[index]
    stop, stop_date, stop_basis = signal_low, dates[index], "三倍量当日最低价"
    heaviest = signal_volume
    left_triggered, left_date = False, ""
    right_triggered, right_date, right_stop = False, "", 0.0
    broken, broken_date = False, ""
    pullback_triggered, pullback_date, pullback_support = False, "", 0.0
    for cursor in range(index + 1, len(bars)):
        # 动态止损：新的更大量阳线出现时上移，只上移不下移。
        if closes[cursor] > opens[cursor] and volumes[cursor] > heaviest:
            heaviest = volumes[cursor]
            if lows[cursor] > stop:
                stop, stop_date, stop_basis = lows[cursor], dates[cursor], "最大量阳线最低价（动态）"
        if not right_triggered and highs[cursor] > signal_high:
            right_triggered, right_date, right_stop = True, dates[cursor], lows[cursor]
        if not left_triggered and closes[cursor] < signal_close:
            left_triggered, left_date = True, dates[cursor]
        effective = max(stop, right_stop) if right_triggered else stop
        if closes[cursor] < effective:
            broken, broken_date = True, dates[cursor]
            break

    pullback_day = ''
    if not broken:
        pullback_triggered, pullback_date, pullback_support, pullback_day = pullback_confirmation(
            bars, index, box_high, signal_low, signal_high)

    if broken:
        state, tone = "已破位", "broken"
    elif pullback_triggered:
        state, tone = "回踩企稳", "pullback"
    elif right_triggered:
        state, tone = "右侧突破", "right"
    elif left_triggered:
        state, tone = "左侧回调", "left"
    else:
        state, tone = "等待买点", "wait"
    active_stop = max(stop, right_stop) if right_triggered else stop
    # 展示止损时说明真正生效的那一条，避免“动态止损”与“突破日最低价”混淆。
    if right_triggered and right_stop >= stop:
        active_stop_date, active_basis = right_date, "右侧突破日最低价"
    else:
        active_stop_date, active_basis = stop_date, stop_basis
    window = closes[max(0, index - 249):index + 1]
    position = sum(1 for value in window if value < signal_close) / len(window) * 100
    entry_gap = (closes[-1] / active_stop - 1) * 100 if active_stop > 0 else 0.0
    days_since = len(bars) - 1 - index
    volume_ratio = signal_volume / average if average else 0.0
    macd = _macd_context(closes, index)
    money_bonus = 0.0
    if closes[index] > ma60:
        money_bonus += 8.0
    if len(closes) >= index + 1 and index >= 20 and signal_close > sum(closes[index - 19:index + 1]) / 20:
        money_bonus += 5.0
    # 箱体越紧凑、突破上沿越干脆，质量分越高；宽度和突破幅度只加分，不做硬过滤。
    box_width_score = 10 * max(0.0, 1 - box_width_pct / BOX_WIDTH_MAX_PCT)
    box_breakout_score = 10 * min(max(box_breakout_pct, 0.0) / 5.0, 1.0)
    score = (
        22 * {"pullback": 1.0, "right": 1.0, "left": 0.85, "wait": 0.5, "broken": 0.1}[tone]
        + 18 * max(0.0, 1 - days_since / MAX_SIGNAL_AGE)
        + 22 * min(volume_ratio / 6, 1.0)
        + 12 * max(0.0, 1 - position / 100)
        + box_width_score
        + box_breakout_score
        + float(macd.get("macd_bonus", 0) or 0)
        + money_bonus
    )
    risk_flags = []
    if position > 60:
        risk_flags.append("位置偏高，防放量兑现")
    if box_width_pct > BOX_WIDTH_MAX_PCT:
        risk_flags.append("箱体偏宽，分歧较大")
    if volume_ratio > 6:
        risk_flags.append("极端放量，防冲高回落")
    if not macd.get("macd_bullish_divergence") and not macd.get("macd_golden_cross") and not macd.get("macd_hist_rising"):
        risk_flags.append("MACD未共振")
    return {
        "code": str(code).zfill(6),
        "name": name,
        "signal_date": dates[index],
        "signal_close": round(signal_close, 2),
        "signal_open": round(opens[index], 2),
        "signal_high": round(signal_high, 2),
        "signal_low": round(signal_low, 2),
        "volume_ratio": round(volume_ratio, 2),
        "box_high": round(box_high, 2),
        "box_low": round(box_low, 2),
        "box_width_pct": round(box_width_pct, 1),
        "box_breakout_pct": round(box_breakout_pct, 1),
        "gain_pct": round((signal_close / closes[index - 1] - 1) * 100, 2),
        "ma60": round(ma60, 2),
        "position_250": round(position, 1),
        "entry_gap_pct": round(entry_gap, 2),
        "entry_note": _entry_note(entry_gap),
        "days_since": days_since,
        "buy_state": state,
        "tone": tone,
        "left_triggered": left_triggered,
        "left_date": left_date,
        "right_triggered": right_triggered,
        "right_date": right_date,
        "pullback_triggered": pullback_triggered,
        "pullback_day": pullback_day,
        "rule_version": "daily_pullback_v2",
        "pullback_date": pullback_date,
        "pullback_support": round(pullback_support, 2),
        "stop": round(active_stop, 2),
        "stop_date": active_stop_date,
        "stop_basis": active_basis,
        "broken": broken,
        "broken_date": broken_date,
        "latest_close": round(closes[-1], 2),
        "latest_gain_pct": round((closes[-1] / closes[-2] - 1) * 100, 2) if len(closes) >= 2 and closes[-2] > 0 else 0.0,
        "latest_date": dates[-1],
        "price": round(closes[-1], 2),
        "score": round(score, 1),
        "risk_flags": risk_flags,
        "risk_note": "；".join(risk_flags) if risk_flags else "暂无显著风险",
        **macd,
        "scanned_at": time.time(),
    }


def _sort_key(item: dict) -> tuple:
    """排序键：先看今天能不能动手（可入场 > 等回踩/企稳 > 等买点 > 已失效），再比信号质量。"""
    score = float(item.get("score", 0) or 0)
    # 这里不能写 `item.get("days_since", 99) or 99`：收盘后当天的信号 days_since 恰好是 0，
    # 会被当成缺失值，反而排到最后。
    try:
        days = float(item.get("days_since", 99))
    except (TypeError, ValueError):
        days = 99.0
    freshness = -days
    quality = score - _entry_penalty(_entry_gap_pct(item))
    if not BUY_PRIORITY_FIRST:
        return (quality, _flow_bonus(item), freshness)
    # 同一层里仍然按“右侧突破 > 左侧回调 > 等待买点”排：突破已经确认，比等回踩更值得先看。
    # 资金只放在“打平手”的位置：资金接口会限流抖动，让它参与主排序会让首选来回跳。
    return (
        int(entry_advice(item).get("tier", 1)),
        STATE_PRIORITY.get(str(item.get("tone", "")), 0),
        quality,
        _flow_bonus(item),
        freshness,
    )


def _rank(results: dict) -> list[dict]:
    """榜单排序：默认“买入优先、今天能动手的排前面”。

    第一优先是今日动作分层（可入场 > 等回踩/等企稳 > 等买点成立 > 已失效），第二优先是
    综合分（信号新鲜度、放量倍数、低位程度，加上主力资金净流入的资金确认加分），再扣掉
    “已远离买点（追高）”“贴近止损（容易被扫损）”的降权分。把 BUY_PRIORITY_FIRST 改成
    False 即退回纯分数排序。
    已破位（收盘价或盘中实时价跌破止损）的信号视为失效，不再占用榜单名额。
    """

    items = [
        item
        for item in results.values()
        if not (EXCLUDE_BROKEN and str(item.get("tone", "")) == "broken")
        # 低位分位在这里再兜一次底：换判断口径前写入缓存的旧结果也要按新规则展示，
        # 把 MAX_POSITION_PERCENTILE 设成 100 就等于关闭这条过滤。
        and float(item.get("position_250", 0) or 0) <= MAX_POSITION_PERCENTILE
        and float(item.get("days_since", MAX_SIGNAL_AGE + 1)) <= MAX_SIGNAL_AGE
        and (not REQUIRE_BOX_BREAKOUT or item.get("box_breakout_pct") is not None)
    ]
    return sorted(items, key=_sort_key, reverse=True)


def _enrich_display(pool: list[dict], limit: int, active: bool) -> None:
    """补齐展示字段：交易时段刷新现价，任何时段都补齐主力资金日线数据。"""
    global _last_quote_refresh
    display = pool[:limit]
    if not display:
        return
    if active and time.time() - _last_quote_refresh >= _QUOTE_REFRESH_SECONDS:
        quotes = fetch_realtime_quotes([item.get("code", "") for item in display])
        for item in display:
            quote = quotes.get(item.get("code", ""))
            if not quote:
                continue
            item["price"] = quote["price"]
            item["change_pct"] = quote.get("change_pct", 0.0)
            item["quote_updated_at"] = quote.get("updated_at", "")
        # 取数失败（被限流/断网）时只退避 5 秒再试，别让一次失败把实时价锁死半分钟。
        _last_quote_refresh = time.time() if quotes else time.time() - _QUOTE_REFRESH_SECONDS + 5
    now = time.time()
    missing = [
        item
        for item in display
        if "flow_available" not in item
        or (
            item.get("flow_available") is False
            and now - float(item.get("flow_failed_at", 0) or 0) > FLOW_RETRY_SECONDS
        )
    ]
    if missing:
        with ThreadPoolExecutor(max_workers=8) as pool_executor:
            futures = {pool_executor.submit(fetch_stock_fund_flow, item["code"]): item for item in missing}
            try:
                for future in as_completed(futures, timeout=20):
                    item = futures[future]
                    try:
                        item.update(future.result())
                    except Exception:
                        item["flow_available"] = False
                        item["flow_failed_at"] = time.time()
            except TimeoutError:
                pass
    for item in display:
        price, stop = float(item.get("price", 0) or 0), float(item.get("stop", 0) or 0)
        item["price_vs_stop_pct"] = round((price / stop - 1) * 100, 2) if price > 0 and stop > 0 else 0.0
        # 用展示中的实时价重算提示，保证标签和“距止损”那一列说的是同一件事。
        item["entry_note"] = _entry_note(float(item["price_vs_stop_pct"]))


def _display(pool: list[dict], limit: int, active: bool) -> list[dict]:
    """刷新展示字段后重新定序：已跌破止损（含盘中实时价破位）的标的不再占用推荐名额。

    先多看几行（_DISPLAY_FACTOR 倍），是因为盘中破位只会在刷新实时价之后才暴露；
    如果只刷新前 limit 行，破位票就会把后面的合格标的挤掉。
    """
    global _last_live_broken, _last_tier_counts
    window = max(limit * _DISPLAY_FACTOR, limit + 6)
    _enrich_display(pool, window, active)
    tiers = {id(item): int(entry_advice(item).get("tier", 1)) for item in pool}
    _last_live_broken = sum(1 for item in pool[:window] if tiers[id(item)] <= 0)
    # 分层计数按整个扫描池统计：推荐位窗口里只剩最高一档，用它统计会永远显示“没有等待中的候选”。
    _last_tier_counts = {tier: sum(1 for item in pool if tiers[id(item)] == tier) for tier in (3, 2, 1, 0)}
    visible = [item for item in pool if tiers[id(item)] > 0]
    visible.sort(key=_sort_key, reverse=True)
    return visible[:limit]


def scan_bottom_volume(limit: int = 10, active: bool = True) -> list[dict]:
    """Read the scheduled round; never start network scans from a page request."""
    import bottom_volume_schedule
    return bottom_volume_schedule.display(limit)


def scan_status() -> dict:
    import bottom_volume_schedule
    state = bottom_volume_schedule.read()
    latest = state.get('rounds',{}).get(state.get('latest'),{})
    return dict(scanned=state.get('processed',0),coverage_count=state.get('processed',0),
                universe_size=state.get('total',0),updated_at=latest.get('completed_at',''),
                cycle_completed_at=latest.get('completed_at',''),running=state.get('running',False))


def formula_text() -> str:
    """返回当前生效的条件口径，便于页面展示与复核。"""
    above = "C > MA60" if REQUIRE_ABOVE_MA60 else "不要求站上 MA60"
    box = "必须突破" if REQUIRE_BOX_BREAKOUT else "不要求突破"
    return (
        f"三倍量：VOL ≥ 前 {VOLUME_MA_PERIOD} 日均量（不含信号日）× {VOLUME_MULTIPLE:g}；"
        f"强阳线：C > O 且涨幅 > {MIN_GAIN_PCT:g}%；"
        f"非高位：C < MA60 × {LOW_POSITION_MULTIPLE:g} 且 {above}，近250日收盘分位 ≤ {MAX_POSITION_PERCENTILE:g}；"
        f"箱体：信号日收盘价{box}前 {BOX_LOOKBACK} 日箱体上沿；"
        f"MACD底背离/金叉/柱体修复只做加分，不做硬过滤；"
        f"回踩企稳买点：突破后回踩不破箱体上沿/突破日低点，回踩日缩量且次日企稳（止跌/缩量/承接至少两条）；"
        f"只保留 T+0 至 T+{MAX_SIGNAL_AGE} 的新鲜信号；"
        f"回看 {SIGNAL_LOOKBACK} 个已收盘交易日。"
    )
