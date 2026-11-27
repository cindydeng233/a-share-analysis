"""底背离 × 底部三倍量 的历史验证（只读研究脚本，不改动正式口径）。

要回答四个问题：

1. 「三倍量启动」和「日线底背离」的历史交集有多少？够不够做选股池？
2. 在「三倍量」之上叠加「底背离」，10 日前瞻收益有没有真实增量？
3. 底背离口径的三处改动（最低价轴 / 去掉 0.99 阈值 / DIF 或绿柱任一）
   各自带来多少样本和收益变化？
4. 「等回踩企稳再买」相对「信号日收盘买」，代价与收益各是多少？

用法：
    python research_divergence_volume.py --sample 300 --days 2600
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter

import swing_points as SP
from long_term_scan import _load_universe

ROOT = Path(__file__).resolve().parent
CACHE_DIR = ROOT / "data" / "research_kline_cache"

# 与正式口径保持一致的常量
PIVOT_WINDOW = 2
DIVERGENCE_WINDOW = 120
DIVERGENCE_MIN_GAP = 5
DIVERGENCE_MAX_AGE = 30
VOLUME_MA_PERIOD = 5
VOLUME_MULTIPLE = 3.0
MIN_GAIN_PCT = 3.0
LOW_POSITION_MULTIPLE = 1.5
BOX_LOOKBACK = 20
MAX_POSITION_PERCENTILE = 60.0
MIN_BARS = 120

HORIZON = 10          # 前瞻交易日
PULLBACK_WINDOW = 8   # 回踩企稳的最长等待窗口（对应 MAX_SIGNAL_AGE）

_HTTP = requests.Session()
_HTTP.mount("https://", HTTPAdapter(pool_connections=24, pool_maxsize=24))


# ---------------------------------------------------------------- 数据获取

def _fetch_long(code: str, days: int) -> list[list]:
    """抓取较长历史的日线，返回 [日期, 开, 收, 高, 低, 量]（与 swing_points 列序一致）。"""
    cache_file = CACHE_DIR / f"{code}.json"
    if cache_file.exists():
        try:
            rows = json.loads(cache_file.read_text(encoding="utf-8"))
            if rows:
                return rows
        except (OSError, ValueError):
            pass
    start = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    url = (
        "https://finance.pae.baidu.com/selfselect/getstockquotation"
        "?all=1&isIndex=false&isBk=false&isBlock=false&isFutures=false&isStock=true&newFormat=1"
        f"&group=quotation_kline_ab&finClientType=pc&code={quote(str(code).zfill(6))}"
        f"&start_time={start}&ktype=1"
    )
    rows: list[list] = []
    try:
        response = _HTTP.get(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Accept": "application/vnd.finance-web.v1+json",
            "Origin": "https://gushitong.baidu.com",
            "Referer": "https://gushitong.baidu.com/",
        }, timeout=15)
        payload = response.json()
        market = ((payload.get("Result") or {}).get("newMarketData") or {})
        keys = {name: pos for pos, name in enumerate(market.get("keys") or [])}
        for raw in str(market.get("marketData") or "").split(";"):
            fields = raw.split(",")
            if len(fields) < 7:
                continue
            try:
                rows.append([
                    str(fields[keys["time"]])[:10],
                    float(fields[keys["open"]]),
                    float(fields[keys["close"]]),
                    float(fields[keys["high"]]),
                    float(fields[keys["low"]]),
                    float(fields[keys["volume"]]),
                ])
            except (KeyError, IndexError, TypeError, ValueError):
                continue
    except Exception:
        return []
    if rows:
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(rows), encoding="utf-8")
        except OSError:
            pass
    return rows


def _load_bars(codes: list[str], days: int, workers: int = 12) -> dict[str, list[list]]:
    out: dict[str, list[list]] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_fetch_long, code, days): code for code in codes}
        for done, future in enumerate(as_completed(futures), 1):
            code = futures[future]
            try:
                rows = future.result()
            except Exception:
                rows = []
            if rows:
                out[code] = rows
            if done % 50 == 0:
                print(f"  已取数 {done}/{len(codes)}", flush=True)
    return out


# ---------------------------------------------------------------- 指标计算

def _arrays(bars: list[list]) -> dict:
    """把 [日期,开,收,高,低,量] 摊平成指标数组，并剔除未收盘的当日K线。"""
    today = datetime.now().strftime("%Y-%m-%d")
    if bars and str(bars[-1][0])[:10] == today and not SP._today_bar_closed():
        bars = bars[:-1]
    closes = [float(r[2]) for r in bars]
    ema12, ema26 = SP._ema(closes, 12), SP._ema(closes, 26)
    dif = [a - b for a, b in zip(ema12, ema26)]
    dea = SP._ema(dif, 9)
    return {
        "dates": [str(r[0])[:10] for r in bars],
        "opens": [float(r[1]) for r in bars],
        "highs": [float(r[3]) for r in bars],
        "lows": [float(r[4]) for r in bars],
        "closes": closes,
        "volumes": [float(r[5]) for r in bars],
        "dif": dif,
        "dea": dea,
        "hist": [a - b for a, b in zip(dif, dea)],
    }


def _pivots(prices: list[float], window: int = PIVOT_WINDOW) -> list[int]:
    """局部低点下标；与 swing_points._divergence_pivots 同一口径。"""
    lows: list[int] = []
    if len(prices) < window * 2 + 5:
        return lows
    for index in range(window, len(prices) - window):
        price = prices[index]
        if price <= min(prices[index - window:index]) and price <= min(prices[index + 1:index + window + 1]):
            lows.append(index)
    return lows


def bullish_divergence(prices, oscillators, min_drop=0.01, min_gap=DIVERGENCE_MIN_GAP,
                       max_age=DIVERGENCE_MAX_AGE, window=PIVOT_WINDOW):
    """底背离：价格创新低，但任一振荡器未创新低。

    min_drop=0.01 复现现行的 prices[second] < prices[first] * 0.99；
    min_drop=0.0 表示只要后低点更低即可。
    """
    length = len(prices)
    if length < window * 2 + 5:
        return None
    lows = _pivots(prices, window)
    if len(lows) < 2:
        return None
    first, second = lows[-2], lows[-1]
    if not prices[second] < prices[first] * (1 - min_drop):
        return None
    gap, age = second - first, length - 1 - second
    if gap < min_gap or age > max_age:
        return None
    if not any(osc[second] > osc[first] for osc in oscillators if len(osc) == length):
        return None
    return {"gap": gap, "age": age, "low": prices[second]}


def triple_volume(arrays, index, require_ma60=True):
    """底部三倍量信号日判定；复刻 bottom_volume._find_signal 的全部硬条件。"""
    closes, opens, highs, volumes = arrays["closes"], arrays["opens"], arrays["highs"], arrays["volumes"]
    if index < 60 or index < BOX_LOOKBACK or closes[index - 1] <= 0:
        return None
    ma60 = sum(closes[index - 59:index + 1]) / 60
    prior = volumes[index - VOLUME_MA_PERIOD:index]
    if len(prior) < VOLUME_MA_PERIOD:
        return None
    average = sum(prior) / VOLUME_MA_PERIOD
    if average <= 0 or volumes[index] < average * VOLUME_MULTIPLE:
        return None
    if closes[index] <= opens[index] or (closes[index] / closes[index - 1] - 1) * 100 <= MIN_GAIN_PCT:
        return None
    if closes[index] >= ma60 * LOW_POSITION_MULTIPLE:
        return None
    if require_ma60 and closes[index] <= ma60:
        return None
    box_high = max(highs[index - BOX_LOOKBACK:index])
    if box_high <= 0 or closes[index] <= box_high:
        return None
    span = closes[max(0, index - 249):index + 1]
    percentile = sum(1 for value in span if value < closes[index]) / len(span) * 100
    if percentile > MAX_POSITION_PERCENTILE:
        return None
    return {
        "box_high": box_high,
        "percentile": percentile,
        "signal_low": arrays["lows"][index],
        "signal_high": arrays["highs"][index],
        "signal_close": closes[index],
        "volume_multiple": volumes[index] / average,
    }


def forward_metrics(arrays, entry_index, entry_price, horizon: int = HORIZON):
    """入场后的前瞻收益、回撤与是否出现单日 5% 以上阳线。"""
    closes, highs, lows = arrays["closes"], arrays["highs"], arrays["lows"]
    end = int(entry_index) + horizon
    if end >= len(closes) or entry_price <= 0:
        return None
    window_high = highs[int(entry_index) + 1:end + 1]
    window_low = lows[int(entry_index) + 1:end + 1]
    if not window_high or not window_low:
        return None
    spikes = 0
    for pos in range(int(entry_index) + 1, end + 1):
        if closes[pos - 1] > 0 and (closes[pos] / closes[pos - 1] - 1) >= 0.05:
            spikes += 1
    return {
        "max_gain": max(window_high) / entry_price - 1,
        "max_dd": min(window_low) / entry_price - 1,
        "ret": closes[end] / entry_price - 1,
        "spike": spikes,
    }


def pullback_entry(arrays, signal, index):
    """复刻 bottom_volume 的回踩企稳买点，返回 (入场下标, 入场价, 相对信号日收盘涨跌)。"""
    closes, lows, volumes = arrays["closes"], arrays["lows"], arrays["volumes"]
    support = signal["box_high"]
    last = min(len(closes) - 2, index + PULLBACK_WINDOW)
    for cursor in range(index + 1, last + 1):
        if closes[cursor] >= closes[cursor - 1] or lows[cursor] <= support:
            continue
        prior = volumes[cursor - VOLUME_MA_PERIOD:cursor]
        if not prior or sum(prior) / VOLUME_MA_PERIOD <= 0:
            continue
        if volumes[cursor] > sum(prior) / VOLUME_MA_PERIOD:
            continue
        nxt = cursor + 1
        if nxt >= len(closes) or lows[nxt] <= support:
            continue
        stop_fall = (lows[nxt] >= min(lows[nxt - 3:nxt]) if nxt >= 3 else True) and closes[nxt] >= closes[nxt - 1]
        prior2 = volumes[nxt - VOLUME_MA_PERIOD:nxt]
        shrink = bool(prior2) and sum(prior2) / VOLUME_MA_PERIOD > 0 and volumes[nxt] <= sum(prior2) / VOLUME_MA_PERIOD
        amplitude = arrays["highs"][nxt] - lows[nxt]
        body = min(arrays["opens"][nxt], closes[nxt]) - lows[nxt]
        support_bar = (closes[nxt] > arrays["opens"][nxt]) or (amplitude > 0 and body >= amplitude / 3)
        if sum([bool(stop_fall), bool(shrink), bool(support_bar)]) < 2:
            continue
        return nxt, closes[nxt], closes[nxt] / signal["signal_close"] - 1
    return None


# ---------------------------------------------------------------- 统计汇总

def _stats(records: list[dict]) -> dict:
    if not records:
        return {"n": 0}
    gains = [r["max_gain"] for r in records]
    dds = [r["max_dd"] for r in records]
    rets = [r["ret"] for r in records]
    return {
        "n": len(records),
        "win5": sum(1 for g in gains if g >= 0.05) / len(gains) * 100,
        "win15": sum(1 for g in gains if g >= 0.15) / len(gains) * 100,
        "gain_mean": statistics.mean(gains) * 100,
        "gain_med": statistics.median(gains) * 100,
        "dd_mean": statistics.mean(dds) * 100,
        "ret_mean": statistics.mean(rets) * 100,
        "spike": sum(1 for r in records if r["spike"] > 0) / len(records) * 100,
        "ratio": statistics.mean([g / abs(d) if d < 0 else g / 0.01 for g, d in zip(gains, dds)]),
    }


def _print_table(title: str, rows) -> None:
    print(f"\n{title}")
    header = f"{'分组':<32}{'样本':>7}{'>=5%':>8}{'>=15%':>8}{'均最大涨':>10}{'中位':>8}{'均回撤':>9}{'10日均':>9}{'单日>=5%':>9}{'赔率':>7}"
    print(header)
    print("-" * len(header))
    for label, stat in rows:
        if not stat["n"]:
            print(f"{label:<32}{'0':>7}")
            continue
        print(
            f"{label:<32}{stat['n']:>7}{stat['win5']:>7.1f}%{stat['win15']:>7.1f}%"
            f"{stat['gain_mean']:>9.1f}%{stat['gain_med']:>7.1f}%{stat['dd_mean']:>8.1f}%"
            f"{stat['ret_mean']:>8.1f}%{stat['spike']:>8.1f}%{stat['ratio']:>6.2f}"
        )


# ---------------------------------------------------------------- 主流程

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=300, help="抽样股票数")
    parser.add_argument("--days", type=int, default=2600, help="历史自然日数")
    parser.add_argument("--workers", type=int, default=12)
    args = parser.parse_args()

    universe = _load_universe()
    codes = sorted({str(item["code"]).zfill(6) for item in universe})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][: args.sample]
    print(f"股票池 {len(codes)} 只，等距抽样 {len(picked)} 只，历史 {args.days} 天")

    started = time.time()
    raw = _load_bars(picked, args.days, args.workers)
    print(f"取数完成 {len(raw)}/{len(picked)} 只，用时 {time.time() - started:.0f} 秒")

    base_all: list[dict] = []
    tri_yes: list[dict] = []
    tri_no_ma60: list[dict] = []
    div_current: list[dict] = []
    div_low_axis: list[dict] = []
    div_or_hist: list[dict] = []
    div_full: list[dict] = []
    tri_div_current: list[dict] = []
    tri_div_full: list[dict] = []
    pullback_signal_day: list[dict] = []
    pullback_entry_day: list[dict] = []
    pullback_missed = 0
    pullback_triggered = 0
    pullback_drop: list[float] = []
    gap_current: list[int] = []
    gap_full: list[int] = []
    bars_seen = 0
    years = 0.0

    for code, bars in raw.items():
        arrays = _arrays(bars)
        length = len(arrays["closes"])
        if length < MIN_BARS + HORIZON + 60:
            continue
        closes, lows = arrays["closes"], arrays["lows"]
        years += max(0, length - MIN_BARS - HORIZON) / 244

        for index in range(MIN_BARS, length - HORIZON):
            metrics = forward_metrics(arrays, index, closes[index])
            if metrics is None:
                continue
            base_all.append(metrics)
            bars_seen += 1

            start = max(0, index - DIVERGENCE_WINDOW + 1)
            win_close = closes[start:index + 1]
            win_low = lows[start:index + 1]
            win_dif = arrays["dif"][start:index + 1]
            win_hist = arrays["hist"][start:index + 1]

            current = bullish_divergence(win_close, [win_dif], min_drop=0.01)
            low_axis = bullish_divergence(win_low, [win_dif], min_drop=0.01)
            or_hist = bullish_divergence(win_close, [win_dif, win_hist], min_drop=0.01)
            full = bullish_divergence(win_low, [win_dif, win_hist], min_drop=0.0)

            if current:
                div_current.append(metrics)
                gap_current.append(current["gap"])
            if low_axis:
                div_low_axis.append(metrics)
            if or_hist:
                div_or_hist.append(metrics)
            if full:
                div_full.append(metrics)
                gap_full.append(full["gap"])

            signal = triple_volume(arrays, index, require_ma60=True)
            if triple_volume(arrays, index, require_ma60=False):
                tri_no_ma60.append(metrics)
            if not signal:
                continue

            tri_yes.append(metrics)
            if current:
                tri_div_current.append(metrics)
            if full:
                tri_div_full.append(metrics)

            pullback_signal_day.append(metrics)
            entry = pullback_entry(arrays, signal, index)
            if entry is None:
                pullback_missed += 1
                continue
            entry_index, entry_price, drop = entry
            entry_metrics = forward_metrics(arrays, entry_index, entry_price)
            if entry_metrics is None:
                continue
            pullback_triggered += 1
            pullback_drop.append(drop)
            pullback_entry_day.append(entry_metrics)

    print(f"\n有效股票 {len(raw)} 只，累计 {bars_seen} 个候选日（约 {years:.0f} 股票·年）")

    _print_table("【基线】", [("全市场全部候选日", _stats(base_all))])
    _print_table("【问题1：信号频率与表现】", [
        ("三倍量（完整口径）", _stats(tri_yes)),
        ("三倍量（不要求站上 MA60）", _stats(tri_no_ma60)),
        ("底背离（现口径）", _stats(div_current)),
        ("底背离（最低价轴）", _stats(div_low_axis)),
        ("底背离（DIF 或绿柱）", _stats(div_or_hist)),
        ("底背离（改后完整口径）", _stats(div_full)),
    ])
    _print_table("【问题2：三倍量 x 底背离 的增量】", [
        ("三倍量", _stats(tri_yes)),
        ("三倍量 交 底背离（现口径）", _stats(tri_div_current)),
        ("三倍量 交 底背离（改后口径）", _stats(tri_div_full)),
    ])
    _print_table("【问题3：底背离口径改动的前瞻表现】", [
        ("底背离（现口径）", _stats(div_current)),
        ("底背离（最低价轴）", _stats(div_low_axis)),
        ("底背离（DIF 或绿柱）", _stats(div_or_hist)),
        ("底背离（改后完整口径）", _stats(div_full)),
    ])

    print("\n【背离结构参数】")
    if gap_current:
        print(f"  现口径 两点间隔 均值 {statistics.mean(gap_current):.1f} / 中位 {statistics.median(gap_current):.0f} 个交易日")
    if gap_full:
        print(f"  改口径 两点间隔 均值 {statistics.mean(gap_full):.1f} / 中位 {statistics.median(gap_full):.0f} 个交易日")

    print("\n【回踩企稳买点的代价】")
    total_signals = max(1, len(pullback_signal_day))
    print(f"  三倍量信号 {len(pullback_signal_day)} 个，其中 {pullback_triggered} 个在 T+1~T+{PULLBACK_WINDOW} 内给出回踩企稳买点"
          f"（{pullback_triggered / total_signals * 100:.1f}%），{pullback_missed} 个没等到")
    if pullback_drop:
        print(f"  回踩买点相对信号日收盘价：均值 {statistics.mean(pullback_drop) * 100:+.1f}% / 中位 {statistics.median(pullback_drop) * 100:+.1f}%")
    _print_table("【问题4：买点选择】", [
        ("信号日收盘买入", _stats(pullback_signal_day)),
        ("回踩企稳买入", _stats(pullback_entry_day)),
    ])


if __name__ == "__main__":
    main()
