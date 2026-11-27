"""「价格低位 + MACD 绿柱最短」口径验证与当前扫描（只读研究脚本）。

低位       收盘价在近 250 个交易日收盘价中的分位 <= LOW_PCT
G1 绿柱最短  hist<0 且 hist 是近 N 日最大值（= |绿柱| 最短）
G2 连续缩短  hist<0 且连续 K 日缩短
G3 绿柱背离  两个价格低点中，后低点附近的「最深绿柱」比前低点更浅

用法：
    python research_greenbar.py --both
    python research_greenbar.py --today
"""

from __future__ import annotations

import argparse

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from research_divergence_volume import MIN_BARS, _arrays, _fetch_long
from long_term_scan import _load_universe

HORIZON = 10
LOW_PCT = 30.0
DIV_SPAN = 120


def _rolling_mean(arr, window):
    out = np.full(len(arr), np.nan)
    if len(arr) >= window:
        out[window - 1:] = sliding_window_view(arr, window).mean(axis=1)
    return out


def _rolling_max(arr, window):
    out = np.full(len(arr), np.nan)
    if len(arr) >= window:
        out[window - 1:] = sliding_window_view(arr, window).max(axis=1)
    return out


def _forward_extreme(arr, horizon, func):
    out = np.full(len(arr), np.nan)
    if len(arr) > horizon:
        win = sliding_window_view(arr, horizon)
        out[:len(arr) - horizon] = func(win[1:len(arr) - horizon + 1], axis=1)
    return out


def _position_pct(closes, span=250):
    n = len(closes)
    out = np.full(n, 100.0)
    if n < 60:
        return out
    window = min(span, n)
    win = sliding_window_view(closes, window)
    out[window - 1:] = (win <= closes[window - 1:, None]).sum(axis=1) / window * 100
    return out


def _pivot_flags(closes, window=2):
    """局部低点标记，与 swing_points._divergence_pivots 同口径。"""
    n = len(closes)
    flags = np.zeros(n, dtype=bool)
    if n < window * 2 + 5:
        return flags
    lmin = np.full(n, np.inf)
    rmin = np.full(n, np.inf)
    for k in range(1, window + 1):
        lmin[window:] = np.minimum(lmin[window:], closes[window - k:n - k])
        rmin[:n - window] = np.minimum(rmin[:n - window], closes[k:k + n - window])
    flags = (closes <= lmin) & (closes <= rmin)
    flags[:window] = False
    flags[n - window:] = False
    return flags


def _green_divergence(closes, hist, flags):
    """后低点附近的最深绿柱比前低点更浅。"""
    n = len(closes)
    out = np.zeros(n, dtype=bool)
    piv: list[int] = []
    head = 0
    for i in range(MIN_BARS, n):
        p = i - 2
        if p >= 0 and flags[p]:
            piv.append(p)
        start = max(0, i - DIV_SPAN + 1)
        while head < len(piv) and piv[head] < start + 2:
            head += 1
        if len(piv) - head < 2:
            continue
        first, second = piv[-2], piv[-1]
        if closes[second] >= closes[first] or i - second > 30:
            continue
        out[i] = hist[max(0, first - 3):first + 4].min() < hist[max(0, second - 3):second + 4].min()
    return out


VARIANTS = [
    ("全市场全部候选日（基线）", ()),
    ("低位(<=30%) 单独", ("low",)),
    ("低位 + 绿柱最短(20日)", ("low", "gs20")),
    ("低位 + 绿柱最短(30日)", ("low", "gs30")),
    ("低位 + 绿柱最短(60日)", ("low", "gs60")),
    ("低位 + 绿柱连续缩短3日", ("low", "shrink3")),
    ("低位 + 绿柱背离", ("low", "gdiv")),
    ("低位 + 绿柱背离 + 连续缩短", ("low", "gdiv", "shrink3")),
    ("绿柱最短(20日) 不限低位", ("gs20",)),
    ("绿柱背离 不限低位", ("gdiv",)),
    # 下面四条在「低位 + 绿柱缩短」之上加启动确认，看能不能救回来
    ("低位 + 绿柱缩短 + 收阳", ("low", "shrink3", "up")),
    ("低位 + 绿柱缩短 + 放量1.5倍", ("low", "shrink3", "vol15")),
    ("低位 + 绿柱缩短 + 站上MA5", ("low", "shrink3", "ma5up")),
    ("低位 + 绿柱缩短 + 收阳 + 放量", ("low", "shrink3", "up", "vol15")),
]


def _per_stock(bars):
    data = _arrays(bars)
    closes = np.asarray(data["closes"], dtype=float)
    highs = np.asarray(data["highs"], dtype=float)
    lows = np.asarray(data["lows"], dtype=float)
    opens = np.asarray(data["opens"], dtype=float)
    volumes = np.asarray(data["volumes"], dtype=float)
    hist = np.asarray(data["hist"], dtype=float)
    n = len(closes)
    if n < MIN_BARS + 40:
        return None
    valid = closes > 0
    safe = np.where(valid, closes, 1.0)

    fmax10 = _forward_extreme(highs, HORIZON, np.max)
    fmax20 = _forward_extreme(highs, 20, np.max)
    fmin20 = _forward_extreme(lows, 20, np.min)
    ret10 = np.full(n, np.nan)
    ret10[:n - HORIZON] = closes[HORIZON:] / safe[:n - HORIZON] - 1

    return {
        "dates": data["dates"], "closes": closes, "hist": hist, "valid": valid,
        "low": _position_pct(closes) <= LOW_PCT,
        "gs20": (hist < 0) & (hist >= _rolling_max(hist, 20)),
        "gs30": (hist < 0) & (hist >= _rolling_max(hist, 30)),
        "gs60": (hist < 0) & (hist >= _rolling_max(hist, 60)),
        "shrink3": _shrink(hist, 3),
        "gdiv": _green_divergence(closes, hist, _pivot_flags(closes)),
        "up": closes > opens,
        "vol15": volumes > 1.5 * np.roll(_rolling_mean(volumes, 5), 1),
        "ma5up": closes > _rolling_mean(closes, 5),
        "m10": np.where(valid, fmax10 / safe - 1, np.nan),
        "m20": np.where(valid, fmax20 / safe - 1, np.nan),
        "dd": np.where(valid, fmin20 / safe - 1, np.nan),
        "r10": ret10,
    }


def _shrink(hist, days):
    out = (hist < 0).copy()
    for k in range(days):
        out &= np.roll(hist, k) > np.roll(hist, k + 1)
    out[:days + 1] = False
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--today", action="store_true")
    parser.add_argument("--both", action="store_true")
    parser.add_argument("--max", type=int, default=15)
    args = parser.parse_args()
    do_history = args.history or args.both or not args.today
    do_today = args.today or args.both

    universe = _load_universe()
    names = {str(item["code"]).zfill(6): str(item.get("name", "")) for item in universe}
    codes = sorted(names)

    buckets = {label: [] for label, _ in VARIANTS}
    today_hits = {label: [] for label, _ in VARIANTS}
    stock_years = 0.0
    latest = ""

    for code in codes:
        bars = _fetch_long(code, 2600)
        if not bars:
            continue
        data = _per_stock_guarded(code, bars)
        if data is None:
            continue
        n = len(data["closes"])
        latest = max(latest, data["dates"][-1])

        if do_history:
            lo, hi = MIN_BARS, n - 21
            if hi > lo:
                stock_years += (hi - lo) / 244
                masks = {key: data[key][lo:hi] for key in
                         ("low", "gs20", "gs30", "gs60", "shrink3", "gdiv", "up", "vol15", "ma5up")}
                for label, keys in VARIANTS:
                    mask = np.ones(hi - lo, dtype=bool) if not keys else masks[keys[0]].copy()
                    for key in keys[1:]:
                        mask &= masks[key]
                    if mask.any():
                        buckets[label].append(
                            (data["m10"][lo:hi][mask], data["m20"][lo:hi][mask],
                             data["dd"][lo:hi][mask], data["r10"][lo:hi][mask]))

        if do_today:
            i = n - 1
            if data["valid"][i]:
                flags = {key: bool(data[key][i]) for key in
                         ("low", "gs20", "gs30", "gs60", "shrink3", "gdiv", "up", "vol15", "ma5up")}
                for label, keys in VARIANTS:
                    if keys and all(flags[key] for key in keys):
                        today_hits[label].append({
                            "code": code, "name": names.get(code, ""), "date": data["dates"][i],
                            "close": data["closes"][i], "hist": data["hist"][i],
                            "deep60": data["hist"][max(0, i - 59):i + 1].min(),
                            "pos": _position_pct(data["closes"])[i],
                        })

    if do_history:
        print(f"\n历史统计：{len(codes)} 只、约 {stock_years:.0f} 股票·年，前瞻 {HORIZON} 日，低位门槛 <= {LOW_PCT:.0f}%")
        header = (f"{'口径':<30}{'样本':>9}{'次/股年':>9}{'>=5%':>8}{'>=15%':>8}"
                  f"{'10日最大涨':>11}{'10日收益':>10}{'20日最大涨':>11}{'均回撤':>9}")
        print(header)
        print("-" * len(header))
        for label, _ in VARIANTS:
            groups = buckets[label]
            if not groups:
                print(f"{label:<30}{'0':>9}")
                continue
            m10 = np.concatenate([g[0] for g in groups])
            m20 = np.concatenate([g[1] for g in groups])
            dd = np.concatenate([g[2] for g in groups])
            r10 = np.concatenate([g[3] for g in groups])
            r10 = r10[np.isfinite(r10)]
            print(f"{label:<30}{len(m10):>9}{len(m10) / stock_years:>9.3f}"
                  f"{(m10 >= 0.05).mean() * 100:>7.1f}%{(m10 >= 0.15).mean() * 100:>7.1f}%"
                  f"{np.nanmean(m10) * 100:>10.2f}%{r10.mean() * 100:>9.2f}%"
                  f"{np.nanmean(m20) * 100:>10.2f}%{np.nanmean(dd) * 100:>8.2f}%")

    if do_today:
        print(f"\n当前扫描：数据截至 {latest}，共 {len(codes)} 只")
        for label, keys in VARIANTS:
            if not keys:
                continue
            hits = today_hits[label]
            print(f"\n【{label}】命中 {len(hits)} 只")
            for item in hits[:args.max]:
                print(f"  {item['code']} {item['name'][:6]:<7}收 {item['close']:>7.2f}  "
                      f"绿柱 {item['hist']:>+7.3f}（60日最深 {item['deep60']:>+7.3f}）  分位 {item['pos']:>5.1f}%")


def _per_stock_guarded(code, bars):
    try:
        return _per_stock(bars)
    except Exception as exc:                      # 个别品种字段异常时跳过，不中断全市场扫描
        print(f"  跳过 {code}: {exc}")
        return None


if __name__ == "__main__":
    main()
