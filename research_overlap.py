"""测量「今日买点」与「底部三倍量」的信号重叠度，并按量能强度分层。

把今日买点的量比上下限放开，让它接受任意量能，然后按 volume_ratio 分桶，
看两套口径到底是不是同一批事件。

用法：python research_overlap.py --sample 1500
"""

from __future__ import annotations

import argparse
import statistics
from collections import defaultdict

import numpy as np

import daily_pick as DP
from research_divergence_volume import MIN_BARS, _arrays, _fetch_long, triple_volume
from long_term_scan import _load_universe

# 放开今日买点的量比窗口，让它对任意量能都给出判定
DP.MIN_VOLUME_RATIO = 0.0
DP.MAX_VOLUME_RATIO = 1e9

BUCKETS = [
    ("三倍量（放量 >=3 倍）", None),
    ("今日买点 且量比 <1（缩量）", (0.0, 1.0)),
    ("今日买点 且量比 1~2（温和）", (1.0, 2.0)),
    ("今日买点 且量比 2~3（较强）", (2.0, 3.0)),
    ("今日买点 且量比 3~5（爆量）", (3.0, 5.0)),
    ("今日买点 且量比 >=5（极端）", (5.0, 1e9)),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][:args.sample]

    rows = {label: [] for label, _ in BUCKETS}
    rows["三倍量 ∩ 今日买点"] = []
    n_tri = n_dp = n_both = 0
    stock_years = 0.0

    for code in picked:
        bars = _fetch_long(code, args.days)
        if not bars:
            continue
        arrays = _arrays(bars)
        n = len(arrays["closes"])
        if n < MIN_BARS + 20 + 60:
            continue
        closes, highs, lows = arrays["closes"], arrays["highs"], arrays["lows"]
        stock_years += (n - MIN_BARS - 20) / 244
        for i in range(MIN_BARS, n - 20):
            if closes[i] <= 0:
                continue
            m10 = max(highs[i + 1:i + 11]) / closes[i] - 1
            m20 = max(highs[i + 1:i + 21]) / closes[i] - 1
            dd = min(lows[i + 1:i + 21]) / closes[i] - 1
            r10 = closes[i + 10] / closes[i] - 1
            row = (m10, m20, dd, r10)

            tri = triple_volume(arrays, i, require_ma60=True)
            if tri:
                n_tri += 1
                rows["三倍量（放量 >=3 倍）"].append(row)

            try:
                sig = DP.signal_at(arrays, i)
            except Exception:
                sig = None
            if not sig:
                continue
            n_dp += 1
            vr = float(sig.get("volume_ratio", 0.0) or 0.0)
            for label, span in BUCKETS:
                if span and span[0] <= vr < span[1]:
                    rows[label].append(row)
            if tri:
                n_both += 1
                rows["三倍量 ∩ 今日买点"].append(row)

    print(f"\n窗口 {len(picked)} 只、约 {stock_years:.0f} 股票·年，10/20 日前瞻")
    print(f"三倍量 {n_tri} 个，今日买点（量比不限）{n_dp} 个，两者同时成立 {n_both} 个"
          f"（占三倍量 {n_both / max(1, n_tri) * 100:.1f}%）")

    header = (f"\n{'分层':<28}{'样本':>8}{'次/股年':>10}{'>=5%':>8}{'>=15%':>8}"
              f"{'10日最大涨':>11}{'10日收益':>10}{'20日最大涨':>11}{'均回撤':>9}")
    print(header)
    print("-" * len(header))
    for label, _ in BUCKETS + [("三倍量 ∩ 今日买点", None)]:
        data = rows[label]
        if not data:
            print(f"{label:<28}{'0':>8}")
            continue
        m10 = np.array([r[0] for r in data])
        m20 = np.array([r[1] for r in data])
        dd = np.array([r[2] for r in data])
        r10 = np.array([r[3] for r in data])
        print(f"{label:<28}{len(data):>8}{len(data) / stock_years:>10.3f}"
              f"{(m10 >= 0.05).mean() * 100:>7.1f}%{(m10 >= 0.15).mean() * 100:>7.1f}%"
              f"{m10.mean() * 100:>10.2f}%{r10.mean() * 100:>9.2f}%"
              f"{m20.mean() * 100:>10.2f}%{dd.mean() * 100:>8.2f}%")
    print("\n  对照（前面测过的全市场基线）：>=5% 49.8%、>=15% 13.9%、10日最大涨 7.88%、10日收益 +0.61%、均回撤 -8.46%")


if __name__ == "__main__":
    main()
