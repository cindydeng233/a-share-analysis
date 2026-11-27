"""打分制增益检验（只读研究脚本）。

回答三个问题：
  1. 分数档的组合表现是否单调？
  2. 高分的超额收益来自「打分」还是来自「候选池 + 止盈」？
  3. 组合资金利用率多少（决定回撤是否被低估）？

用法：python research_score2.py --sample 1500
"""

from __future__ import annotations

import argparse
import heapq
import statistics
from collections import defaultdict

import numpy as np

from research_divergence_volume import MIN_BARS, _fetch_long
from research_exit2 import COST, simulate
from long_term_scan import _load_universe
from research_score import (
    BANDS, CONCURRENT, MAX_HOLD, MAX_LIMIT_DOWN_RUN, MIN_AMOUNT_WAN, _prep, evaluate,
)

RULE_TP = {"tp": 0.08, "hold": MAX_HOLD}


def scan(d):
    """与 research_score.main 一致的硬门槛。"""
    n = len(d["closes"])
    for i in range(MIN_BARS, n - MAX_HOLD):
        box = d["box_high"][i]
        if np.isnan(box) or d["closes"][i] <= box:
            continue
        if np.isnan(d["amount"][i]) or d["amount"][i] < MIN_AMOUNT_WAN:
            continue
        if d["limit_run250"][i] > MAX_LIMIT_DOWN_RUN:
            continue
        avg5 = float(np.mean(d["volumes"][i - 5:i]))
        if avg5 <= 0:
            continue
        vr = float(d["volumes"][i]) / avg5
        if vr < 1.0 or vr >= 5.0:
            continue
        yield i, vr


def collect(codes, days):
    """第一遍取横截面分位样本，第二遍打分并记录价格路径。"""
    pos_by_date = defaultdict(list)
    calendar = set()
    ok_codes = []
    for code in codes:
        bars = _fetch_long(code, days)
        if not bars:
            continue
        d = _prep(bars)
        if d is None:
            continue
        ok_codes.append(code)
        dates = d["dates"]
        calendar.update(dates)
        n = len(dates)
        for i in range(MIN_BARS, n):
            if i >= 249 and not np.isnan(d["pos250"][i]):
                pos_by_date[dates[i]].append(float(d["pos250"][i]))
    sorted_pos = {date: sorted(v) for date, v in pos_by_date.items()}
    calendar = sorted(calendar)
    cal_index = {date: k for k, date in enumerate(calendar)}

    trades = []
    for code in ok_codes:
        d = _prep(_fetch_long(code, days))
        closes, dates = d["closes"], d["dates"]
        for i, vr in scan(d):
            row = evaluate(d, i, vr, sorted_pos.get(dates[i]), code)
            res = simulate(d, i, RULE_TP)
            if res is None:
                continue
            ret_tp, held_tp, reason = res
            path = dates[i:i + MAX_HOLD + 1]
            seg = closes[i:i + MAX_HOLD + 1] / closes[i]
            trades.append({
                "code": code, "path": path, "seg": seg,
                "held_tp": held_tp, "ret_tp": ret_tp, "reason": reason,
                "ret_hold": float(seg[MAX_HOLD]) - 1 - COST,
                "score": row["score"], "pos": row["pos"], "struct": row["struct"],
                "vol": row["vol"], "conf": row["conf"],
                "m10": row["m10"], "r10": row["r10"],
            })
    return trades, calendar, cal_index


def run_portfolio(trades, calendar, cal_index, label, mode="tp", concurrent=CONCURRENT):
    """mode: 'tp' 止盈+8%/最长20日；'hold' 纯持有20日。"""
    rows = []
    for t in trades:
        held = t["held_tp"] if mode == "tp" else MAX_HOLD
        ret = t["ret_tp"] if mode == "tp" else t["ret_hold"]
        path = t["path"][:held + 1]
        rows.append((cal_index[t["path"][0]], cal_index[path[-1]], ret, path,
                     t["seg"][:held + 1], t["code"]))
    rows.sort(key=lambda r: r[0])

    heap, open_codes, accepted = [], set(), []
    for e_ci, x_ci, ret, path, seg, code in rows:
        while heap and heap[0][0] <= e_ci:
            _, done = heapq.heappop(heap)
            open_codes.discard(done)
        if len(heap) >= concurrent or code in open_codes:
            continue
        heapq.heappush(heap, (x_ci, code))
        open_codes.add(code)
        accepted.append((e_ci, x_ci, ret, path, seg))

    if not accepted:
        print(f"{label:<30}{'0':>7}")
        return None
    first, last = min(a[0] for a in accepted), max(a[1] for a in accepted)
    span = last - first + 1
    pnl = np.zeros(span)
    occ = np.zeros(span)
    notional = 1.0 / concurrent
    rets = []
    for e_ci, x_ci, ret, path, seg in accepted:
        for k in range(1, len(seg) - 1):
            ci = cal_index[path[k]] - first
            pnl[ci] += notional * (seg[k] - seg[k - 1])
            occ[ci] += 1
        pnl[x_ci - first] += notional * (ret - (seg[-2] if len(seg) > 1 else 1.0) + 1.0)
        occ[x_ci - first] += 1
        rets.append(ret)
    equity = 1.0 + np.cumsum(pnl)
    peak = np.maximum.accumulate(equity)
    max_dd = float((equity / peak - 1).min())
    years = span / 244
    total = float(equity[-1]) - 1.0
    annual = ((1 + total) ** (1 / years) - 1) * 100 if years > 0 and total > -1 else -100.0
    wins = [r for r in rets if r > 0]
    util = occ.mean() / concurrent * 100
    print(f"{label:<30}{len(accepted):>7}{total * 100:>10.1f}%{annual:>9.1f}%"
          f"{max_dd * 100:>10.1f}%{len(wins) / len(rets) * 100:>8.1f}%"
          f"{statistics.mean(rets) * 100:>9.2f}%{occ.mean():>9.1f}{util:>8.1f}%")
    by_year = defaultdict(list)
    for e_ci, x_ci, ret, _p, _s in accepted:
        by_year[calendar[e_ci][:4]].append(ret)
    return {"accepted": accepted, "by_year": by_year, "calendar": calendar}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][:args.sample]
    trades, calendar, cal_index = collect(picked, args.days)
    print(f"\n样本 {len(picked)} 只，候选 {len(trades)} 个，交易日 {len(calendar)} 个")

    header = (f"{'组合':<30}{'成交':>7}{'总收益':>11}{'年化':>10}{'最大回撤':>11}"
              f"{'胜率':>9}{'每笔均':>10}{'同时持仓':>9}{'资金利用':>9}")
    print(f"\n【止盈 +8% / 最长 20 日，并发上限 {CONCURRENT} 只】")
    print(header)
    print("-" * len(header))
    all_tp = run_portfolio(trades, calendar, cal_index, "全部候选", "tp")
    band_res = {}
    for low, high in BANDS:
        g = [t for t in trades if low <= t["score"] <= high]
        band_res[f"{low}~{high}"] = run_portfolio(g, calendar, cal_index, f"分数 {low}~{high}", "tp")
    top = [t for t in trades if t["score"] >= 70]
    run_portfolio(top, calendar, cal_index, "分数 >= 70", "tp")
    mid = [t for t in trades if 40 <= t["score"] < 70]
    run_portfolio(mid, calendar, cal_index, "分数 40~69", "tp")

    print("\n【同一批候选，出场改成「纯持有 20 日、不止盈」】")
    print(header)
    print("-" * len(header))
    run_portfolio(trades, calendar, cal_index, "全部候选", "hold")
    for low, high in BANDS:
        g = [t for t in trades if low <= t["score"] <= high]
        run_portfolio(g, calendar, cal_index, f"分数 {low}~{high}", "hold")
    run_portfolio(top, calendar, cal_index, "分数 >= 70", "hold")

    if all_tp:
        print("\n【全部候选（止盈版）分年度均收益】")
        print("  " + "  ".join(f"{y}:{statistics.mean(v) * 100:+.2f}%"
                               for y, v in sorted(all_tp["by_year"].items())))
    if band_res.get("70~84"):
        print("\n【分数 70~84（止盈版）分年度均收益】")
        print("  " + "  ".join(f"{y}:{statistics.mean(v) * 100:+.2f}%"
                               for y, v in sorted(band_res["70~84"]["by_year"].items())))


if __name__ == "__main__":
    main()
