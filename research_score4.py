"""「刚突破 vs 已走强」买点检验（只读研究脚本）。

用法：python research_score4.py --sample 1500
"""

from __future__ import annotations

import argparse
import statistics

import numpy as np

from long_term_scan import _load_universe
from research_score2 import collect, run_portfolio


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][:args.sample]
    trades, calendar, cal_index = collect(picked, args.days)
    print(f"\n样本 {len(picked)} 只，候选 {len(trades)} 个")

    groups = {
        "确认分15 刚突破未走强": [t for t in trades if t["conf"] <= 15],
        "确认分20 部分确认": [t for t in trades if t["conf"] == 20],
        "确认分25 全确认(站上MA5+MA20+金叉)": [t for t in trades if t["conf"] == 25],
        "确认分15 且 量比<3": [t for t in trades if t["conf"] <= 15 and t["vol"] != 8],
        "确认分15 且 底背离": [t for t in trades if t["conf"] <= 15 and t["struct"] > 0],
    }
    header = (f"{'分组':<36}{'样本':>8}{'>=5%':>8}{'>=15%':>8}{'10日收益':>10}"
              f"{'20日收益':>10}{'20日均回撤':>11}")
    print("\n【买点结构分层（信号日收盘买入的前瞻统计）】")
    print(header)
    print("-" * len(header))
    for label, g in groups.items():
        if len(g) < 20:
            print(f"{label:<36}{len(g):>8}  (样本不足)")
            continue
        m10 = np.array([t["m10"] for t in g])
        r10 = np.array([t["r10"] for t in g])
        r20 = np.array([t["seg"][20] - 1 for t in g])
        dd = np.array([float(np.min(t["seg"][:21])) - 1 for t in g])
        print(f"{label:<36}{len(g):>8}{(m10 >= 0.05).mean() * 100:>7.1f}%"
              f"{(m10 >= 0.15).mean() * 100:>7.1f}%{r10.mean() * 100:>9.2f}%"
              f"{r20.mean() * 100:>9.2f}%{dd.mean() * 100:>10.2f}%")

    print("\n【组合曲线，止盈 +8% / 最长 20 日 / 并发 15】")
    header2 = (f"{'组合':<30}{'成交':>7}{'总收益':>11}{'年化':>10}{'最大回撤':>11}"
               f"{'胜率':>9}{'每笔均':>10}{'同时持仓':>9}{'资金利用':>9}")
    print(header2)
    print("-" * len(header2))
    best = None
    for label, g in groups.items():
        res = run_portfolio(g, calendar, cal_index, label, "tp", 15)
        if res and label == "确认分15 刚突破未走强":
            best = res
    print("\n【对照】")
    run_portfolio(trades, calendar, cal_index, "全部候选", "tp", 15)
    if best:
        print("\n【确认分15 刚突破未走强（止盈版）分年度均收益】")
        print("  " + "  ".join(f"{y}:{statistics.mean(v) * 100:+.2f}%"
                               for y, v in sorted(best["by_year"].items())))


if __name__ == "__main__":
    main()
