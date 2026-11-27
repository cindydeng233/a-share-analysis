"""在已落盘的K线缓存上做第二轮精细化验证（只读，不改动正式口径）。

第一轮结论是「回踩企稳买点」全面更差、「绿柱分支」稀释底背离。
这一轮把改进方向量化：

A. 回踩深度下限能不能救回踩买点？
B. 三倍量 ∩ 底背离 叠加「动能转正/金叉」后尾部有没有提升？
C. 换 20 日前瞻，结论是否稳定？
D. 分年度看稳定性。

用法：python research_refine.py --sample 600
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from research_divergence_volume import (
    BOX_LOOKBACK, CACHE_DIR, DIVERGENCE_WINDOW, HORIZON, MIN_BARS, VOLUME_MA_PERIOD,
    _arrays, _fetch_long, bullish_divergence, forward_metrics, triple_volume,
)
from long_term_scan import _load_universe

PULLBACK_WINDOW = 8
_UA = "Mozilla/5.0"


# ------------------------------------------------------------------ 工具

def _stats(records, key="max_gain"):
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
        "dd_mean": statistics.mean(dds) * 100,
        "ret_mean": statistics.mean(rets) * 100,
        "spike": sum(1 for r in records if r["spike"] > 0) / len(records) * 100,
        "ratio": statistics.mean([g / abs(d) if d < 0 else g / 0.01 for g, d in zip(gains, dds)]),
    }


def _table(title, rows):
    print(f"\n{title}")
    header = f"{'分组':<40}{'样本':>8}{'>=5%':>8}{'>=15%':>8}{'均最大涨':>10}{'均回撤':>9}{'N日均':>9}{'单日>=5%':>9}{'赔率':>7}"
    print(header)
    print("-" * len(header))
    for label, stat in rows:
        if not stat["n"]:
            print(f"{label:<40}{'0':>8}")
            continue
        print(f"{label:<40}{stat['n']:>8}{stat['win5']:>7.1f}%{stat['win15']:>7.1f}%"
              f"{stat['gain_mean']:>9.1f}%{stat['dd_mean']:>8.1f}%{stat['ret_mean']:>8.1f}%"
              f"{stat['spike']:>8.1f}%{stat['ratio']:>6.2f}")


def _pullback(arrays, signal, index, min_drop=0.0):
    """回踩企稳买点；min_drop 表示回踩相对信号日收盘至少要跌到的幅度（正数，例如 0.03）。"""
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
        if closes[nxt] > signal["signal_close"] * (1 - min_drop):
            continue
        return nxt, closes[nxt]
    return None


# ------------------------------------------------------------------ 主流程

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=600)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][: args.sample]

    buckets = defaultdict(list)
    yearly_tri = defaultdict(list)
    yearly_combo = defaultdict(list)
    pullback_variants = {0.0: [], 0.03: [], 0.05: [], 0.08: []}
    pullback_miss = {0.0: 0, 0.03: 0, 0.05: 0, 0.08: 0}
    pullback_total = 0
    tri_total = 0

    for code in picked:
        bars = _fetch_long(code, args.days)
        if not bars:
            continue
        arrays = _arrays(bars)
        length = len(arrays["closes"])
        if length < MIN_BARS + 40 + 60:
            continue
        closes = arrays["closes"]
        dates = arrays["dates"]
        for index in range(MIN_BARS, length - 20):
            signal = triple_volume(arrays, index, require_ma60=True)
            if not signal:
                continue
            tri_total += 1
            year = dates[index][:4]

            start = max(0, index - DIVERGENCE_WINDOW + 1)
            win_close = closes[start:index + 1]
            win_low = arrays["lows"][start:index + 1]
            win_dif = arrays["dif"][start:index + 1]
            win_hist = arrays["hist"][start:index + 1]

            div_now = bullish_divergence(win_close, [win_dif], min_drop=0.01)
            div_new = bullish_divergence(win_low, [win_dif, win_hist], min_drop=0.0)
            momentum_on = arrays["dif"][index] > arrays["dea"][index]
            golden = index >= 1 and arrays["dif"][index - 1] <= arrays["dea"][index - 1] and \
                arrays["dif"][index] > arrays["dea"][index]

            def add(bucket, entry_index, entry_price):
                m10 = forward_metrics(arrays, entry_index, entry_price, HORIZON)
                m20 = forward_metrics(arrays, entry_index, entry_price, 20)
                if m10 and m20:
                    buckets[bucket].append(dict(m10, m20_gain=m20["max_gain"], year=year))

            add("三倍量", index, closes[index])
            tri_metric = forward_metrics(arrays, index, closes[index], HORIZON)
            if tri_metric:
                yearly_tri[year].append(dict(tri_metric, year=year))
            if momentum_on:
                add("三倍量 + 动能转正(DIF>DEA)", index, closes[index])
            if golden:
                add("三倍量 + 当日金叉", index, closes[index])
            if div_now:
                add("三倍量 + 底背离(现口径)", index, closes[index])
                if momentum_on:
                    add("三倍量 + 底背离(现) + 动能转正", index, closes[index])
            if div_new:
                add("三倍量 + 底背离(改口径)", index, closes[index])
                if momentum_on:
                    add("三倍量 + 底背离(改) + 动能转正", index, closes[index])
                    combo_metric = forward_metrics(arrays, index, closes[index], HORIZON)
                    if combo_metric:
                        yearly_combo[year].append(dict(combo_metric, year=year))
                if golden:
                    add("三倍量 + 底背离(改) + 当日金叉", index, closes[index])

            for min_drop in pullback_variants:
                entry = _pullback(arrays, signal, index, min_drop)
                if entry is None:
                    pullback_miss[min_drop] += 1
                    continue
                entry_index, entry_price = entry
                m10 = forward_metrics(arrays, entry_index, entry_price, HORIZON)
                if m10:
                    pullback_variants[min_drop].append(m10)
            pullback_total += 1

    _table("【A/B：三倍量叠加各条件（10 日前瞻）】", [
        (f"{k}", _stats(v)) for k, v in buckets.items()
    ])

    print("\n【A/B：20 日前瞻最大涨幅均值】")
    for key, records in buckets.items():
        if records:
            print(f"  {key:<40}{statistics.mean([r['m20_gain'] for r in records]) * 100:>8.1f}%"
                  f"   样本 {len(records)}")

    _table("【A：回踩深度下限对回踩买点的影响（10 日前瞻）】", [
        ("信号日收盘买入（对照）", _stats(buckets["三倍量"])),
        ("回踩企稳（无下限，现有口径）", _stats(pullback_variants[0.0])),
        ("回踩企稳（要求跌回 -3% 以内）", _stats(pullback_variants[0.03])),
        ("回踩企稳（要求跌回 -5% 以内）", _stats(pullback_variants[0.05])),
        ("回踩企稳（要求跌回 -8% 以内）", _stats(pullback_variants[0.08])),
    ])
    print("\n  各深度下限下「等不到买点」的比例：")
    for min_drop, missed in pullback_miss.items():
        print(f"    -{min_drop * 100:>4.0f}%：{missed}/{pullback_total} = {missed / max(1, pullback_total) * 100:.1f}%")

    print("\n【D：分年度稳定性】")
    years = sorted(yearly_tri)
    print(f"  {'年份':<8}{'三倍量样本':>12}{'三倍量>=15%':>14}{'组合样本':>10}{'组合>=15%':>12}")
    for year in years:
        tri = yearly_tri[year]
        combo = yearly_combo[year]
        tri_rate = sum(1 for r in tri if r["max_gain"] >= 0.15) / len(tri) * 100 if tri else 0
        combo_rate = sum(1 for r in combo if r["max_gain"] >= 0.15) / len(combo) * 100 if combo else 0
        print(f"  {year:<8}{len(tri):>12}{tri_rate:>13.1f}%{len(combo):>10}{combo_rate:>11.1f}%")


if __name__ == "__main__":
    main()
