"""把单笔规则拼成组合资金曲线，看年化与最大回撤（只读研究脚本）。

单笔平均收益回答不了「这套东西到底能不能用」。这一轮按固定仓位模拟整段历史：
最多同时持有 CONCURRENT 只、每只占 1/CONCURRENT 仓位，超出容量或同一只股票
已有持仓时跳过该信号。逐日 mark-to-market 得到资金曲线。

用法：
    python research_portfolio.py --sample 1500
    python research_portfolio.py --sample 1500 --combo
"""

from __future__ import annotations

import argparse
import heapq
import statistics
from collections import defaultdict

from research_divergence_volume import (
    DIVERGENCE_WINDOW, MIN_BARS, _arrays, _fetch_long, bullish_divergence, triple_volume,
)
from research_exit2 import simulate
from long_term_scan import _load_universe

MAX_HOLD = 20
CONCURRENT = 50        # 最多同时持有

RULES: list[tuple[str, dict]] = [
    ("持有 20 天（不操作基准）", {"hold": 20}),
    ("持有 10 天", {"hold": 10}),
    ("止盈 +8%", {"tp": 0.08, "hold": 20}),
    ("止盈 +10%", {"tp": 0.10, "hold": 20}),
    ("止盈 +12%", {"tp": 0.12, "hold": 20}),
    ("止盈 +15%", {"tp": 0.15, "hold": 20}),
    ("止盈 +10% + 止损 -15%", {"tp": 0.10, "sl": 0.15, "hold": 20}),
    ("止盈 +10% + 保本(+6%)", {"tp": 0.10, "breakeven": 0.06, "hold": 20}),
    ("止盈 +10% + 最长持有 10 天", {"tp": 0.10, "hold": 10}),
    ("止盈 +15% + 最长持有 10 天", {"tp": 0.15, "hold": 10}),
]


def _curve(pnl_by_date: dict, calendar: list[str]) -> tuple[float, float, float]:
    """返回 (累计收益, 最大回撤, 日收益波动)。"""
    equity, peak, max_dd = 1.0, 1.0, 0.0
    daily = []
    for date in calendar:
        pnl = pnl_by_date.get(date, 0.0)
        daily.append(pnl)
        equity += pnl
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1)
    return equity - 1, max_dd, statistics.pstdev(daily)


def _annualized(total: float, days: int) -> float:
    if days <= 0 or total <= -1:
        return -100.0
    return ((1 + total) ** (244 / days) - 1) * 100


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    parser.add_argument("--combo", action="store_true", help="只统计带底背离（改后口径）的信号")
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][: args.sample]

    # 每笔交易存成 (品种, 入场日历日, 出场日历日, 净收益率, 逐日收盘比值路径)
    store: dict[str, list[tuple]] = {label: [] for label, _ in RULES}
    calendar_set: set[str] = set()

    for code in picked:
        bars = _fetch_long(code, args.days)
        if not bars:
            continue
        arrays = _arrays(bars)
        length = len(arrays["closes"])
        if length < MIN_BARS + MAX_HOLD + 60:
            continue
        dates, closes = arrays["dates"], arrays["closes"]
        calendar_set.update(dates)
        for index in range(MIN_BARS, length - MAX_HOLD):
            if not triple_volume(arrays, index, require_ma60=True):
                continue
            if args.combo:
                start = max(0, index - DIVERGENCE_WINDOW + 1)
                if bullish_divergence(arrays["lows"][start:index + 1],
                                      [arrays["dif"][start:index + 1], arrays["hist"][start:index + 1]],
                                      min_drop=0.0) is None:
                    continue
            entry_price = closes[index]
            for label, rule in RULES:
                result = simulate(arrays, index, rule)
                if result is None:
                    continue
                ret, held, _reason = result
                # 逐日「增量」收益：资金曲线是水平值，不能把每日浮盈当累计收益加总
                deltas = [(dates[pos], (closes[pos] - closes[pos - 1]) / entry_price)
                          for pos in range(index + 1, index + held)]
                final_mark = closes[index + held - 1] / entry_price - 1
                store[label].append((code, dates[index], dates[index + held], ret, deltas, final_mark))

    # 基准：同一股票池等权买入持有（等权、期初建仓、期末平仓）
    bench_curve: dict[str, float] = defaultdict(float)
    bench_codes = 0
    for code in picked:
        bars = _fetch_long(code, args.days)
        if not bars:
            continue
        arrays = _arrays(bars)
        length = len(arrays["closes"])
        if length < MIN_BARS + MAX_HOLD + 60:
            continue
        bench_codes += 1
        closes, dates = arrays["closes"], arrays["dates"]
        base = closes[MIN_BARS]
        for pos in range(MIN_BARS + 1, length):
            bench_curve[dates[pos]] += (closes[pos] - closes[pos - 1]) / base
        bench_curve[dates[length - 1]] += 0.0

    calendar = sorted(calendar_set)
    cal_index = {date: pos for pos, date in enumerate(calendar)}
    print(f"日历 {len(calendar)} 个交易日（{calendar[0]} ~ {calendar[-1]}），"
          f"仓位上限 {CONCURRENT} 只，{'仅底背离组合' if args.combo else '三倍量全样本'}")

    if bench_codes:
        scale = 1.0 / bench_codes
        equity, peak, max_dd = 1.0, 1.0, 0.0
        for date in calendar:
            equity += bench_curve.get(date, 0.0) * scale
            peak = max(peak, equity)
            max_dd = min(max_dd, equity / peak - 1)
        print(f"[基准] 同池等权买入持有：总收益 {(equity - 1) * 100:.1f}%，"
              f"年化 {_annualized(equity - 1, len(calendar)):.1f}%，最大回撤 {max_dd * 100:.1f}%（{bench_codes} 只）")
        print("  注：基准是全仓买入持有，上面的规则是 1/50 仓位分散持有，两者仓位口径不同，只作方向参考")

    header = (f"\n{'规则':<30}{'成交':>7}{'被跳过':>8}{'均持有':>8}{'总收益':>10}{'年化':>9}"
              f"{'最大回撤':>10}{'日波动':>9}{'盈亏比':>8}")
    print(header)
    print("-" * len(header))
    for label, _ in RULES:
        trades = sorted(store[label], key=lambda t: t[1])
        heap: list[tuple[int, str]] = []
        open_codes: set[str] = set()
        accepted: list[tuple] = []
        skipped = 0
        for code, entry_date, exit_date, ret, deltas, final_mark in trades:
            ei = cal_index[entry_date]
            while heap and heap[0][0] <= ei:
                _, done_code = heapq.heappop(heap)
                open_codes.discard(done_code)
            if len(heap) >= CONCURRENT or code in open_codes:
                skipped += 1
                continue
            heapq.heappush(heap, (cal_index[exit_date], code))
            open_codes.add(code)
            accepted.append((entry_date, exit_date, ret, deltas, final_mark))
        if not accepted:
            print(f"{label:<30}{'0':>7}")
            continue
        pnl_by_date: dict[str, float] = defaultdict(float)
        notional = 1.0 / CONCURRENT
        rets, held_days = [], []
        for entry_date, exit_date, ret, deltas, final_mark in accepted:
            for date, delta in deltas:
                pnl_by_date[date] += notional * delta
            # 出场日把「按收盘计的浮盈」换成「按实际成交价计的已实现收益」
            pnl_by_date[exit_date] += notional * (ret - final_mark)
            rets.append(ret)
            held_days.append(cal_index[exit_date] - cal_index[entry_date])
        total, max_dd, vol = _curve(pnl_by_date, calendar)
        wins = [r for r in rets if r > 0]
        losses = [r for r in rets if r <= 0]
        pl = statistics.mean(wins) / abs(statistics.mean(losses)) if wins and losses else 0.0
        print(f"{label:<30}{len(accepted):>7}{skipped:>8}{statistics.mean(held_days):>8.1f}"
              f"{total * 100:>9.1f}%{_annualized(total, len(calendar)):>8.1f}%"
              f"{max_dd * 100:>9.1f}%{vol * 100:>8.2f}%{pl:>8.2f}")


if __name__ == "__main__":
    main()
