"""通达信「小平台整理 + 一阳穿线」选股公式回测（只读研究脚本）。

公式翻译（用户提供）：
  D1: REF(L,2) < REF(MA5/10/20/30,2) 且 实体幅度在 [-1%, 1%]
  D2: REF(L,1) < REF(MA5/10/20/30,1) 且 实体幅度在 [-1%, 1%]
  D3: C>MA5 且 C>MA10 且 L<MA5 且 L<MA10 且 涨幅 [4%,7%]
      且 C>O 且 (H-C)/MAX(C-O,1e-4) < 0.25
  XG: D1 AND D2 AND D3

回答四个问题：
  1. XG 的前瞻统计能否跑赢全市场基线？
  2. 补一个量能条件会不会更好？哪个区间最好？
  3. 各参数（下探、涨幅上下界、小实体宽度、D1/D2 是否都要）各自贡献多少？
  4. 做成组合（止盈 +8% / 最长 20 日 / 并发 15）能不能扛住分年度？

用法：python research_pattern.py --sample 1500
"""

from __future__ import annotations

import argparse
import statistics
from collections import defaultdict

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from long_term_scan import _load_universe
from research_divergence_volume import MIN_BARS, _arrays, _fetch_long
from research_exit2 import COST, simulate
from research_score import MAX_HOLD, _rolling_max_prev
from research_score2 import run_portfolio

np.seterr(divide="ignore", invalid="ignore")

RULE_TP = {"tp": 0.08, "hold": MAX_HOLD}
CONCURRENT = 15

OPEN_GROUPS = [
    "XG 原公式",
    "XG + 量比<2（缩量拉升）",
    "XG 涨幅 >9.8%（涨停附近）",
    "XG 无上界 + 量比<2 + 小实体±2%",
]


# ---------------------------------------------------------------- 向量化小工具

def _roll_mean(arr, w):
    out = np.full(len(arr), np.nan)
    if len(arr) >= w:
        out[w - 1:] = sliding_window_view(arr, w).mean(axis=1)
    return out


def _shift(arr, k):
    """REF(arr, k)：整体右移，前面补 NaN。"""
    out = np.full(len(arr), np.nan)
    if 0 < k < len(arr):
        out[k:] = arr[:len(arr) - k]
    return out


def _lead(arr, k):
    """ref(-k)：整体左移，后面补 NaN。"""
    out = np.full(len(arr), np.nan)
    if 0 < k < len(arr):
        out[:len(arr) - k] = arr[k:]
    return out


def _fwd_extreme(arr, w, fn):
    """out[i] = fn(arr[i+1 .. i+w])，即入场次日起 w 日内的极值。"""
    n = len(arr)
    out = np.full(n, np.nan)
    if n > w:
        out[:n - w] = fn(sliding_window_view(arr, w)[1:n - w + 1], axis=1)
    return out


def _fwd_max(arr, w):
    return _fwd_extreme(arr, w, np.max)


def _fwd_min(arr, w):
    return _fwd_extreme(arr, w, np.min)


# ---------------------------------------------------------------- 形态实现

def _build(bars):
    data = _arrays(bars)
    closes = np.asarray(data["closes"], dtype=float)
    n = len(closes)
    if n < MIN_BARS + MAX_HOLD + 60:
        return None
    dd = {
        "dates": data["dates"], "n": n,
        "opens": np.asarray(data["opens"], dtype=float),
        "highs": np.asarray(data["highs"], dtype=float),
        "lows": np.asarray(data["lows"], dtype=float),
        "closes": closes,
        "volumes": np.asarray(data["volumes"], dtype=float),
    }
    for period in (5, 10, 20, 30):
        dd[f"ma{period}"] = _roll_mean(closes, period)
    return dd


def _small_body(dd, k, lo, hi, low_field):
    """REF(L,k) 同时低于 MA5/10/20/30 + 实体幅度在 [lo, hi]。"""
    o, c = _shift(dd["opens"], k), _shift(dd["closes"], k)
    low = _shift(dd[low_field], k)
    body = (c - o) / o * 100
    return ((low < _shift(dd["ma5"], k)) & (low < _shift(dd["ma10"], k))
            & (low < _shift(dd["ma20"], k)) & (low < _shift(dd["ma30"], k))
            & (body >= lo) & (body <= hi))


def _flags(dd):
    closes, opens = dd["closes"], dd["opens"]
    highs, lows = dd["highs"], dd["lows"]
    ma5, ma10 = dd["ma5"], dd["ma10"]
    f = {}
    f["d1"] = _small_body(dd, 2, -1.0, 1.0, "lows")
    f["d2"] = _small_body(dd, 1, -1.0, 1.0, "lows")
    f["d1b"] = _small_body(dd, 2, -2.0, 2.0, "lows")
    f["d2b"] = _small_body(dd, 1, -2.0, 2.0, "lows")
    f["d1c"] = _small_body(dd, 2, -1.0, 1.0, "closes")
    f["d2c"] = _small_body(dd, 1, -1.0, 1.0, "closes")
    f["pct"] = (closes / _shift(closes, 1) - 1) * 100
    f["pos"] = (closes > ma5) & (closes > ma10)
    f["pier"] = (lows < ma5) & (lows < ma10)
    f["up"] = (closes > opens) & ((highs - closes) / np.maximum(closes - opens, 1e-4) < 0.25)
    f["up5"] = (closes > opens) & ((highs - closes) / np.maximum(closes - opens, 1e-4) < 0.5)
    avg5 = np.full(len(closes), np.nan)
    if len(closes) > 5:
        avg5[5:] = sliding_window_view(dd["volumes"], 6)[:, :5].mean(axis=1)
    f["vr"] = dd["volumes"] / avg5
    f["box"] = closes > _rolling_max_prev(highs, 20)
    amt = dd["volumes"] * 100 * np.where(closes > 0, closes, 0) / 10000
    f["amt20"] = _roll_mean(amt, 20)
    return f


def _in(x, lo, hi):
    return (x >= lo) & (x <= hi)


def _groups(dd, f):
    """返回 [(分组名, 布尔掩码, 是否做组合曲线)]。"""
    d1, d2 = f["d1"], f["d2"]
    pos, pier, up = f["pos"], f["pier"], f["up"]
    pct, vr = f["pct"], f["vr"]
    xg = d1 & d2 & pos & pier & _in(pct, 4, 7) & up
    out = [
        ("全部交易日（基线）", np.ones(dd["n"], bool), False),
        ("XG 原公式", xg, True),
        ("XG + 量比<1", xg & (vr < 1), False),
        ("XG + 量比 1~2", xg & _in(vr, 1, 2), False),
        ("XG + 量比 2~3", xg & _in(vr, 2, 3), False),
        ("XG + 量比 3~5", xg & _in(vr, 3, 5), False),
        ("XG + 量比>=5", xg & (vr >= 5), False),
        ("XG + 量比<2（缩量拉升）", xg & (vr < 2), True),
        ("XG + 量比>=2（放量拉升）", xg & (vr >= 2), True),
        ("XG 去掉「盘中下探」要求", d1 & d2 & pos & _in(pct, 4, 7) & up, True),
        ("XG 涨幅上界放开到 9.8%", d1 & d2 & pos & pier & _in(pct, 4, 9.8) & up, True),
        ("XG 涨幅上界完全去掉", d1 & d2 & pos & pier & (pct >= 4) & up, True),
        ("XG 涨幅下界降到 2%", d1 & d2 & pos & pier & _in(pct, 2, 7) & up, True),
        ("XG 涨幅放宽 2%~9.8%", d1 & d2 & pos & pier & _in(pct, 2, 9.8) & up, True),
        ("XG 小实体放宽到 ±2%", f["d1b"] & f["d2b"] & pos & pier & _in(pct, 4, 7) & up, False),
        ("XG 只要求 D1（前天）", d1 & pos & pier & _in(pct, 4, 7) & up, False),
        ("XG 只要求 D2（昨天）", d2 & pos & pier & _in(pct, 4, 7) & up, False),
        ("XG D1/D2 改用收盘价低于均线", f["d1c"] & f["d2c"] & pos & pier & _in(pct, 4, 7) & up, False),
        ("XG + 突破 20 日箱体", xg & f["box"], True),
        ("XG + 上影线放宽到 0.5", d1 & d2 & pos & pier & _in(pct, 4, 7) & f["up5"], False),
        ("XG 涨幅 7%~9.8%", d1 & d2 & pos & pier & _in(pct, 7, 9.8) & up, False),
        ("XG 涨幅 >9.8%（涨停附近）", d1 & d2 & pos & pier & (pct > 9.8) & up, False),
        ("XG 无涨幅上界 + 量比<2", d1 & d2 & pos & pier & (pct >= 4) & up & (vr < 2), True),
        ("XG 无涨幅上界 + 小实体±2%", f["d1b"] & f["d2b"] & pos & pier & (pct >= 4) & up, True),
        ("XG 无上界 + 量比<2 + 小实体±2%", f["d1b"] & f["d2b"] & pos & pier & (pct >= 4) & up & (vr < 2), True),
        ("XG + 20日均额>=5000万", d1 & d2 & pos & pier & _in(pct, 4, 7) & up & (f["amt20"] >= 5000), False),
        ("XG + 20日均额>=5000万 且 量比<2", d1 & d2 & pos & pier & _in(pct, 4, 7) & up & (f["amt20"] >= 5000) & (vr < 2), True),
    ]
    return out

# ---------------------------------------------------------------- 统计汇总

class Acc:
    """向量化累加：样本数、>=5%、>=15%、均最大涨、均回撤、10/20 日均收益。"""

    def __init__(self):
        self.n = 0
        self.w5 = 0
        self.w15 = 0
        self.s_mg10 = 0.0
        self.s_mg20 = 0.0
        self.s_dd10 = 0.0
        self.s_r10 = 0.0
        self.s_r20 = 0.0

    def add(self, mg10, mg20, dd10, r10, r20):
        self.n += int(mg10.size)
        self.w5 += int((mg10 >= 0.05).sum())
        self.w15 += int((mg10 >= 0.15).sum())
        self.s_mg10 += float(mg10.sum())
        self.s_mg20 += float(mg20.sum())
        self.s_dd10 += float(dd10.sum())
        self.s_r10 += float(r10.sum())
        self.s_r20 += float(r20.sum())

    def row(self):
        if not self.n:
            return None
        n = self.n
        return {
            "n": n, "w5": self.w5 / n * 100, "w15": self.w15 / n * 100,
            "mg10": self.s_mg10 / n * 100, "mg20": self.s_mg20 / n * 100,
            "dd10": self.s_dd10 / n * 100, "r10": self.s_r10 / n * 100,
            "r20": self.s_r20 / n * 100,
        }


def collect(codes, days):
    """一遍扫全部样本：累加各组统计，并记录需要跑组合曲线的那几组。"""
    accs = defaultdict(Acc)
    accs_open = defaultdict(Acc)
    calendar = set()
    trades = defaultdict(list)
    by_year = defaultdict(lambda: defaultdict(list))
    for done, code in enumerate(codes, 1):
        bars = _fetch_long(code, days)
        if not bars:
            continue
        dd = _build(bars)
        if dd is None:
            continue
        calendar.update(dd["dates"])
        n = dd["n"]
        closes, opens, highs, lows = dd["closes"], dd["opens"], dd["highs"], dd["lows"]
        mg10 = _fwd_max(highs, 10) / closes - 1
        mg20 = _fwd_max(highs, 20) / closes - 1
        dd10 = _fwd_min(lows, 10) / closes - 1
        r10 = _lead(closes, 10) / closes - 1
        r20 = _lead(closes, 20) / closes - 1
        valid = np.zeros(n, bool)
        valid[MIN_BARS:n - MAX_HOLD] = True
        valid &= (np.isfinite(mg10) & np.isfinite(mg20) & np.isfinite(dd10)
                  & np.isfinite(r10) & np.isfinite(r20) & (closes > 0))

        entry_open = _lead(opens, 1)
        mg10o = _fwd_max(highs, 10) / entry_open - 1
        mg20o = _fwd_max(highs, 20) / entry_open - 1
        dd10o = _fwd_min(lows, 10) / entry_open - 1
        r10o = _lead(closes, 10) / entry_open - 1
        r20o = _lead(closes, 20) / entry_open - 1
        valid_o = valid & (np.isfinite(mg10o) & np.isfinite(mg20o) & np.isfinite(dd10o)
                           & np.isfinite(r10o) & np.isfinite(r20o))

        f = _flags(dd)
        mask_by_name = {}
        for name, mask, want_trades in _groups(dd, f):
            mask_by_name[name] = mask
            sel = mask & valid
            if not sel.any():
                continue
            accs[name].add(mg10[sel], mg20[sel], dd10[sel], r10[sel], r20[sel])
            if not want_trades:
                continue
            for i in np.where(sel)[0]:
                i = int(i)
                res = simulate(dd, i, RULE_TP)
                if res is None:
                    continue
                ret_tp, held_tp, reason = res
                path = dd["dates"][i:i + MAX_HOLD + 1]
                seg = closes[i:i + MAX_HOLD + 1] / closes[i]
                trades[name].append({
                    "code": code, "path": path, "seg": seg,
                    "held_tp": held_tp, "ret_tp": ret_tp, "reason": reason,
                    "ret_hold": float(seg[MAX_HOLD]) - 1 - COST,
                })
                by_year[name][path[0][:4]].append(ret_tp)
        for name in OPEN_GROUPS:
            mask = mask_by_name.get(name)
            if mask is None:
                continue
            sel = mask & valid_o
            if sel.any():
                accs_open[name].add(mg10o[sel], mg20o[sel], dd10o[sel], r10o[sel], r20o[sel])
        if done % 250 == 0:
            print(f"  已处理 {done}/{len(codes)}", flush=True)
    return accs, accs_open, trades, sorted(calendar), by_year


def report(accs):
    header = (f"{'分组':<30}{'样本':>9}{'>=5%':>8}{'>=15%':>8}{'10日均涨':>10}"
              f"{'10日均回撤':>11}{'10日均收益':>11}{'20日均收益':>11}")
    print(f"\n【形态分组前瞻统计（信号日收盘买入，持有 10 / 20 个交易日）】")
    print(header)
    print("-" * len(header))
    for name in accs:
        row = accs[name].row() if name in accs else None
        if not row:
            print(f"{name:<30}{'0':>9}")
            continue
        print(f"{name:<30}{row['n']:>9}{row['w5']:>7.1f}%{row['w15']:>7.1f}%"
              f"{row['mg10']:>9.2f}%{row['dd10']:>10.2f}%{row['r10']:>10.2f}%"
              f"{row['r20']:>10.2f}%")


def report_open(accs_open):
    header = (f"{'分组':<30}{'样本':>9}{'>=5%':>8}{'>=15%':>8}{'10日均涨':>10}"
              f"{'10日均回撤':>11}{'10日均收益':>11}{'20日均收益':>11}")
    print("\n【次一交易日开盘价买入（可执行口径），持有 10 / 20 个交易日】")
    print(header)
    print("-" * len(header))
    for name in OPEN_GROUPS:
        row = accs_open[name].row() if name in accs_open else None
        if not row:
            print(f"{name:<30}{'0':>9}")
            continue
        print(f"{name:<30}{row['n']:>9}{row['w5']:>7.1f}%{row['w15']:>7.1f}%"
              f"{row['mg10']:>9.2f}%{row['dd10']:>10.2f}%{row['r10']:>10.2f}%"
              f"{row['r20']:>10.2f}%")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][:args.sample]
    print(f"样本 {len(picked)} 只，开始扫描…")
    accs, accs_open, trades, calendar, by_year = collect(picked, args.days)
    cal_index = {date: k for k, date in enumerate(calendar)}

    report(accs)
    report_open(accs_open)
    base = accs["全部交易日（基线）"].row()
    xg = accs["XG 原公式"].row()
    if base and xg:
        print(f"\n【相对基线（全部交易日）的增量】")
        print(f"  XG 样本 {xg['n']}，占基线 {xg['n'] / base['n'] * 100:.3f}%")
        print(f"  >=5%   {base['w5']:.1f}% -> {xg['w5']:.1f}%（{xg['w5'] - base['w5']:+.1f}pt）")
        print(f"  >=15%  {base['w15']:.1f}% -> {xg['w15']:.1f}%（{xg['w15'] - base['w15']:+.1f}pt）")
        print(f"  10日均涨 {base['mg10']:.2f}% -> {xg['mg10']:.2f}%")
        print(f"  10日均收益 {base['r10']:.2f}% -> {xg['r10']:.2f}%"
              f"（{xg['r10'] - base['r10']:+.2f}pt）")
        print(f"  20日均收益 {base['r20']:.2f}% -> {xg['r20']:.2f}%"
              f"（{xg['r20'] - base['r20']:+.2f}pt）")

    header = (f"{'组合':<30}{'成交':>7}{'总收益':>11}{'年化':>10}{'最大回撤':>11}"
              f"{'胜率':>9}{'每笔均':>10}{'同时持仓':>9}{'资金利用':>9}")
    print(f"\n【组合曲线：止盈 +8% / 最长 20 日 / 并发上限 {CONCURRENT} 只】")
    print(header)
    print("-" * len(header))
    for name in trades:
        run_portfolio(trades[name], calendar, cal_index, name, "tp", CONCURRENT)

    print("\n【分年度均收益（止盈版）】")
    for name in by_year:
            text = "  ".join(f"{y}:{statistics.mean(v) * 100:+.2f}%"
                             for y, v in sorted(by_year[name].items()))
            print(f"  {name}\n    {text}")


if __name__ == "__main__":
    main()







