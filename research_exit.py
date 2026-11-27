"""三倍量信号的止盈止损口径回测（只读研究脚本）。

入场统一为「三倍量信号日收盘」，次日开始逐日推进，用当日最高/最低价判定
止盈止损是否触发。同一天同时触发的，按「先止损」的保守假设计。

成本按双边 0.15%（佣金+印花税+滑点）从每笔收益里扣。

用法：python research_exit.py --sample 1500
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path

from research_divergence_volume import (
    CACHE_DIR, DIVERGENCE_WINDOW, MIN_BARS, HORIZON, _arrays, _fetch_long,
    bullish_divergence, triple_volume,
)
from long_term_scan import _load_universe

COST = 0.0015          # 双边交易成本
MAX_HOLD = 20          # 最长持有交易日

# 规则：tp=固定止盈幅度，sl=固定止损幅度，trail=跟踪止盈回撤，
#       structural=True 表示以「三倍量当日最低价」为结构止损，hold=最长持有天数
RULES: list[tuple[str, dict]] = [
    ("持有 3 天", {"hold": 3}),
    ("持有 5 天", {"hold": 5}),
    ("持有 10 天", {"hold": 10}),
    ("持有 20 天（基准）", {"hold": 20}),
    ("止盈 +8%", {"tp": 0.08, "hold": 20}),
    ("止盈 +10%", {"tp": 0.10, "hold": 20}),
    ("止盈 +15%", {"tp": 0.15, "hold": 20}),
    ("止盈 +20%", {"tp": 0.20, "hold": 20}),
    ("止损 -5%", {"sl": 0.05, "hold": 20}),
    ("止损 -8%", {"sl": 0.08, "hold": 20}),
    ("止损 -5% + 止盈 +10%", {"sl": 0.05, "tp": 0.10, "hold": 20}),
    ("止损 -5% + 止盈 +15%", {"sl": 0.05, "tp": 0.15, "hold": 20}),
    ("止损 -8% + 止盈 +15%", {"sl": 0.08, "tp": 0.15, "hold": 20}),
    ("止损 -8% + 止盈 +20%", {"sl": 0.08, "tp": 0.20, "hold": 20}),
    ("结构止损（破三倍量日低点）", {"structural": True, "hold": 20}),
    ("结构止损 + 止盈 +15%", {"structural": True, "tp": 0.15, "hold": 20}),
    ("跟踪止盈 5%", {"trail": 0.05, "hold": 20}),
    ("跟踪止盈 8%", {"trail": 0.08, "hold": 20}),
    ("跟踪止盈 10%", {"trail": 0.10, "hold": 20}),
    ("结构止损 + 跟踪止盈 8%", {"structural": True, "trail": 0.08, "hold": 20}),
]


def simulate(arrays, entry_index, signal_low, rule) -> tuple[float, int, str] | None:
    """从 entry_index 收盘入场，返回（净收益率, 持有天数, 出场原因）。"""
    closes, opens, highs, lows = arrays["closes"], arrays["opens"], arrays["highs"], arrays["lows"]
    entry = closes[entry_index]
    if entry <= 0:
        return None
    end = entry_index + rule.get("hold", MAX_HOLD)
    if end >= len(closes):
        return None

    tp_price = entry * (1 + rule["tp"]) if rule.get("tp") else None
    sl_price = entry * (1 - rule["sl"]) if rule.get("sl") else None
    trail = rule.get("trail")
    structural = signal_low if rule.get("structural") else None
    if structural and structural >= entry:
        structural = None          # 结构位在入场价之上，不是有效止损
    peak = highs[entry_index]

    def done(price, day, reason):
        return price / entry - 1 - COST, day - entry_index, reason

    for day in range(entry_index + 1, end + 1):
        # 1) 跳空：开盘价已越过止盈/止损，按开盘价成交
        if sl_price and opens[day] <= sl_price:
            return done(opens[day], day, "跳空止损")
        if structural and opens[day] <= structural:
            return done(opens[day], day, "跳空结构止损")
        if tp_price and opens[day] >= tp_price:
            return done(opens[day], day, "跳空止盈")
        # 2) 盘中触发：同一天两者都触发时按先止损处理
        if structural and lows[day] <= structural:
            return done(structural, day, "结构止损")
        if sl_price and lows[day] <= sl_price:
            return done(sl_price, day, "止损")
        if tp_price and highs[day] >= tp_price:
            return done(tp_price, day, "止盈")
        peak = max(peak, highs[day])
        if trail:
            level = peak * (1 - trail)
            if lows[day] <= level:
                return done(level, day, "跟踪止盈")
    return done(closes[end], end, "到期")


def _report(title, trades):
    print(f"\n{title}")
    header = (f"{'规则':<28}{'样本':>7}{'胜率':>8}{'均收益':>9}{'中位':>8}{'盈亏比':>8}"
              f"{'收益/天':>9}{'最大亏':>8}{'持有天':>8}{'止盈':>7}{'止损':>7}{'到期':>7}")
    print(header)
    print("-" * len(header))
    for label, records in trades:
        if not records:
            print(f"{label:<28}{'0':>7}")
            continue
        rets = [r[0] for r in records]
        days = [r[1] for r in records]
        reasons = [r[2] for r in records]
        wins = [x for x in rets if x > 0]
        losses = [x for x in rets if x <= 0]
        win_rate = len(wins) / len(rets) * 100
        avg = statistics.mean(rets) * 100
        avg_days = statistics.mean(days)
        pl = (statistics.mean(wins) / abs(statistics.mean(losses))) if wins and losses else 0.0
        tp_n = sum(1 for r in reasons if "止盈" in r)
        sl_n = sum(1 for r in reasons if "止损" in r)
        to_n = sum(1 for r in reasons if r == "到期")
        print(f"{label:<28}{len(rets):>7}{win_rate:>7.1f}%{avg:>8.2f}%"
              f"{statistics.median(rets) * 100:>7.2f}%{pl:>8.2f}{avg / avg_days * 100:>8.2f}%"
              f"{min(rets) * 100:>7.1f}%{avg_days:>8.1f}{tp_n / len(rets) * 100:>6.1f}%"
              f"{sl_n / len(rets) * 100:>6.1f}%{to_n / len(rets) * 100:>6.1f}%")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][: args.sample]

    tri_trades = {label: [] for label, _ in RULES}
    combo_trades = {label: [] for label, _ in RULES}
    tri_yearly = {label: defaultdict(list) for label, _ in RULES}
    n_tri = n_combo = 0

    for code in picked:
        bars = _fetch_long(code, args.days)
        if not bars:
            continue
        arrays = _arrays(bars)
        length = len(arrays["closes"])
        if length < MIN_BARS + MAX_HOLD + 60:
            continue
        closes, dates = arrays["closes"], arrays["dates"]
        for index in range(MIN_BARS, length - MAX_HOLD):
            signal = triple_volume(arrays, index, require_ma60=True)
            if not signal:
                continue
            n_tri += 1
            start = max(0, index - DIVERGENCE_WINDOW + 1)
            div_new = bullish_divergence(
                arrays["lows"][start:index + 1],
                [arrays["dif"][start:index + 1], arrays["hist"][start:index + 1]],
                min_drop=0.0,
            )
            is_combo = div_new is not None
            n_combo += is_combo
            year = dates[index][:4]
            for label, rule in RULES:
                result = simulate(arrays, index, signal["signal_low"], rule)
                if result is None:
                    continue
                tri_trades[label].append(result)
                tri_yearly[label][year].append(result[0])
                if is_combo:
                    combo_trades[label].append(result)

    print(f"三倍量信号 {n_tri} 个，其中带底背离（改后口径）{n_combo} 个；成本按双边 {COST * 100:.2f}% 扣减")

    _report("【三倍量：出场规则对比（净收益）】", [(k, tri_trades[k]) for k, _ in RULES])
    _report("【三倍量 ∩ 底背离（改后口径）：出场规则对比（净收益）】", [(k, combo_trades[k]) for k, _ in RULES])

    # 最佳规则的年度稳定性
    best = max(RULES, key=lambda kv: (statistics.mean([r[0] for r in tri_trades[kv[0]]])
                                      if tri_trades[kv[0]] else -9))[0]
    print(f"\n【年度稳定性：{best}（三倍量全样本）】")
    years = sorted(tri_yearly[best])
    print(f"  {'年份':<8}{'样本':>8}{'胜率':>9}{'均收益':>10}")
    for year in years:
        rets = tri_yearly[best][year]
        if not rets:
            continue
        win = sum(1 for r in rets if r > 0) / len(rets) * 100
        print(f"  {year:<8}{len(rets):>8}{win:>8.1f}%{statistics.mean(rets) * 100:>9.2f}%")


if __name__ == "__main__":
    main()
