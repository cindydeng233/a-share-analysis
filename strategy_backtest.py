"""Deterministic cached-data replay; no downloads, trading, or parameter fitting."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
from statistics import mean

import strategy_engine as engine

ROOT = Path(__file__).resolve().parent


def locked(bar, previous_close, up):
    if previous_close <= 0:
        return True
    # Conservative 9.5% proxy for main-board 10% limit; see report limitations.
    return (bar[1] / previous_close >= 1.095 if up else bar[1] / previous_close <= 0.905)


def replay_trade(bars, signal_index, plan, hold=20):
    """Wait <=5 bars for close+volume confirmation, buy the following open."""
    entry_index = None
    for confirm in range(signal_index, min(signal_index+6, len(bars)-1)):
        b = bars[confirm]
        if b[2] <= plan["stop"]:
            return None
        volume_base = engine.mean([x[5] for x in bars[confirm-20:confirm]])
        if b[2] < plan["trigger"] or b[5] < volume_base*1.5:
            continue
        j = confirm+1
        if bars[j][5] <= 0 or locked(bars[j], b[2], True):
            return None
        raw_entry = bars[j][1]
        if not plan["stop"] < raw_entry <= plan["entry_max"]:
            return None
        entry_index = j
        break
    if entry_index is None:
        return None
    entry = raw_entry * 1.001  # 10bp slippage
    mae = min(0, bars[entry_index][4]/entry-1)
    exit_pending = bars[entry_index][4] <= plan["stop"]  # T+1: cannot exit entry day
    for j in range(entry_index+1, min(len(bars), entry_index+hold+31)):
        b = bars[j]
        mae = min(mae, b[4]/entry-1)
        stop_hit = b[4] <= plan["stop"] or exit_pending
        if stop_hit or j-entry_index >= hold:
            if b[5] <= 0 or locked(b, bars[j-1][2], False):
                exit_pending = True
                continue
            raw_exit = b[1] if exit_pending else (min(b[1], plan["stop"]) if stop_hit else b[2])
            net = (raw_exit*0.999*(1-0.0008))/(entry*(1+0.0003))-1
            return {"entry_index": entry_index, "exit_index": j, "return": net*100,
                    "mae": mae*100, "stopped": stop_hit, "days_to_entry": entry_index-signal_index}
    return None


def run(sample=150, days=500):
    from opportunity_service import universe
    known = {r["code"] for r in universe()}
    files = [p for p in (ROOT/"data"/"research_kline_cache").glob("*.json") if p.stem in known]
    files.sort(key=lambda p: hashlib.sha256(p.stem.encode()).hexdigest())
    files = files[:sample]
    sources = []
    all_dates = set()
    for p in files:
        raw = json.loads(p.read_text(encoding="utf-8"))
        rows = engine.closed_rows([list(r[:5])+[float(r[5])/100.0] for r in raw if len(r)>=6])
        if len(rows) < 150:
            continue
        sources.append((p.stem, rows))
        all_dates.update(b[0] for b in rows[max(119,len(rows)-days):])
    dates = sorted(all_dates)
    split_date = dates[int(len(dates)*0.7)] if dates else ""
    groups = defaultdict(lambda: {"signals": 0, "trades": []})
    for code, rows in sources:
        series = engine.prepare(rows)
        next_index = defaultdict(int)
        for i in range(max(119,len(rows)-days), len(rows)-26):
            for p in engine.candidates_at(series, i):
                key = p["strategy"]
                if i < next_index[key]:
                    continue
                split = "后段留出" if rows[i][0] >= split_date else "前段观察"
                group = groups[(key, split)]
                group["signals"] += 1
                trade = replay_trade(rows, i, p)
                next_index[key] = trade["exit_index"]+1 if trade else i+6
                if trade:
                    group["trades"].append(dict(trade, code=code, signal_day=rows[i][0]))
    summary = []
    for key, name in engine.STRATEGIES.items():
        for split in ("前段观察", "后段留出"):
            g = groups[(key,split)]
            t = g["trades"]
            summary.append(dict(name=name, split=split, signals=g["signals"], trades=len(t),
                                mean_return=mean(x["return"] for x in t) if t else 0,
                                win_rate=mean(x["return"]>0 for x in t)*100 if t else 0,
                                mean_mae=mean(x["mae"] for x in t) if t else 0,
                                stop_rate=mean(x["stopped"] for x in t)*100 if t else 0))
    report = {"version": engine.VERSION, "created_at": datetime.now().isoformat(timespec="seconds"),
              "sample": len(sources), "days": days, "split_date": split_date,
              "groups": summary, "sample_codes": [c for c,_ in sources],
              "method": f"固定规则不调参，按时间在 {split_date} 划分前70%与后30%。信号仅用当时已收盘K线；5日内收盘突破保存价位且量比≥1.5，次日开盘在买区内入场；最多持有20个交易日，同股同策略不重叠。T+1从买入次日才能卖；跳空按开盘价，买卖各0.1%滑点、佣金各0.03%、卖出税费0.05%。涨跌幅限制采用保守近似，不能成交时跳过买入或延期卖出。",
              "limitations": "这是缓存样本的事件研究，不是组合收益或实时胜率；样本来自当前股票池，存在幸存者偏差。未复原历史ST、除权事件、停牌制度及逐笔成交；成交额为收盘价×成交量估计。仅验证收盘突破执行分支，回踩与60分钟执行分支未验证。后段为时间留出检验，并非完全独立的前瞻实盘。没有完成退出的交易未计入，阈值尚未证明有效，不能把排序分解释为概率。",
              "trades": [dict(t,strategy=k,split=s) for (k,s),g in groups.items() for t in g["trades"]]}
    path = ROOT/"reports"/"strategy_backtest_v2.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k not in {"trades","sample_codes"}},ensure_ascii=False,indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample",type=int,default=150)
    parser.add_argument("--days",type=int,default=500)
    args = parser.parse_args()
    run(args.sample,args.days)
