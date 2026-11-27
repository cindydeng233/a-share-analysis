"""并发上限与打分项取舍检验（只读研究脚本）。

用法：python research_score3.py --sample 1500
"""

from __future__ import annotations

import argparse
import statistics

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

    header = (f"{'组合':<30}{'成交':>7}{'总收益':>11}{'年化':>10}{'最大回撤':>11}"
              f"{'胜率':>9}{'每笔均':>10}{'同时持仓':>9}{'资金利用':>9}")
    print("\n【并发上限敏感性，止盈 +8% / 最长 20 日】")
    print(header)
    print("-" * len(header))
    groups = {
        "全部候选": trades,
        "分数 55~69": [t for t in trades if 55 <= t["score"] <= 69],
        "分数 70~84": [t for t in trades if 70 <= t["score"] <= 84],
    }
    for conc in (10, 15, 20, 30, 50):
        for label, sel in groups.items():
            run_portfolio(sel, calendar, cal_index, f"{label} 并发{conc}", "tp", conc)
        print()

    print("\n【去掉位置分：score3 = 结构 + 量能 + 确认（0~75）】")
    for t in trades:
        t["score3"] = t["struct"] + t["vol"] + t["conf"]
    print(header)
    print("-" * len(header))
    bands3 = [(0, 24), (25, 39), (40, 54), (55, 75)]
    for low, high in bands3:
        g = [t for t in trades if low <= t["score3"] <= high]
        if not g:
            continue
        r10 = statistics.mean([t["r10"] for t in g]) * 100
        w15 = sum(1 for t in g if t["m10"] >= 0.15) / len(g) * 100
        print(f"  score3 {low}~{high}: n={len(g)} 10日收益{r10:+.2f}% >=15% {w15:.1f}%")
    print()
    for low, high in bands3:
        g = [t for t in trades if low <= t["score3"] <= high]
        run_portfolio(g, calendar, cal_index, f"score3 {low}~{high}", "tp", 20)
    best = [t for t in trades if t["score3"] >= 55]
    run_portfolio(best, calendar, cal_index, "score3 >= 55", "tp", 20)


if __name__ == "__main__":
    main()
