"""大盘环境开关对现有策略的影响（只读研究脚本）。

思路：入场时先看指数状态，只在「大盘状态允许」时才接受信号。
出场统一用第一轮验证过的最优规则「止盈 +8%，最长持有 20 日」。

用法：python research_marketfilter.py --sample 1500
"""

from __future__ import annotations

import argparse
import heapq
import json
import statistics
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

import daily_pick as DP

from research_divergence_volume import MIN_BARS, _arrays, _fetch_long, triple_volume
from research_exit2 import simulate
from long_term_scan import _load_universe

MAX_HOLD = 20
CONCURRENT = 50
RULE = {"tp": 0.08, "hold": 20}

INDEXES = [("sh000001", "上证"), ("sh000300", "沪深300")]


def _fetch_index(symbol: str, count: int = 2000) -> list[list]:
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={quote(symbol)},day,,,{count},qfq"
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
    with urlopen(request, timeout=12) as response:
        node = (json.loads(response.read().decode("utf-8", errors="ignore")).get("data") or {}).get(symbol, {})
    rows = node.get("qfqday") or node.get("day") or []
    return [[str(r[0])[:10], float(r[2])] for r in rows]        # 日期、收盘


def _index_state(rows: list[list]) -> dict:
    closes = [r[1] for r in rows]
    n = len(closes)

    def ma(period, i):
        seg = closes[max(0, i - period + 1):i + 1]
        return sum(seg) / len(seg) if seg else 0.0

    return {
        "date": [r[0] for r in rows],
        "above20": [closes[i] > ma(20, i) > 0 for i in range(n)],
        "above60": [closes[i] > ma(60, i) > 0 for i in range(n)],
        "up20": [ma(20, i) > ma(20, i - 5) > 0 for i in range(n)],
        "bull": [ma(20, i) > ma(60, i) > 0 for i in range(n)],
        "ret20pos": [closes[i] > closes[i - 20] if i >= 20 else False for i in range(n)],
    }


def _filters(state: dict) -> dict:
    out = {}
    for key, label in INDEXES:
        st = state[key]
        d = st["date"]
        maps = {
            f"{label} > MA20": st["above20"],
            f"{label} > MA60": st["above60"],
            f"{label} MA20 上行": st["up20"],
            f"{label} MA20 > MA60": st["bull"],
            f"{label} 20日涨幅 > 0": st["ret20pos"],
            f"{label} > MA20 且 MA20 上行": [a and b for a, b in zip(st["above20"], st["up20"])],
        }
        for name, flags in maps.items():
            out[name] = dict(zip(d, flags))
    return out


def _collect(sample: int, days: int) -> dict:
    codes = sorted({str(i["code"]).zfill(6) for i in _load_universe()})
    step = max(1, len(codes) // sample)
    picked = codes[::step][:sample]
    raw = {"三倍量": [], "今日买点": []}
    for code in picked:
        bars = _fetch_long(code, days)
        if not bars:
            continue
        arrays = _arrays(bars)
        n = len(arrays["closes"])
        if n < MIN_BARS + MAX_HOLD + 60:
            continue
        dates = arrays["dates"]
        for i in range(MIN_BARS, n - MAX_HOLD):
            if not triple_volume(arrays, i, require_ma60=True):
                continue
            raw["三倍量"].append((dates[i], i, code))
            try:
                if DP.signal_at(arrays, i):
                    raw["今日买点"].append((dates[i], i, code))
            except Exception:
                pass
    return raw


def _prepare(signals: list[tuple], days: int) -> list[tuple]:
    """一次性算出每笔的（入场日, 出场日, 净收益, 逐日增量路径, 出场前浮盈, 品种）。"""
    by_code: dict[str, list[int]] = defaultdict(list)
    for _date, i, code in signals:
        by_code[code].append(i)
    details = []
    for code, idxs in by_code.items():
        arrays = _arrays(_fetch_long(code, days))
        closes, dates = arrays["closes"], arrays["dates"]
        for i in idxs:
            result = simulate(arrays, i, RULE)
            if result is None:
                continue
            ret, held, _reason = result
            deltas = [(dates[pos], (closes[pos] - closes[pos - 1]) / closes[i])
                      for pos in range(i + 1, i + held)]
            details.append((dates[i], dates[i + held], ret, deltas,
                            closes[i + held - 1] / closes[i] - 1, code))
    details.sort(key=lambda t: t[0])
    return details


def _run(details: list[tuple], keep, calendar: list[str], cal_index: dict) -> dict:
    heap: list[tuple[int, str]] = []
    open_codes: set[str] = set()
    accepted = []
    for entry_date, exit_date, ret, deltas, mark, code in details:
        if keep is not None and not keep.get(entry_date, False):
            continue
        ei = cal_index.get(entry_date)
        if ei is None:
            continue
        while heap and heap[0][0] <= ei:
            _, done = heapq.heappop(heap)
            open_codes.discard(done)
        if len(heap) >= CONCURRENT or code in open_codes:
            continue
        heapq.heappush(heap, (cal_index.get(exit_date, ei + 1), code))
        open_codes.add(code)
        accepted.append((entry_date, exit_date, ret, deltas, mark))

    if not accepted:
        return {"n": 0}
    pnl: dict[str, float] = defaultdict(float)
    notional = 1.0 / CONCURRENT
    rets = []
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
    total = equity - 1
    years = len(calendar) / 244
    annual = ((1 + total) ** (1 / years) - 1) * 100 if years > 0 and total > -1 else -100.0
    wins = [r for r in rets if r > 0]
    losses = [r for r in rets if r <= 0]
    return {
        "n": len(accepted), "total": total * 100, "annual": annual, "dd": max_dd * 100,
        "win": len(wins) / len(rets) * 100,
        "pl": statistics.mean(wins) / abs(statistics.mean(losses)) if wins and losses else 0.0,
        "mean": statistics.mean(rets) * 100,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=1500)
    parser.add_argument("--days", type=int, default=2600)
    args = parser.parse_args()

    state = {}
    for symbol, _label in INDEXES:
        rows = _fetch_index(symbol)
        if not rows:
            print(f"指数 {symbol} 取数失败")
            return
        state[symbol] = _index_state(rows)
        print(f"{symbol}: {len(rows)} 根日线（{rows[0][0]} ~ {rows[-1][0]}）")
    conditions = _filters(state)

    calendar = state["sh000001"]["date"]
    cal_index = {d: i for i, d in enumerate(calendar)}

    print(f"\n取信号中（样本 {args.sample} 只）…", flush=True)
    raw = _collect(args.sample, args.days)
    print(f"信号：三倍量 {len(raw['三倍量'])} 个，其中同时满足今日买点 {len(raw['今日买点'])} 个")
    print(f"回测区间 {calendar[0]} ~ {calendar[-1]}（{len(calendar)} 个交易日），"
          f"仓位上限 {CONCURRENT} 只，出场 止盈 +8% / 最长 20 日")

    for strategy in ("三倍量", "今日买点"):
        if not raw[strategy]:
            continue
        details = _prepare(raw[strategy], args.days)
        print(f"\n【{strategy}】可回测信号 {len(details)} 个")
        header = (f"{'大盘过滤条件':<30}{'成交':>7}{'放行率':>9}{'总收益':>10}{'年化':>8}"
                  f"{'最大回撤':>10}{'胜率':>8}{'盈亏比':>8}{'每笔均':>9}")
        print(header)
        print("-" * len(header))
        for label in ["无过滤（基准）"] + list(conditions):
            keep = None if label.startswith("无过滤") else conditions[label]
            stat = _run(details, keep, calendar, cal_index)
            if not stat["n"]:
                print(f"{label:<30}{'0':>7}")
                continue
            print(f"{label:<30}{stat['n']:>7}{stat['n'] / len(details) * 100:>8.1f}%"
                  f"{stat['total']:>9.1f}%{stat['annual']:>7.1f}%{stat['dd']:>9.1f}%"
                  f"{stat['win']:>7.1f}%{stat['pl']:>8.2f}{stat['mean']:>8.2f}%")


if __name__ == "__main__":
    main()
