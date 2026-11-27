"""主力资金（新浪日级资金流）前瞻有效性回测（只读研究脚本）。

数据：新浪 MoneyFlow.ssl_qsfx_zjlrqs，page1+page2 = 2000 天（2018-06 ~ 今）。
回答：主力净流入对后续 10 日有没有预测力？在池子里怎么用？

用法：python research_moneyflow.py --sample 1000
"""

from __future__ import annotations

import argparse
import bisect
import json
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import Request, urlopen

import numpy as np

from research_divergence_volume import MIN_BARS, _fetch_long, triple_volume
from research_score import _prep
from long_term_scan import _load_universe

CACHE_DIR = Path("data/research_moneyflow_cache")
HORIZON = 10


def _sina_page(code: str, page: int) -> list[dict]:
    prefix = "sh" if str(code).zfill(6).startswith("6") else "sz"
    url = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           f"MoneyFlow.ssl_qsfx_zjlrqs?page={page}&num=1000&sort=opendate&asc=0"
           f"&daima={prefix}{str(code).zfill(6)}")
    request = Request(url, headers={"User-Agent": "Mozilla/5.0",
                                    "Referer": "https://finance.sina.com.cn/"})
    with urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8", errors="ignore")) or []


def fetch_moneyflow(code: str) -> dict | None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{str(code).zfill(6)}.json"
    if path.exists():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
        if payload:
            return payload
    rows = []
    for page in (1, 2):
        try:
            rows.extend(_sina_page(code, page))
        except Exception:
            break
    if not rows:
        return None
    out = {}
    for row in rows:
        date = str(row.get("opendate") or "")[:10]
        if not date:
            continue
        try:
            out[date] = [float(row.get("ratioamount") or 0),
                         float(row.get("r0_ratio") or 0),
                         float(row.get("changeratio") or 0)]
        except (TypeError, ValueError):
            continue
    if not out:
        return None
    path.write_text(json.dumps(out), encoding="utf-8")
    return out


def forward(d, i):
    closes, highs, lows = d["closes"], d["highs"], d["lows"]
    if i + HORIZON >= len(closes) or closes[i] <= 0:
        return None
    window_close = closes[i:i + HORIZON + 1]
    if any(c <= 0 for c in window_close):
        return None
    if any(h <= 0 for h in highs[i + 1:i + 1 + HORIZON]) or any(l <= 0 for l in lows[i + 1:i + 1 + HORIZON]):
        return None
    return (float(highs[i + 1:i + 1 + HORIZON].max()) / closes[i] - 1,
            closes[i + HORIZON] / closes[i] - 1,
            float(lows[i + 1:i + 1 + HORIZON].min()) / closes[i] - 1)


def summarize(rows):
    """rows: list of (max10, ret10, dd)"""
    if not rows:
        return None
    m = np.array([r[0] for r in rows])
    r = np.array([r[1] for r in rows])
    dd = np.array([r[2] for r in rows])
    return (len(rows), (m >= 0.05).mean() * 100, (m >= 0.15).mean() * 100,
            m.mean() * 100, r.mean() * 100, dd.mean() * 100)


HEADER = (f"{'分组':<34}{'样本':>9}{'>=5%':>8}{'>=15%':>8}"
          f"{'10日均最大涨':>12}{'10日收益':>10}{'均回撤':>9}")
LINE = "-" * len(HEADER)


def emit(title, buckets, note=""):
    print(f"\n{title}")
    if note:
        print(f"  {note}")
    print(HEADER)
    print(LINE)
    for label, rows in buckets:
        stat = summarize(rows)
        if not stat:
            print(f"{label:<34}{'0':>9}")
            continue
        n, w5, w15, mx, ret, dd = stat
        print(f"{label:<34}{n:>9}{w5:>7.1f}%{w15:>7.1f}%{mx:>11.2f}%{ret:>9.2f}%{dd:>8.2f}%")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1000)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // args.sample)
    picked = codes[::step][:args.sample]

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=8) as pool:
        flows = dict(zip(picked, pool.map(fetch_moneyflow, picked)))
    print(f"资金流 {sum(1 for v in flows.values() if v)}/{len(picked)} 只有效，"
          f"耗时 {time.time() - t0:.0f}s")

    # 单趟：记录 (日期, 主力净流入率, 当日涨幅, 前瞻三元组, 池标记)
    # 池标记位：1=三倍量，2=回踩未走强
    records = []
    for code in picked:
        flow = flows.get(code)
        if not flow:
            continue
        d = _prep(_fetch_long(code, args.days))
        if d is None:
            continue
        n = len(d["closes"])
        dates, closes = d["dates"], d["closes"]
        for i in range(MIN_BARS, n - HORIZON):
            row = flow.get(dates[i])
            if row is None:
                continue
            fwd = forward(d, i)
            if fwd is None:
                continue
            flag = 0
            if triple_volume(d, i, require_ma60=True):
                flag |= 1
            avg5 = float(np.mean(d["volumes"][i - 5:i]))
            if avg5 > 0:
                vr = float(d["volumes"][i]) / avg5
                box = d["box_high"][i]
                if not np.isnan(box) and closes[i] > box and 1.0 <= vr < 3.0:
                    amplitude = d["highs"][i] - d["lows"][i]
                    shadow = min(d["opens"][i], closes[i]) - d["lows"][i]
                    conf = 0
                    if closes[i] > d["opens"][i] or (amplitude > 0 and shadow >= amplitude / 3):
                        conf += 10
                    if closes[i] > d["ma5"][i]:
                        conf += 5
                    if closes[i] > d["ma20"][i]:
                        conf += 5
                    if d["dif"][i] > d["dea"][i]:
                        conf += 5
                    if conf <= 15:
                        flag |= 2
            records.append((dates[i], row[0], row[1], row[2], fwd[0], fwd[1], fwd[2], flag))

    print(f"有效观测 {len(records)} 条")

    # 横截面分位：同一天内按主力净流入率排名
    by_date = defaultdict(list)
    for rec in records:
        by_date[rec[0]].append(rec[1])
    sorted_ratio = {date: sorted(v) for date, v in by_date.items()}
    by_date.clear()

    def pct(rec):
        pool = sorted_ratio.get(rec[0])
        if not pool:
            return 50.0
        return bisect.bisect_right(pool, rec[1]) / len(pool) * 100

    enriched = [(pct(r), r) for r in records]
    print(f"平均每日有效样本 {len(records) / max(1, len(sorted_ratio)):.0f} 条")

    def sub(flag=0):
        return [r[4:7] for _, r in enriched if (not flag or r[7] & flag)]

    emit("【A. 全市场：主力净流入率的横截面分位】", [
        (f"分位 {lo}~{lo + 10}% 加速流入", [r[4:7] for p, r in enriched if lo <= p < lo + 10])
        for lo in range(0, 100, 10)
    ], note="分位越高＝当日主力净流入率在同日全市场中排名越靠前")

    emit("【B. 三倍量池：主力净流入率分位】", [
        (f"分位 {lo}~{lo + 25}%", [r[4:7] for p, r in enriched
                                   if r[7] & 1 and lo <= p < lo + 25])
        for lo in range(0, 100, 25)
    ])

    emit("【C. 回踩未走强池：主力净流入率分位】", [
        (f"分位 {lo}~{lo + 25}%", [r[4:7] for p, r in enriched
                                   if r[7] & 2 and lo <= p < lo + 25])
        for lo in range(0, 100, 25)
    ])

    flow_bands = [(0, 33, "净流入低位"), (33, 67, "净流入中位"), (67, 100, "净流入高位")]
    chg_bands = [(-1.0, 0.0, "下跌"), (0.0, 0.03, "微涨0~3%"),
                 (0.03, 0.07, "中涨3~7%"), (0.07, 1.0, "大涨>7%")]
    for name, flag, note in (("全市场", 0, ""),
                             ("三倍量池", 1, ""),
                             ("回踩未走强池", 2, "")):
        buckets = []
        for fl, fh, flabel in flow_bands:
            for cl, ch, clabel in chg_bands:
                rows = [r[4:7] for p, r in enriched
                        if (not flag or r[7] & flag) and fl <= p < fh and cl <= r[3] < ch]
                buckets.append((f"{flabel} × {clabel}", rows))
        emit(f"【D. {name}：主力净流入 × 当日涨幅 二维】", buckets,
             note="核心检验：『资金进但股价没涨』是否才是真正的吸筹")


if __name__ == "__main__":
    main()
