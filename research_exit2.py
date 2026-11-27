"""止盈止损第二轮：宽止损、保本止损、时间止损（只读研究脚本）。

第一轮发现「-5% 止损」触发率 71%，把收益从 +1.07% 砍到 +0.49%；
同时不设止盈的持有策略是亏的，且最大单笔亏损到 -47.7%。
这一轮验证：止损放宽、保本止损、时间止损能不能改善左尾而不牺牲收益。

用法：python research_exit2.py --sample 1500
"""

from __future__ import annotations

import argparse
import statistics
from collections import defaultdict

from research_divergence_volume import (
    DIVERGENCE_WINDOW, MIN_BARS, _arrays, _fetch_long, bullish_divergence, triple_volume,
)
from long_term_scan import _load_universe

COST = 0.0015
MAX_HOLD = 20

RULES: list[tuple[str, dict]] = [
    ("止盈 +10%（基准）", {"tp": 0.10, "hold": 20}),
    ("止盈 +10% + 止损 -12%", {"tp": 0.10, "sl": 0.12, "hold": 20}),
    ("止盈 +10% + 止损 -15%", {"tp": 0.10, "sl": 0.15, "hold": 20}),
    ("止损 -12%（单独）", {"sl": 0.12, "hold": 20}),
    ("止损 -15%（单独）", {"sl": 0.15, "hold": 20}),
    ("止盈 +10% + 保本(触及+4%)", {"tp": 0.10, "breakeven": 0.04, "hold": 20}),
    ("止盈 +10% + 保本(触及+6%)", {"tp": 0.10, "breakeven": 0.06, "hold": 20}),
    ("止盈 +15% + 保本(触及+6%)", {"tp": 0.15, "breakeven": 0.06, "hold": 20}),
    ("止盈 +10% + 保本(+6%) + 止损 -12%", {"tp": 0.10, "breakeven": 0.06, "sl": 0.12, "hold": 20}),
    ("止盈 +8% + 保本(触及+4%)", {"tp": 0.08, "breakeven": 0.04, "hold": 20}),
    ("止盈 +10% + 时间止损(10日未到+3%出)", {"tp": 0.10, "hold": 20, "time_stop_day": 10, "time_stop_min": 0.03}),
    ("止盈 +10% + 保本(+6%) + 时间止损 10 日", {"tp": 0.10, "breakeven": 0.06, "hold": 20,
                                          "time_stop_day": 10, "time_stop_min": 0.03}),
    ("止盈 +10% + 最长持有 10 天", {"tp": 0.10, "hold": 10}),
]


def simulate(arrays, entry_index, rule):
    """返回（净收益率, 持有天数, 出场原因）；breakeven 生效后止损上移到成本价。"""
    closes, opens, highs, lows = arrays["closes"], arrays["opens"], arrays["highs"], arrays["lows"]
    entry = closes[entry_index]
    if entry <= 0:
        return None
    end = entry_index + rule.get("hold", MAX_HOLD)
    if end >= len(closes):
        return None

    tp_price = entry * (1 + rule["tp"]) if rule.get("tp") else None
    sl_price = entry * (1 - rule["sl"]) if rule.get("sl") else None
    breakeven = rule.get("breakeven")
    time_day = rule.get("time_stop_day")
    time_min = rule.get("time_stop_min", 0.0)
    peak = highs[entry_index]

    def done(price, day, reason):
        return price / entry - 1 - COST, day - entry_index, reason

    for day in range(entry_index + 1, end + 1):
        active_stop = sl_price
        if breakeven is not None and peak >= entry * (1 + breakeven):
            active_stop = entry * (1 + COST)          # 保本：至少要覆盖成本
            if sl_price:
                active_stop = max(active_stop, sl_price)
        if active_stop and opens[day] <= active_stop:
            return done(opens[day], day, "跳空止损")
        if tp_price and opens[day] >= tp_price:
            return done(opens[day], day, "跳空止盈")
        if active_stop and lows[day] <= active_stop:
            return done(active_stop, day, "止损" if active_stop is sl_price else "保本止损")
        if tp_price and highs[day] >= tp_price:
            return done(tp_price, day, "止盈")
        if time_day and day - entry_index >= time_day and closes[day] / entry - 1 < time_min:
            return done(closes[day], day, "时间止损")
        peak = max(peak, highs[day])
    return done(closes[end], end, "到期")


def _report(title, rows):
    print(f"\n{title}")
    header = (f"{'规则':<34}{'样本':>7}{'胜率':>8}{'均收益':>9}{'中位':>8}{'盈亏比':>8}"
              f"{'最大亏':>8}{'亏>10%':>9}{'持有天':>8}{'止盈':>7}{'止损':>7}")
    print(header)
    print("-" * len(header))
    for label, records in rows:
        if not records:
            print(f"{label:<34}{'0':>7}")
            continue
        rets = [r[0] for r in records]
        days = [r[1] for r in records]
        reasons = [r[2] for r in records]
        wins = [x for x in rets if x > 0]
        losses = [x for x in rets if x <= 0]
        pl = statistics.mean(wins) / abs(statistics.mean(losses)) if wins and losses else 0.0
        tp_n = sum(1 for r in reasons if "止盈" in r)
        sl_n = sum(1 for r in reasons if "止损" in r)
        tail = sum(1 for x in rets if x <= -0.10) / len(rets) * 100
        print(f"{label:<34}{len(rets):>7}{len(wins) / len(rets) * 100:>7.1f}%"
              f"{statistics.mean(rets) * 100:>8.2f}%{statistics.median(rets) * 100:>7.2f}%"
              f"{pl:>8.2f}{min(rets) * 100:>7.1f}%{tail:>8.1f}%{statistics.mean(days):>8.1f}"
              f"{tp_n / len(rets) * 100:>6.1f}%{sl_n / len(rets) * 100:>6.1f}%")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][: args.sample]

    tri = {label: [] for label, _ in RULES}
    combo = {label: [] for label, _ in RULES}
    yearly = {label: defaultdict(list) for label, _ in RULES}
    n_combo = 0

    for code in picked:
        bars = _fetch_long(code, args.days)
        if not bars:
            continue
        arrays = _arrays(bars)
        length = len(arrays["closes"])
        if length < MIN_BARS + MAX_HOLD + 60:
            continue
        for index in range(MIN_BARS, length - MAX_HOLD):
            signal = triple_volume(arrays, index, require_ma60=True)
            if not signal:
                continue
            start = max(0, index - DIVERGENCE_WINDOW + 1)
            is_combo = bullish_divergence(
                arrays["lows"][start:index + 1],
                [arrays["dif"][start:index + 1], arrays["hist"][start:index + 1]],
                min_drop=0.0,
            ) is not None
            n_combo += is_combo
            year = arrays["dates"][index][:4]
            for label, rule in RULES:
                result = simulate(arrays, index, rule)
                if result is None:
                    continue
                tri[label].append(result)
                yearly[label][year].append(result[0])
                if is_combo:
                    combo[label].append(result)

    print(f"三倍量信号样本中带底背离（改后口径）{n_combo} 个；成本双边 {COST * 100:.2f}%")
    _report("【三倍量：宽止损 / 保本止损 / 时间止损】", [(k, tri[k]) for k, _ in RULES])
    _report("【三倍量 ∩ 底背离（改后口径）】", [(k, combo[k]) for k, _ in RULES])

    print("\n【年度稳定性：三倍量全样本，均收益】")
    labels = ["止盈 +10%（基准）", "止盈 +10% + 保本(触及+6%)",
              "止盈 +10% + 保本(+6%) + 止损 -12%", "持有 20 天（基准）" if False else "止盈 +10% + 最长持有 10 天"]
    years = sorted({y for label in labels for y in yearly[label]})
    print(f"  {'年份':<8}" + "".join(f"{lb[:14]:>16}" for lb in labels))
    for year in years:
        row = f"  {year:<8}"
        for label in labels:
            rets = yearly[label].get(year, [])
            row += f"{(statistics.mean(rets) * 100 if rets else 0):>15.2f}%" if rets else f"{'-':>16}"
        print(row)


if __name__ == "__main__":
    main()
