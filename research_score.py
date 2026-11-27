"""统一候选池 + 打分流水线回测（只读研究脚本）。

硬门槛：突破 20 日箱体 + 20 日均成交额 >= 5000 万 + 近 250 日无 >=2 连跌停 + 量比在 [1, 5)
打分（各 0~25）：
  位置分  250 日分位的横截面排名（修正「64% 都算低位」的问题）
  结构分  底背离（最低价轴 + DIF或绿柱 + 无 0.99 阈值）与新鲜度
  量能分  量比倒 U 型分档
  确认分  承接 / 站上 MA5 / 站上 MA20 / DIF>DEA

用法：python research_score.py --sample 1500
"""

from __future__ import annotations

import argparse
import bisect
import heapq
import statistics
from collections import defaultdict
from pathlib import Path

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from research_divergence_volume import (
    DIVERGENCE_WINDOW, MIN_BARS, _arrays, _fetch_long, bullish_divergence,
)
from research_exit2 import simulate
from long_term_scan import _load_universe

MAX_HOLD = 20
CONCURRENT = 50
RULE = {"tp": 0.08, "hold": 20}
MIN_AMOUNT_WAN = 5000.0
MAX_LIMIT_DOWN_RUN = 1
LIMIT_DOWN_PCT = -0.095

BANDS = [(0, 39), (40, 54), (55, 69), (70, 84), (85, 100)]


def _rolling_max(arr, window):
    out = np.full(len(arr), np.nan)
    if len(arr) >= window:
        out[window - 1:] = sliding_window_view(arr, window).max(axis=1)
    return out


def _rolling_max_prev(arr, window):
    '''out[i] = max(arr[i-window:i])，不含当日，与 daily_pick.BOX_LOOKBACK 口径一致。'''
    out = np.full(len(arr), np.nan)
    if len(arr) > window:
        out[window:] = sliding_window_view(arr, window + 1)[:, :window].max(axis=1)
    return out


def _rolling_mean(arr, window):
    out = np.full(len(arr), np.nan)
    if len(arr) >= window:
        out[window - 1:] = sliding_window_view(arr, window).mean(axis=1)
    return out


def _limit_down_run(closes):
    n = len(closes)
    run = np.zeros(n)
    for i in range(1, n):
        if closes[i - 1] > 0 and closes[i] / closes[i - 1] - 1 <= LIMIT_DOWN_PCT:
            run[i] = run[i - 1] + 1
    return run


def _prep(bars):
    data = _arrays(bars)
    closes = np.asarray(data["closes"], dtype=float)
    n = len(closes)
    if n < MIN_BARS + MAX_HOLD + 60:
        return None
    highs = np.asarray(data["highs"], dtype=float)
    lows = np.asarray(data["lows"], dtype=float)
    opens = np.asarray(data["opens"], dtype=float)
    volumes = np.asarray(data["volumes"], dtype=float)
    dif = np.asarray(data["dif"], dtype=float)
    dea = np.asarray(data["dea"], dtype=float)
    hist = np.asarray(data["hist"], dtype=float)
    safe = np.where(closes > 0, closes, 1.0)
    if n >= 250:
        pos250 = np.full(n, np.nan)
        pos250[249:] = ((sliding_window_view(closes, 250) <= closes[249:, None])
                        .sum(axis=1) / 250 * 100)
    else:
        pos250 = np.full(n, 100.0)
    return {
        "dates": data["dates"], "opens": opens, "highs": highs, "lows": lows,
        "closes": closes, "volumes": volumes, "dif": dif, "dea": dea, "hist": hist,
        "box_high": _rolling_max_prev(highs, 20),
        "amount": _rolling_mean(volumes * 100 * safe / 10000, 20),
        "ma5": _rolling_mean(closes, 5),
        "ma20": _rolling_mean(closes, 20),
        "pos250": pos250,
        "limit_run250": np.where(
            np.isnan(_rolling_max(_limit_down_run(closes), 250)), 0.0,
            _rolling_max(_limit_down_run(closes), 250)) if n >= 250 else _limit_down_run(closes),

    }


def evaluate(d, i, vr, pool, code):
    """对单个候选打分并计算前瞻指标。"""
    if pool:
        cs = bisect.bisect_right(pool, float(d["pos250"][i])) / len(pool) * 100
    else:
        cs = 50.0
    score_pos = 25 if cs <= 10 else 20 if cs <= 20 else 15 if cs <= 30 else 8 if cs <= 50 else 0
    start = max(0, i - DIVERGENCE_WINDOW + 1)
    div = bullish_divergence(list(d["lows"][start:i + 1]),
                             [list(d["dif"][start:i + 1]), list(d["hist"][start:i + 1])],
                             min_drop=0.0)
    if div is None:
        score_struct = 0
    elif div["age"] <= 10:
        score_struct = 25
    elif div["age"] <= 20:
        score_struct = 20
    else:
        score_struct = 12

    score_vol = 12 if vr < 2 else 25 if vr < 3 else 8

    amplitude = d["highs"][i] - d["lows"][i]
    shadow = min(d["opens"][i], d["closes"][i]) - d["lows"][i]
    score_conf = 0
    if d["closes"][i] > d["opens"][i] or (amplitude > 0 and shadow >= amplitude / 3):
        score_conf += 10
    if d["closes"][i] > d["ma5"][i]:
        score_conf += 5
    if d["closes"][i] > d["ma20"][i]:
        score_conf += 5
    if d["dif"][i] > d["dea"][i]:
        score_conf += 5

    total = score_pos + score_struct + score_vol + score_conf
    closes, highs, lows = d["closes"], d["highs"], d["lows"]
    m10 = float(highs[i + 1:i + 11].max()) / closes[i] - 1
    m20 = float(highs[i + 1:i + 21].max()) / closes[i] - 1
    dd = float(lows[i + 1:i + 21].min()) / closes[i] - 1
    r10 = closes[i + 10] / closes[i] - 1
    return {"date": d["dates"][i], "code": code, "index": i, "score": total,
                   "m10": m10, "m20": m20, "dd": dd, "r10": r10,
                   "pos": score_pos, "struct": score_struct, "vol": score_vol, "conf": score_conf}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][:args.sample]

    pos_by_date = defaultdict(list)
    cands = []          # 候选：(日期, 打分, 前赡指标)
    stock_years = 0.0
    n_bar = n_box = n_amount = n_limit = n_vol = 0

    for code in picked:
        bars = _fetch_long(code, args.days)
        if not bars:
            continue
        d = _prep(bars)
        if d is None:
            continue
        n = len(d["closes"])
        lo, hi = MIN_BARS, n - MAX_HOLD
        stock_years += (hi - lo) / 244
        for i in range(lo, n):
            if not np.isnan(d["pos250"][i]) and i >= 249:
                pos_by_date[d["dates"][i]].append(float(d["pos250"][i]))

        for i in range(lo, hi):
            n_bar += 1
            box = d["box_high"][i]
            if np.isnan(box) or d["closes"][i] <= box:
                continue
            n_box += 1
            if np.isnan(d["amount"][i]) or d["amount"][i] < MIN_AMOUNT_WAN:
                continue
            n_amount += 1
            if d["limit_run250"][i] > MAX_LIMIT_DOWN_RUN:
                continue
            n_limit += 1
            avg5 = float(np.mean(d["volumes"][i - 5:i]))
            if avg5 <= 0:
                continue
            vr = float(d["volumes"][i]) / avg5
            if vr < 1.0 or vr >= 5.0:
                continue
            n_vol += 1
            cands.append((d, i, vr, code))

    print(f"\n窗口 {len(picked)} 只、约 {stock_years:.0f} 股票·年")
    print(f"漏斗：K线 {n_bar} → 突破箱体 {n_box} → 成交额达标 {n_amount} → 无连跌停 {n_limit} → 量比[1,5) {n_vol}")

    sorted_pos = {date: sorted(values) for date, values in pos_by_date.items()}
    pos_by_date.clear()

    scored = []
    for d, i, vr, code in cands:
        pool = sorted_pos.get(d["dates"][i])
        if pool:
            cs = bisect.bisect_right(pool, float(d["pos250"][i])) / len(pool) * 100
        else:
            cs = 50.0
        score_pos = 25 if cs <= 10 else 20 if cs <= 20 else 15 if cs <= 30 else 8 if cs <= 50 else 0

        scored.append(evaluate(d, i, vr, pool, code))

    print(f"打分候选 {len(scored)} 个（{len(scored) / stock_years:.3f} 次/股年）")

    header = (f"\n{'分数档':<16}{'样本':>8}{'次/股年':>10}{'>=5%':>8}{'>=15%':>8}"
              f"{'10日最大涨':>11}{'10日收益':>10}{'20日最大涨':>11}{'均回撤':>9}")
    print(header)
    print("-" * len(header))
    groups = {}
    for low, high in BANDS:
        g = [r for r in scored if low <= r["score"] <= high]
        groups[f"{low}~{high}"] = g
        if not g:
            print(f"{f'{low}~{high} 分':<16}{'0':>8}")
            continue
        m10 = np.array([r["m10"] for r in g])
        m20 = np.array([r["m20"] for r in g])
        dd = np.array([r["dd"] for r in g])
        r10 = np.array([r["r10"] for r in g])
        print(f"{f'{low}~{high} 分':<16}{len(g):>8}{len(g) / stock_years:>10.3f}"
              f"{(m10 >= 0.05).mean() * 100:>7.1f}%{(m10 >= 0.15).mean() * 100:>7.1f}%"
              f"{m10.mean() * 100:>10.2f}%{r10.mean() * 100:>9.2f}%"
              f"{m20.mean() * 100:>10.2f}%{dd.mean() * 100:>8.2f}%")
    print("\n  对照：全市场基线 >=5% 49.8%、>=15% 13.9%、10日最大涨 7.88%、10日收益 +0.61%、均回撤 -8.46%")

    # 各分项单独看
    print("\n【各分项单独的分层表现（10日收益 / >=15%）】")
    for key, label in (("pos", "位置分"), ("struct", "结构分"), ("vol", "量能分"), ("conf", "确认分")):
        line = f"  {label}: "
        for value in sorted({r[key] for r in scored}):
            g = [r for r in scored if r[key] == value]
            if len(g) < 30:
                continue
            r10 = statistics.mean([r["r10"] for r in g]) * 100
            w15 = sum(1 for r in g if r["m10"] >= 0.15) / len(g) * 100
            line += f"[{value}分 n={len(g)} 收益{r10:+.2f}% ≥15%{w15:.1f}%] "
        print(line)

    # 顶档组合资金曲线
    top = [r for r in scored if r["score"] >= 70]
    if top:
        print(f"\n【分数 >= 70 的组合资金曲线】最多持有 {CONCURRENT} 只，出场 止盈 +8% / 最长 20 日")
        details = []
        by_code = defaultdict(list)
        for r in top:
            by_code[r["code"]].append(r["index"])
        for code, idxs in by_code.items():
            d = _prep(_fetch_long(code, args.days))
            closes, dates = d["closes"], d["dates"]
            for i in idxs:
                res = simulate(d, i, RULE)
                if res is None:
                    continue
                ret, held, _ = res
                deltas = [(dates[p], (closes[p] - closes[p - 1]) / closes[i]) for p in range(i + 1, i + held)]
                details.append((dates[i], dates[i + held], ret, deltas, closes[i + held - 1] / closes[i] - 1, code))
        details.sort(key=lambda t: t[0])
        calendar = sorted({x for t in details for x in (t[0], t[1])})
        cal_index = {x: k for k, x in enumerate(calendar)}
        heap, open_codes, accepted = [], set(), []
        for entry_date, exit_date, ret, deltas, mark, code in details:
            ei = cal_index[entry_date]
            while heap and heap[0][0] <= ei:
                _, done = heapq.heappop(heap)
                open_codes.discard(done)
            if len(heap) >= CONCURRENT or code in open_codes:
                continue
            heapq.heappush(heap, (cal_index[exit_date], code))
            open_codes.add(code)
            accepted.append((entry_date, exit_date, ret, deltas, mark))
        pnl, rets = defaultdict(float), []
        notional = 1.0 / CONCURRENT
        for entry_date, exit_date, ret, deltas, mark in accepted:
            for date, delta in deltas:
                pnl[date] += notional * delta
            pnl[exit_date] += notional * (ret - mark)
            rets.append(ret)
        equity, peak, max_dd = 1.0, 1.0, 0.0
        for date in calendar:
            equity += pnl.get(date, 0.0)
            peak = max(peak, equity)
            max_dd = min(max_dd, equity / peak - 1)
        years = len(calendar) / 244
        total = equity - 1
        annual = ((1 + total) ** (1 / years) - 1) * 100 if years > 0 and total > -1 else -100.0
        wins = [r for r in rets if r > 0]
        print(f"  成交 {len(accepted)} 笔，总收益 {total * 100:.1f}%，年化 {annual:.1f}%，"
              f"最大回撤 {max_dd * 100:.1f}%，胜率 {len(wins) / len(rets) * 100:.1f}%，"
              f"每笔均 {statistics.mean(rets) * 100:+.2f}%")
        by_year = defaultdict(list)
        for entry_date, exit_date, ret, _d, _m in accepted:
            by_year[entry_date[:4]].append(ret)
        print("  分年度均收益：" + "  ".join(
            f"{y}:{statistics.mean(v) * 100:+.2f}%" for y, v in sorted(by_year.items())))


if __name__ == "__main__":
    main()
