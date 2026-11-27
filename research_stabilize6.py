"""规则 6（日线波段买入确认）的企稳闸门回测（只读研究脚本）。

复刻 app._daily_action 的前置规则，保证触发集就是线上会给「买入·可分批 / 加仓·可分批」的那批：
  规则1 结构失效：收盘 <= 失效价 -> 排除
  规则2 波段转弱 / 顶背离+死叉：sell 或 (bear 且 death) -> 排除
  规则3 顶背离 或 死叉跌破20日线：bear 或 (death 且 破MA20) -> 排除
  规则4 已到压力位且量能不足：reduce_price 恒 >= 现价*1.01，线上永不触发（死代码），忽略
  规则5 盘中跌破企稳日低点 -> 排除
  规则6 ((buy 且 非sell) 或 (底背离 且 金叉)) 且 站上MA60

其中 buy = trend_up 且 (金叉且DIF>=0 或 放量突破20日高点 或 缩量回踩MA20)
     sell = trend_down 或 (死叉且破MA20) 或 (破MA20且放量)

用法：python research_stabilize6.py --sample 1500
"""

from __future__ import annotations

import argparse
from collections import defaultdict

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

import swing_points as SP
from long_term_scan import _load_universe
from research_divergence_volume import MIN_BARS, _arrays, _fetch_long
from research_exit2 import COST, simulate
from research_score import _rolling_mean
from research_score2 import run_portfolio
from research_stabilize import Acc, _lead, _stabilize_flags

np.seterr(divide="ignore", invalid="ignore")

START_INDEX = 260
MAX_HOLD = 20
CONCURRENT = 15
RULE_TP = {"tp": 0.08, "hold": MAX_HOLD}


def _pivot_series(prices, window=2):
    n = len(prices)
    lows = np.zeros(n, dtype=bool)
    highs = np.zeros(n, dtype=bool)
    if n < window * 2 + 5:
        return lows, highs
    for j in range(window, n - window):
        value = prices[j]
        if value <= prices[j - window:j].min() and value <= prices[j + 1:j + window + 1].min():
            lows[j] = True
        if value >= prices[j - window:j].max() and value >= prices[j + 1:j + window + 1].max():
            highs[j] = True
    return lows, highs


def _divergence_series(prices, oscillator, window=2):
    """复刻 _divergence_detail：用最近两个已确认枢轴比较，返回 (底背离, 顶背离)。"""
    n = len(prices)
    low_flags, high_flags = _pivot_series(prices, window)
    bull = np.zeros(n, dtype=bool)
    bear = np.zeros(n, dtype=bool)
    l1 = l2 = h1 = h2 = -1
    for i in range(n):
        j = i - window
        if j >= 0:
            if low_flags[j]:
                l1, l2 = l2, j
            if high_flags[j]:
                h1, h2 = h2, j
        if l1 >= 0 and l2 >= 0 and prices[l2] < prices[l1] * 0.99 and oscillator[l2] > oscillator[l1]:
            bull[i] = True
        if h1 >= 0 and h2 >= 0 and prices[h2] > prices[h1] * 1.01 and oscillator[h2] < oscillator[h1]:
            bear[i] = True
    return bull, bear


def _rule6_series(closes, highs, lows, vols):
    """返回线上规则 6 的触发掩码。"""
    n = len(closes)
    ma5 = _rolling_mean(closes, 5)
    ma20 = _rolling_mean(closes, 20)
    ma60 = _rolling_mean(closes, 60)
    ema12 = np.asarray(SP._ema(list(closes), 12), dtype=float)
    ema26 = np.asarray(SP._ema(list(closes), 26), dtype=float)
    dif = ema12 - ema26
    dea = np.asarray(SP._ema(list(dif), 9), dtype=float)

    prev_dif = np.full(n, np.nan)
    prev_dif[1:] = dif[:-1]
    prev_dea = np.full(n, np.nan)
    prev_dea[1:] = dea[:-1]
    golden = (prev_dif <= prev_dea) & (dif > dea)
    death = (prev_dif >= prev_dea) & (dif < dea)

    avg_vol = np.full(n, np.nan)
    avg_vol[20:] = sliding_window_view(vols, 21)[:, :20].mean(axis=1)
    vol_ratio = np.where(avg_vol > 0, vols / avg_vol, 1.0)
    prior_high20 = np.full(n, np.nan)
    prior_high20[20:] = sliding_window_view(highs, 21)[:, :20].max(axis=1)

    trend_up = (closes > ma60) & (ma20 >= ma60)
    trend_down = (closes < ma60) & (ma20 < ma60)
    pullback_ma = trend_up & (np.abs(closes / ma20 - 1) <= 0.02) & (vol_ratio <= 0.8)
    buy = trend_up & ((golden & (dif >= 0)) | ((closes > prior_high20) & (vol_ratio >= 1.5)) | pullback_ma)
    sell = trend_down | (death & (closes < ma20)) | ((closes < ma20) & (vol_ratio >= 1.3))
    bull, bear = _divergence_series(closes, dif)
    above_ma60 = closes >= ma60 * 0.995

    raw = ((buy & ~sell) | (bull & golden)) & above_ma60
    blocked = sell | bear | (death & (closes < ma20))
    return raw & ~blocked, ma5


def _confirmed_and_low(opens, highs, lows, closes, vols, ma5, index):
    """复刻 swing_points 的企稳确认，返回 (是否确认, 企稳日最低价)。"""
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
            return True, float(lows[j])
    return False, 0.0


def collect(codes, days):
    accs = defaultdict(Acc)
    trades = defaultdict(list)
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
        if n < MIN_BARS + 60:
            continue
        opens = np.asarray(data["opens"], dtype=float)
        highs = np.asarray(data["highs"], dtype=float)
        lows = np.asarray(data["lows"], dtype=float)
        vols = np.asarray(data["volumes"], dtype=float)
        dates = data["dates"]
        calendar.update(dates)
        trigger, ma5 = _rule6_series(closes, highs, lows, vols)

        mg10 = np.full(n, np.nan)
        mg10[:n - 10] = sliding_window_view(highs, 10)[1:n - 10 + 1].max(axis=1) / closes[:n - 10] - 1
        mg20 = np.full(n, np.nan)
        mg20[:n - 20] = sliding_window_view(highs, 20)[1:n - 20 + 1].max(axis=1) / closes[:n - 20] - 1
        dd10 = np.full(n, np.nan)
        dd10[:n - 10] = sliding_window_view(lows, 10)[1:n - 10 + 1].min(axis=1) / closes[:n - 10] - 1
        r10 = _lead(closes, 10) / closes - 1
        r20 = _lead(closes, 20) / closes - 1
        valid = np.zeros(n, dtype=bool)
        valid[START_INDEX:n - 20] = True
        valid &= (np.isfinite(mg10) & np.isfinite(mg20) & np.isfinite(dd10)
                  & np.isfinite(r10) & np.isfinite(r20) & (closes > 0))
        valid_days += int(valid.sum())
        picked = np.where(trigger & valid)[0]
        dd_ = {"opens": opens, "highs": highs, "lows": lows, "closes": closes, "volumes": vols}
        for i in picked:
            i = int(i)
            confirmed, stable_low = _confirmed_and_low(opens, highs, lows, closes, vols, ma5, i)
            if confirmed and stable_low > 0 and closes[i] < stable_low:
                continue                      # 规则 5 盘中破位会先拦截
            hold, shrink, absorb = _stabilize_flags(opens, highs, lows, closes, vols, i)
            score = int(hold) + int(shrink) + int(absorb)
            passed = hold and score >= 2
            trigger_days += 1
            row = (mg10[i:i + 1], mg20[i:i + 1], dd10[i:i + 1], r10[i:i + 1], r20[i:i + 1])
            accs["A6 线上规则6全部触发"].add(*row)
            if passed:
                accs["B6 过闸门（止跌 + 缩量/承接任一）"].add(*row)
            else:
                accs["C6 未过闸门"].add(*row)
            three = hold and shrink and absorb
            if not hold:
                accs["D6 其中：止跌✗"].add(*row)
                if shrink and absorb:
                    accs["F6 止跌✗ 但 缩量✓承接✓"].add(*row)
                else:
                    accs["G6 止跌✗ 且 缩量/承接缺一"].add(*row)
            if three:
                accs["E6 三条全满足"].add(*row)
            for name, ok in (("A6 线上规则6全部触发", True),
                             ("B6 过闸门（止跌 + 缩量/承接任一）", passed),
                             ("C6 未过闸门", not passed),
                             ("E6 三条全满足", three),
                             ("F6 止跌✗ 但 缩量✓承接✓", (not hold) and shrink and absorb)):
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
        if done % 250 == 0:
            print("  已处理 %d/%d" % (done, len(codes)), flush=True)
    return accs, trades, sorted(calendar), trigger_days, valid_days


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()
    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][:args.sample]
    print("样本 %d 只，开始扫描…" % len(picked))
    accs, trades, calendar, trigger_days, valid_days = collect(picked, args.days)
    print("\n【规则 6 触发集（已扣掉规则 1/2/3/5 的拦截）】")
    print("触发日 %d 个，占全部有效股票日 %.2f%%" % (trigger_days, trigger_days / max(valid_days, 1) * 100))
    header = ("%-44s%9s%8s%8s%10s%11s%11s%11s" % ("分组", "样本", ">=5%", ">=15%",
              "10日均涨", "10日均回撤", "10日均收益", "20日均收益"))
    print(header)
    print("-" * 100)
    for name in ("A6 线上规则6全部触发", "B6 过闸门（止跌 + 缩量/承接任一）",
                 "C6 未过闸门", "D6 其中：止跌✗", "E6 三条全满足",
                 "F6 止跌✗ 但 缩量✓承接✓", "G6 止跌✗ 且 缩量/承接缺一"):
        row = accs[name].row() if name in accs else None
        if not row:
            print("%-44s%9s" % (name, 0))
            continue
        print("%-44s%9d%7.1f%%%7.1f%%%9.2f%%%10.2f%%%10.2f%%%10.2f%%" % (
            name, row["n"], row["w5"], row["w15"], row["mg10"], row["dd10"], row["r10"], row["r20"]))

    cal_index = {date: k for k, date in enumerate(calendar)}
    print("\n【组合曲线：止盈 +8%% / 最长 20 日 / 并发上限 %d 只】" % CONCURRENT)
    header2 = ("%-34s%7s%11s%10s%11s%9s%10s%9s%9s" % ("组合", "成交", "总收益", "年化",
               "最大回撤", "胜率", "每笔均", "同时持仓", "资金利用"))
    print(header2)
    print("-" * 100)
    for conc in (CONCURRENT, 200):
        print("  -- 并发上限 %d --" % conc)
        for name in ("A6 线上规则6全部触发", "B6 过闸门（止跌 + 缩量/承接任一）",
                     "C6 未过闸门", "E6 三条全满足"):
            if name in trades:
                run_portfolio(trades[name], calendar, cal_index, name, "tp", conc)


if __name__ == "__main__":
    main()
