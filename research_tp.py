"""止盈阈值 × 持有期扫描（只读研究脚本）。

两个池子跑同一套出场规则：
  A 三倍量（bottom_volume 完整口径）
  B 箱体上方 + 量比[1,3) + 有承接 + 尚未走强（未站上 MA5 且未金叉）

用法：python research_tp.py --sample 1500
"""

from __future__ import annotations

import argparse
import statistics
from collections import defaultdict

import numpy as np

from research_divergence_volume import MIN_BARS, _fetch_long, triple_volume
from research_exit2 import COST, simulate
from research_score import _prep
from long_term_scan import _load_universe

HORIZON = 20
TP_LEVELS = [0.02, 0.03, 0.04, 0.05, 0.06, 0.08, 0.10, 0.12, 0.15, 0.20]
TP_RULES = [(f"止盈 +{int(t * 100)}% / 最长20日", {"tp": t, "hold": HORIZON}) for t in TP_LEVELS]
CELL_RULES = [("上限20日", {"hold": HORIZON})] + TP_RULES
TP5_RULES = [(f"+5% 止盈 / 最长{h}日", {"tp": 0.05, "hold": h}) for h in (1, 2, 3, 5, 10, 20)]
PURE_RULES = [(f"无止盈 / 持有{h}日", {"hold": h}) for h in (1, 3, 5, 10, 20)]
ALL_RULES = CELL_RULES + TP5_RULES + PURE_RULES


def conf_score(d, i):
    closes, opens, highs, lows = d["closes"], d["opens"], d["highs"], d["lows"]
    amplitude = highs[i] - lows[i]
    shadow = min(opens[i], closes[i]) - lows[i]
    score = 0
    if closes[i] > opens[i] or (amplitude > 0 and shadow >= amplitude / 3):
        score += 10
    if closes[i] > d["ma5"][i]:
        score += 5
    if closes[i] > d["ma20"][i]:
        score += 5
    if d["dif"][i] > d["dea"][i]:
        score += 5
    return score


def scan_pools(d):
    """返回 (三倍量下标列表, 回踩未走强下标列表)。"""
    n = len(d["closes"])
    pool_a, pool_b = [], []
    for i in range(MIN_BARS, n - HORIZON):
        if triple_volume(d, i, require_ma60=True):
            pool_a.append(i)
        avg5 = float(np.mean(d["volumes"][i - 5:i]))
        if avg5 <= 0:
            continue
        vr = float(d["volumes"][i]) / avg5
        box = d["box_high"][i]
        if np.isnan(box) or d["closes"][i] <= box:
            continue
        if not (1.0 <= vr < 3.0):
            continue
        if conf_score(d, i) <= 15:
            pool_b.append(i)
    return pool_a, pool_b


def _row(label, records):
    if not records:
        return f"{label:<26}{'0':>7}"
    rets = [r[0] for r in records]
    days = [r[1] for r in records]
    reasons = [r[2] for r in records]
    wins = [x for x in rets if x > 0]
    tp_n = sum(1 for r in reasons if "止盈" in r)
    tail = sum(1 for x in rets if x <= -0.10) / len(rets) * 100
    return (f"{label:<26}{len(rets):>7}{len(wins) / len(rets) * 100:>8.1f}%"
            f"{statistics.mean(rets) * 100:>9.2f}%{statistics.median(rets) * 100:>9.2f}%"
            f"{tp_n / len(rets) * 100:>9.1f}%{statistics.mean(days):>9.1f}{tail:>9.1f}%")


HEADER = (f"{'规则':<26}{'样本':>7}{'胜率':>9}{'均收益':>10}{'中位':>10}"
          f"{'止盈触发':>10}{'持有天':>9}{'亏>10%':>9}")


def _table(title, rules, pools, note=""):
    print(f"\n{title}")
    if note:
        print(f"  {note}")
    for pool_name, records_by_label in pools:
        print(f"\n  【{pool_name}】")
        print("  " + HEADER)
        print("  " + "-" * len(HEADER))
        for label, _ in rules:
            print("  " + _row(label, records_by_label[label]))


def ceiling(pool_records):
    """N 日内最高点相对信号日收盘的分布。"""
    out = []
    for k, n in enumerate((5, 10, 20)):
        vals = np.array([r[k] for r in pool_records])
        out.append((n, vals.mean() * 100, float(np.median(vals)) * 100,
                    [(v, (vals >= v).mean() * 100) for v in (0.03, 0.05, 0.08, 0.10, 0.15)]))
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][:args.sample]

    pools = {"三倍量": defaultdict(list), "回踩未走强": defaultdict(list)}
    ceilings = {"三倍量": [], "回踩未走强": []}
    n_a = n_b = n_stock = 0
    for code in picked:
        bars = _fetch_long(code, args.days)
        if not bars:
            continue
        d = _prep(bars)
        if d is None:
            continue
        n_stock += 1
        pool_a, pool_b = scan_pools(d)
        n_a += len(pool_a)
        n_b += len(pool_b)
        closes, highs = d["closes"], d["highs"]
        for name, idxs in (("三倍量", pool_a), ("回踩未走强", pool_b)):
            for i in idxs:
                ceilings[name].append([
                    float(highs[i + 1:i + 1 + n].max()) / closes[i] - 1 for n in (5, 10, 20)
                ])
                for label, rule in ALL_RULES:
                    res = simulate(d, i, rule)
                    if res:
                        pools[name][label].append(res)

    print(f"\n有效股票 {n_stock} 只；三倍量信号 {n_a} 个，回踩未走强信号 {n_b} 个")

    print("\n【理论上限：信号日后 N 日内的最高点（相对信号日收盘，未扣成本）】")
    for name in pools:
        print(f"\n  【{name}】")
        print(f"  {'窗口':<8}{'均最高':>9}{'中位':>9}"
              f"{'≥3%':>9}{'≥5%':>9}{'≥8%':>9}{'≥10%':>9}{'≥15%':>9}")
        for n, mean, med, hits in ceiling(ceilings[name]):
            line = f"  {f'{n}日':<8}{mean:>8.2f}%{med:>8.2f}%"
            line += "".join(f"{h:>8.1f}%" for _, h in hits)
            print(line)

    _table("【A. 止盈阈值扫描（最长持有 20 日）】", CELL_RULES,
           [(k, v) for k, v in pools.items()],
           note=f"成本双边 {COST * 100:.2f}%，扣成本后")

    _table("【B. 止盈 +5% × 持有期上限】", TP5_RULES,
           [(k, v) for k, v in pools.items()])
    _table("【C. 无止盈 × 持有期上限（裸持有基准）】", PURE_RULES,
           [(k, v) for k, v in pools.items()])


if __name__ == "__main__":
    main()
