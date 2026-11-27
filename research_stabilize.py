"""企稳口径对比回测（只读研究脚本）。

固定「买入触发」不变，只换企稳筛选口径，看哪种口径筛出来的样本更赚。

买入触发复刻线上两条链路：
  swing_points._weekly_stage + _weekly_trade_levels  -> 周线买点（30周线 / 20周高点）
  app._daily_action 第 7 条                          -> 现价 <= 买点*1.02 且 站上 MA60
  app._trade_plan_levels                             -> 买点被抬到现价 0.995 以上时会改成 现价*0.98（此时永不触发）
合并后等价于：周线买点落在 [现价/1.02, 现价*0.995) 且 现价 >= MA60*0.995。

对比口径（全部在同一个触发集上切分）：
  A 全部触发（不看企稳）   B score>=2（当前线上口径）   C 止跌必需：止跌 且 (缩量 or 承接)
  D score==3               E score<=1（当前口径排除的） F 企稳已确认（2/3 + 后市不破低点 + 站上MA5）
  G score>=2 且 止跌✗      H score>=2 且 止跌✓          （G vs H 直接回答「止跌该不该必需」）

用法：python research_stabilize.py --sample 1500
"""

from __future__ import annotations

import argparse
import statistics
from collections import defaultdict
from datetime import datetime

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from long_term_scan import _load_universe
from research_divergence_volume import MIN_BARS, _arrays, _fetch_long
from research_exit2 import COST, simulate
from research_score import _rolling_mean
from research_score2 import run_portfolio

np.seterr(divide="ignore", invalid="ignore")

MAX_HOLD = 20
CONCURRENT = 15
RULE_TP = {"tp": 0.08, "hold": MAX_HOLD}
MIN_INDEX = 62


def _lead(arr, k):
    out = np.full(len(arr), np.nan)
    if 0 < k < len(arr):
        out[:len(arr) - k] = arr[k:]
    return out


def _fwd_extreme(arr, w, fn):
    n = len(arr)
    out = np.full(n, np.nan)
    if n > w:
        out[:n - w] = fn(sliding_window_view(arr, w)[1:n - w + 1], axis=1)
    return out


def _week_key(text):
    try:
        return datetime.strptime(str(text)[:10], "%Y-%m-%d").isocalendar()[:2]
    except (TypeError, ValueError):
        return None


def _weekly_buy_series(bars):
    """逐日给出周线买点（复刻 _weekly_stage 的 stage 判定 + _weekly_trade_levels 的买价）。"""
    highs = [float(b[3]) for b in bars]
    lows = [float(b[4]) for b in bars]
    closes = [float(b[2]) for b in bars]
    vols = [float(b[5]) for b in bars]
    n = len(bars)

    week_index = [None] * n
    weeks = []
    for i in range(n):
        key = _week_key(bars[i][0])
        if key is None:
            continue
        if weeks and weeks[-1][0] == key:
            weeks[-1][1].append(i)
        else:
            weeks.append((key, [i]))
        week_index[i] = len(weeks) - 1

    week_close = [closes[idx[-1]] for _, idx in weeks]
    week_high = [max(highs[i] for i in idx) for _, idx in weeks]
    week_low = [min(lows[i] for i in idx) for _, idx in weeks]
    week_vol = [sum(vols[i] for i in idx) for _, idx in weeks]

    out = [0.0] * n
    for wi, (_, idx) in enumerate(weeks):
        c_tail = week_close[max(0, wi - 34):wi]
        h_tail = week_high[max(0, wi - 20):wi]
        l_tail = week_low[max(0, wi - 20):wi]
        v_tail = week_vol[max(0, wi - 20):wi]
        for i in idx:
            c_list = c_tail + [closes[i]]
            if len(c_list) < 35:
                continue
            h_list = h_tail + [max(highs[j] for j in idx if j <= i)]
            l_list = l_tail + [min(lows[j] for j in idx if j <= i)]
            v_list = v_tail + [sum(vols[j] for j in idx if j <= i)]
            ma30 = sum(c_list[-30:]) / 30
            prev_ma30 = sum(c_list[-35:-5]) / 30
            if ma30 <= 0 or prev_ma30 <= 0:
                continue
            slope = ma30 / prev_ma30 - 1
            high20, low20 = max(h_list[-20:]), min(l_list[-20:])
            range20 = (high20 - low20) / ma30
            gain13 = c_list[-1] / c_list[-14] - 1 if c_list[-14] else 0.0
            avg_vol = sum(v_list[-21:-1]) / 20
            vol_ratio = v_list[-1] / avg_vol if avg_vol else 1.0
            breakout = c_list[-1] >= max(h_list[-21:-1]) and vol_ratio >= 1.5
            near_ma = abs(c_list[-1] / ma30 - 1) <= 0.05
            if c_list[-1] < ma30 * 0.97 and slope < -0.003:
                stage = 4
            elif near_ma and slope < 0.003 and range20 <= 0.25 and gain13 < 0.10:
                stage = 1
            elif c_list[-1] > ma30 and slope > 0.003 and (breakout or gain13 >= 0.12
                                                          or c_list[-1] >= high20 * 0.97):
                stage = 2
            else:
                stage = 3
            out[i] = ma30 * 1.02 if (stage == 1 or high20 <= 0) else max(ma30 * 1.02, high20 * 0.92)
    return np.asarray(out, dtype=float)


def _stabilize_flags(opens, highs, lows, closes, vols, index):
    """复刻 swing_points.stabilize_at：返回 (止跌, 缩量, 承接)。"""
    hold = lows[index] >= min(lows[index - 1], lows[index - 2]) and closes[index] >= closes[index - 1]
    window = vols[index - 5:index]
    bench = float(window.mean()) if window.size else 0.0
    shrink = bench > 0 and vols[index] <= bench
    rng = highs[index] - lows[index]
    shadow = min(opens[index], closes[index]) - lows[index]
    absorb = closes[index] > opens[index] or (rng > 0 and shadow / rng >= 1 / 3)
    return bool(hold), bool(shrink), bool(absorb)


def _confirmed(opens, highs, lows, closes, vols, ma5, index):
    """复刻 swing_points 的企稳确认：offset 2/3/4，2/3 达标 + 之后收盘不破低点 + 站上 MA5。"""
    for offset in (2, 3, 4):
        j = index - offset
        if j < 6:
            continue
        hold, shrink, absorb = _stabilize_flags(opens, highs, lows, closes, vols, j)
        if (hold + shrink + absorb) < 2:
            continue
        if not closes[index] > ma5[index]:
            continue
        if all(closes[k] >= lows[j] for k in range(j + 1, index + 1)):
            return True
    return False


GROUP_ORDER = [
    "A 全部触发（不看企稳）",
    "B score>=2（线上口径）",
    "C/H 止跌必需（等价于 score>=2 且 止跌✓）",
    "D 三条全满足 score==3",
    "F 企稳已确认（2/3 + 后市不破低点 + 站上MA5）",
    "G score>=2 但 止跌✗",
    "E score<=1（当前口径排除的）",
]
TRADE_GROUPS = ["B score>=2（线上口径）", "C/H 止跌必需（等价于 score>=2 且 止跌✓）",
                "D 三条全满足 score==3", "F 企稳已确认（2/3 + 后市不破低点 + 站上MA5）"]


class Acc:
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
        return {"n": n, "w5": self.w5 / n * 100, "w15": self.w15 / n * 100,
                "mg10": self.s_mg10 / n * 100, "mg20": self.s_mg20 / n * 100,
                "dd10": self.s_dd10 / n * 100, "r10": self.s_r10 / n * 100,
                "r20": self.s_r20 / n * 100}


def collect(codes, days):
    accs = defaultdict(Acc)
    trades = defaultdict(list)
    by_year = defaultdict(lambda: defaultdict(list))
    calendar = set()
    trigger_days = 0
    valid_days = 0
    for done, code in enumerate(codes, 1):
        bars = _fetch_long(code, days)
        if not bars:
            continue
        data = _arrays(bars)
        closes = np.asarray(data["closes"], dtype=float)
        n = len(closes)
        if n < MIN_BARS + MAX_HOLD + 60:
            continue
        opens = np.asarray(data["opens"], dtype=float)
        highs = np.asarray(data["highs"], dtype=float)
        lows = np.asarray(data["lows"], dtype=float)
        vols = np.asarray(data["volumes"], dtype=float)
        dates = data["dates"]
        calendar.update(dates)
        ma5 = _rolling_mean(closes, 5)
        ma60 = _rolling_mean(closes, 60)
        raw_buy = _weekly_buy_series(bars)
        capped = np.where(raw_buy >= closes, closes * 0.98, raw_buy)
        add = np.where((capped <= 0) | (capped >= closes * 0.995), closes * 0.98, capped)
        trigger = (raw_buy > 0) & (closes <= add * 1.02) & (closes >= ma60 * 0.995)

        mg10 = _fwd_extreme(highs, 10, np.max) / closes - 1
        mg20 = _fwd_extreme(highs, 20, np.max) / closes - 1
        dd10 = _fwd_extreme(lows, 10, np.min) / closes - 1
        r10 = _lead(closes, 10) / closes - 1
        r20 = _lead(closes, 20) / closes - 1
        valid = np.zeros(n, dtype=bool)
        valid[MIN_INDEX:n - MAX_HOLD] = True
        valid &= (np.isfinite(mg10) & np.isfinite(mg20) & np.isfinite(dd10)
                  & np.isfinite(r10) & np.isfinite(r20))
        valid_days += int(valid.sum())
        picked = np.where(trigger & valid)[0]
        trigger_days += int(picked.size)
        if not picked.size:
            continue
        dd_ = {"opens": opens, "highs": highs, "lows": lows, "closes": closes, "volumes": vols}
        for i in picked:
            i = int(i)
            hold, shrink, absorb = _stabilize_flags(opens, highs, lows, closes, vols, i)
            score = int(hold) + int(shrink) + int(absorb)
            conf = _confirmed(opens, highs, lows, closes, vols, ma5, i)
            row = (mg10[i:i + 1], mg20[i:i + 1], dd10[i:i + 1], r10[i:i + 1], r20[i:i + 1])
            accs["A 全部触发（不看企稳）"].add(*row)
            if score >= 2:
                accs["B score>=2（线上口径）"].add(*row)
                accs["H score>=2 且 止跌✓" if hold else "G score>=2 但 止跌✗"].add(*row)
            if hold and (shrink or absorb):
                accs["C/H 止跌必需（等价于 score>=2 且 止跌✓）"].add(*row)
            if score == 3:
                accs["D 三条全满足 score==3"].add(*row)
            if score <= 1:
                accs["E score<=1（当前口径排除的）"].add(*row)
            if conf:
                accs["F 企稳已确认（2/3 + 后市不破低点 + 站上MA5）"].add(*row)
            for name, ok in ((TRADE_GROUPS[0], score >= 2), (TRADE_GROUPS[1], hold and (shrink or absorb)),
                             (TRADE_GROUPS[2], score == 3), (TRADE_GROUPS[3], conf)):
                if not ok:
                    continue
                res = simulate(dd_, i, RULE_TP)
                if res is None:
                    continue
                ret_tp, held_tp, reason = res
                path = dates[i:i + MAX_HOLD + 1]
                seg = closes[i:i + MAX_HOLD + 1] / closes[i]
                trades[name].append({
                    "code": code, "path": path, "seg": seg, "held_tp": held_tp,
                    "ret_tp": ret_tp, "reason": reason,
                    "ret_hold": float(seg[MAX_HOLD]) - 1 - COST,
                })
                by_year[name][path[0][:4]].append(ret_tp)
        if done % 250 == 0:
            print("  已处理 %d/%d" % (done, len(codes)), flush=True)
    return accs, trades, sorted(calendar), by_year, trigger_days, valid_days


def report(accs, trigger_days, valid_days):
    header = ("%-44s%9s%8s%8s%10s%11s%11s%11s" % ("分组", "样本", ">=5%", ">=15%",
              "10日均涨", "10日均回撤", "10日均收益", "20日均收益"))
    print("\n【触发集：周线买点上方 0.5%~2% 且 站上 MA60（复刻线上买入触发）】")
    print("触发日 %d 个，占全部有效股票日 %.2f%%" % (trigger_days, trigger_days / max(valid_days, 1) * 100))
    print(header)
    print("-" * 100)
    for name in GROUP_ORDER:
        row = accs[name].row() if name in accs else None
        if not row:
            print("%-44s%9s" % (name, 0))
            continue
        print("%-44s%9d%7.1f%%%7.1f%%%9.2f%%%10.2f%%%10.2f%%%10.2f%%" % (
            name, row["n"], row["w5"], row["w15"], row["mg10"], row["dd10"], row["r10"], row["r20"]))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][:args.sample]
    print("样本 %d 只，开始扫描…" % len(picked))
    accs, trades, calendar, by_year, trigger_days, valid_days = collect(picked, args.days)
    cal_index = {date: k for k, date in enumerate(calendar)}
    report(accs, trigger_days, valid_days)

    header = ("%-34s%7s%11s%10s%11s%9s%10s%9s%9s" % ("组合", "成交", "总收益", "年化",
              "最大回撤", "胜率", "每笔均", "同时持仓", "资金利用"))
    print("\n【组合曲线：止盈 +8%% / 最长 20 日 / 并发上限 %d 只】" % CONCURRENT)
    print(header)
    print("-" * 100)
    for name in TRADE_GROUPS:
        if name in trades:
            run_portfolio(trades[name], calendar, cal_index, name, "tp", CONCURRENT)
        else:
            print("%-34s%7s" % (name, 0))

    print("\n【分年度均收益（止盈版）】")
    for name in TRADE_GROUPS:
        if name in by_year:
            text = "  ".join("%s:%+.2f%%" % (y, statistics.mean(v) * 100)
                             for y, v in sorted(by_year[name].items()))
            print("  %s\n    %s" % (name, text))


if __name__ == "__main__":
    main()

