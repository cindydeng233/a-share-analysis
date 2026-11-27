"""可解释的 A 股个人分析核心。

第一版刻意不依赖 pandas/第三方行情接口：数据从 data/stocks.csv 读取，
后续可把同样字段映射到实时行情或授权数据源。
"""

from __future__ import annotations

import csv
import math
from dataclasses import asdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable


def _number(value: str | float | int | None, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    try:
        return float(str(value).replace(",", "").replace("%", ""))
    except (TypeError, ValueError):
        return default


@dataclass
class Stock:
    code: str
    name: str
    industry: str
    price: float
    prev_close: float
    ma5: float
    ma20: float
    ma60: float
    volume_ratio: float
    rsi: float
    macd: float
    main_net_inflow: float
    main_net_ratio: float
    five_day_main_net: float
    super_large_net: float
    industry_rank: float
    roe: float
    gross_margin: float
    debt_ratio: float
    pe: float
    atr20: float
    high20: float
    low20: float
    is_st: bool = False
    suspended: bool = False
    holding_qty: float = 0.0
    holding_cost: float = 0.0
    updated_at: str = ""

    @property
    def change_pct(self) -> float:
        return (self.price / self.prev_close - 1) * 100 if self.prev_close else 0.0

    @property
    def holding(self) -> bool:
        return self.holding_qty > 0 and self.holding_cost > 0


def load_stocks(path: str | Path) -> list[Stock]:
    path = Path(path)
    if not path.exists():
        return []
    rows: list[Stock] = []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        for raw in csv.DictReader(fh):
            rows.append(
                Stock(
                    code=str(raw.get("code", "")).zfill(6),
                    name=raw.get("name", "未知") or "未知",
                    industry=raw.get("industry", "其他") or "其他",
                    price=_number(raw.get("price")),
                    prev_close=_number(raw.get("prev_close")),
                    ma5=_number(raw.get("ma5")),
                    ma20=_number(raw.get("ma20")),
                    ma60=_number(raw.get("ma60")),
                    volume_ratio=_number(raw.get("volume_ratio"), 1),
                    rsi=_number(raw.get("rsi"), 50),
                    macd=_number(raw.get("macd")),
                    main_net_inflow=_number(raw.get("main_net_inflow")),
                    main_net_ratio=_number(raw.get("main_net_ratio")),
                    five_day_main_net=_number(raw.get("five_day_main_net")),
                    super_large_net=_number(raw.get("super_large_net")),
                    industry_rank=_number(raw.get("industry_rank"), 50),
                    roe=_number(raw.get("roe")),
                    gross_margin=_number(raw.get("gross_margin")),
                    debt_ratio=_number(raw.get("debt_ratio"), 50),
                    pe=_number(raw.get("pe")),
                    atr20=_number(raw.get("atr20")),
                    high20=_number(raw.get("high20")),
                    low20=_number(raw.get("low20")),
                    is_st=str(raw.get("is_st", "")).lower() in {"1", "true", "yes", "是"},
                    suspended=str(raw.get("suspended", "")).lower() in {"1", "true", "yes", "是"},
                    holding_qty=_number(raw.get("holding_qty")),
                    holding_cost=_number(raw.get("holding_cost")),
                    updated_at=raw.get("updated_at", "") or "",
                )
            )
    return rows


CSV_FIELDS = [
    "code", "name", "industry", "price", "prev_close", "ma5", "ma20", "ma60",
    "volume_ratio", "rsi", "macd", "main_net_inflow", "main_net_ratio",
    "five_day_main_net", "super_large_net", "industry_rank", "roe", "gross_margin",
    "debt_ratio", "pe", "atr20", "high20", "low20", "is_st", "suspended",
    "holding_qty", "holding_cost", "updated_at",
]


def save_stocks(path: str | Path, stocks: Iterable[Stock]) -> None:
    """原子写回自选股文件，避免浏览器刷新时留下半截 CSV。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(path.suffix + ".tmp")
    with temp_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for stock in stocks:
            row = asdict(stock)
            row["is_st"] = str(bool(row["is_st"])).lower()
            row["suspended"] = str(bool(row["suspended"])).lower()
            writer.writerow({field: row.get(field, "") for field in CSV_FIELDS})
    temp_path.replace(path)


def blank_stock(code: str, name: str = "", industry: str = "其他") -> Stock:
    """创建一个待填充行情的自选股记录。"""
    return Stock(
        code=code, name=name or code, industry=industry or "其他", price=0, prev_close=0,
        ma5=0, ma20=0, ma60=0, volume_ratio=1, rsi=50, macd=0,
        main_net_inflow=0, main_net_ratio=0, five_day_main_net=0, super_large_net=0,
        industry_rank=50, roe=0, gross_margin=0, debt_ratio=50, pe=0, atr20=0,
        high20=0, low20=0,
    )


def _clip(value: float, low: float = 0, high: float = 100) -> float:
    return max(low, min(high, value))


def technical_resonance(stock: Stock) -> bool:
    """均线定方向、MACD 定节奏的基础候选条件。

    这是资金/基本面字段缺失时的降级观察信号，不等同于买入确认。
    """
    return bool(
        not stock.is_st
        and not stock.suspended
        and stock.price > stock.ma20 > stock.ma60 > 0
        and stock.ma5 > stock.ma20
        and stock.macd > 0
        and stock.rsi < 78
    )


def score_stock(stock: Stock) -> dict:
    """返回透明的分项评分。分数不是收益承诺，只是排序工具。"""
    trend = 0.0
    if stock.price > stock.ma20 > 0:
        trend += 12
    if stock.ma5 > stock.ma20 > stock.ma60 > 0:
        trend += 8
    if stock.macd > 0:
        trend += 3
    if stock.volume_ratio >= 1.2:
        trend += 2
    trend = _clip(trend, 0, 25)

    capital = 0.0
    capital += _clip(stock.main_net_ratio * 2.5, 0, 12)
    capital += 7 if stock.five_day_main_net > 0 else 0
    capital += 6 if stock.super_large_net > 0 else 0
    capital = _clip(capital, 0, 25)

    industry = _clip((101 - stock.industry_rank) / 100 * 15, 0, 15)

    fundamentals = 0.0
    fundamentals += _clip(stock.roe / 2.0, 0, 8)
    fundamentals += _clip(stock.gross_margin / 10.0, 0, 5)
    fundamentals += _clip((60 - stock.debt_ratio) / 12, 0, 4)
    fundamentals += 3 if 0 < stock.pe <= 40 else (1 if stock.pe > 40 else 0)
    fundamentals = _clip(fundamentals, 0, 20)

    risk = 5.0
    if stock.rsi >= 78:
        risk -= 3
    if stock.change_pct >= 8:
        risk -= 2
    if stock.volume_ratio >= 3:
        risk -= 1
    if stock.is_st or stock.suspended:
        risk = 0
    risk = _clip(risk, 0, 5)

    total = round(trend + capital + industry + fundamentals + risk, 1)
    reasons = []
    if trend >= 18:
        reasons.append("趋势和均线结构较强")
    if capital >= 16:
        reasons.append("主力资金指标偏强")
    if industry >= 10:
        reasons.append("所属行业相对活跃")
    if fundamentals >= 13:
        reasons.append("基本面质量较好")
    if stock.rsi >= 78:
        reasons.append("短线偏热，避免追高")
    if stock.main_net_ratio < 0:
        reasons.append("当日主力资金流出")
    if technical_resonance(stock):
        reasons.append("均线与 MACD 共振，可观察回踩或放量确认")
    if not reasons:
        reasons.append("信号不足，等待更多确认")
    return {
        "score": total,
        "trend": round(trend, 1),
        "capital": round(capital, 1),
        "industry": round(industry, 1),
        "fundamentals": round(fundamentals, 1),
        "risk": round(risk, 1),
        "reasons": reasons,
    }


def levels(stock: Stock) -> dict:
    """用 ATR、成本和近期高低点生成参考价位。"""
    entry = stock.price
    atr = stock.atr20 if stock.atr20 > 0 else max(entry * 0.03, 0.01)
    base = stock.holding_cost if stock.holding else entry
    stop = min(base - 1.5 * atr, stock.low20 if stock.low20 > 0 else base * 0.93)
    stop = max(stop, base * 0.80)
    risk_per_share = max(base - stop, atr)
    tp1 = max(base + 2 * risk_per_share, stock.high20 if stock.high20 > base else 0)
    tp2 = base + 3 * risk_per_share
    return {"stop": round(stop, 2), "tp1": round(tp1, 2), "tp2": round(tp2, 2)}


def decision(stock: Stock, scored: dict, price_tolerance: float = 0.003) -> str:
    levels_ = levels(stock)
    if stock.suspended:
        return "停牌，无法判断"
    if stock.is_st:
        return "ST，过滤"
    if stock.holding:
        if stock.price <= levels_["stop"] * (1 + price_tolerance):
            return "止损提醒"
        if stock.price >= levels_["tp1"] * (1 - price_tolerance):
            return "止盈观察"
        if scored["score"] >= 72:
            return "继续持有"
        if scored["score"] >= 58:
            return "谨慎持有"
        return "减仓观察"
    if scored["score"] >= 78 and stock.rsi < 78:
        return "买入观察"
    if scored["score"] >= 65:
        return "等待确认"
    if technical_resonance(stock):
        return "技术面观察"
    return "暂不推荐"


def analyze(stocks: Iterable[Stock]) -> list[dict]:
    output = []
    for stock in stocks:
        scored = score_stock(stock)
        output.append({"stock": stock, "score": scored, "levels": levels(stock), "decision": decision(stock, scored)})
    return sorted(output, key=lambda x: x["score"]["score"], reverse=True)


def candidate_results(results: list[dict], limit: int | None = None) -> list[dict]:
    """返回候选；综合信号为空时降级展示技术面共振标的。

    降级结果会显式标注“技术面观察”，持仓标的再注明“持仓复核”，避免把
    缺少资金/基本面字段的数据误报成完整买入建议。
    """
    eligible = [r for r in results if r["decision"] in {"买入观察", "等待确认"}]
    if eligible:
        return eligible[:limit] if limit else eligible
    fallback = []
    for result in results:
        stock = result["stock"]
        if not technical_resonance(stock):
            continue
        item = dict(result)
        item["decision"] = "技术面观察（持仓复核）" if stock.holding else "技术面观察"
        fallback.append(item)
    return fallback[:limit] if limit else fallback


def markdown_report(results: list[dict], generated_at: str | None = None, indexes: list | None = None, sentiment: dict | None = None, capital_rank: list | None = None, capital_outflow: list | None = None, intraday_signals: dict[str, dict] | None = None, youzi: dict | None = None) -> str:
    generated_at = generated_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    eligible = candidate_results(results)
    held = [r for r in results if r["stock"].holding]
    lines = [
        "# A 股个人分析报告",
        "",
        f"> 生成时间：{generated_at}（仅供研究，不构成投资建议）",
        "",
    ]
    if indexes:
        lines += ["## 主要指数", "", "| 指数 | 最新 | 涨跌幅 | 日内高 | 日内低 | MA5 | MA10 | MA20 | MA60 | 年线 | RSI | MACD | 更新时间 |", "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
        for item in indexes:
            lines.append(f"| {item.code} {item.name} | {item.price:.2f} | {item.change_pct:+.2f}% | {item.high:.2f} | {item.low:.2f} | {getattr(item, 'ma5', 0):.2f} | {getattr(item, 'ma10', 0):.2f} | {getattr(item, 'ma20', 0):.2f} | {getattr(item, 'ma60', 0):.2f} | {getattr(item, 'ma250', 0):.2f} | {getattr(item, 'rsi', 0):.1f} | {getattr(item, 'macd', 0):.2f} | {item.updated_at} |")
            alerts = getattr(item, "alerts", ()) or ()
            if alerts:
                lines.append(f"- **{item.name} 指标提醒：**" + "；".join(str(alert) for alert in alerts))
        lines.append("")
    if sentiment:
        limit_summary = (f"；涨停 {sentiment['limit_up']} 只，跌停 {sentiment['limit_down']} 只" if sentiment.get("limit_up") is not None else "")
        lines += [
            "## 市场情绪",
            "",
            f"**{sentiment['label']} · {sentiment['score']:.1f}/100**",
            "",
            f"上涨 {sentiment['up']} 只，下跌 {sentiment['down']} 只，平盘 {sentiment['flat']} 只；主要指数平均涨跌幅 {sentiment['avg_change']:+.2f}%{limit_summary}。",
            f"指数分项 {sentiment['index_score']:.1f}，均线趋势分项 {sentiment.get('trend_score', 50):.1f}，涨跌广度分项 {sentiment['breadth_score']:.1f}。范围：{sentiment['scope']}。",
            "",
        ]
    if capital_rank:
        lines += ["## 主力资金持续流入排行榜（主板前 10）", "", "> 3日同向优先，不足时补充2日、1日同向候选；金额为同向日累计净流入。", ""]
        groups = [
            ("A 股主板", [item for item in capital_rank if item.code.startswith(("000", "001", "002", "003", "600", "601", "603", "605"))][:10]),
        ]
        for title, items in groups:
            lines += [f"### {title}", "", "| 排名 | 股票 | 最新价 | 涨跌幅 | 3日主力净流入（亿元） | 最新日占比 | 持续天数 |", "|---:|---|---:|---:|---:|---:|---:|"]
            for rank, item in enumerate(items, 1):
                lines.append(f"| {rank} | {item.code} {item.name} | {item.price:.2f} | {item.change_pct:+.2f}% | {item.main_net_inflow / 1e8:.2f} | {item.main_net_ratio:.2f}% | {getattr(item, 'sustained_days', 1)}日 |")
            lines.append("")
    if capital_outflow:
        lines += ["## 主力资金持续流出排行榜（主板前 10）", "", "> 3日同向优先，不足时补充2日、1日同向候选；金额为同向日累计净流出。最新日占比是单日快照，可能与3日累计方向相反。", ""]
        groups = [
            ("A 股主板", [item for item in capital_outflow if item.code.startswith(("000", "001", "002", "003", "600", "601", "603", "605"))][:10]),
        ]
        for title, items in groups:
            lines += [f"### {title}", "", "| 排名 | 股票 | 最新价 | 涨跌幅 | 3日主力净流出（亿元） | 最新日占比 | 持续天数 |", "|---:|---|---:|---:|---:|---:|---:|"]
            for rank, item in enumerate(items, 1):
                lines.append(f"| {rank} | {item.code} {item.name} | {item.price:.2f} | {item.change_pct:+.2f}% | {abs(item.main_net_inflow) / 1e8:.2f} | {item.main_net_ratio:.2f}% | {getattr(item, 'sustained_days', 1)}日 |")
            lines.append("")
    if youzi:
        lines += ["## 游资股票（龙虎榜近3个交易日）", "",
                  f"> 统计日期：{'、'.join(youzi.get('dates', [])) or '暂无'}；按公开营业部地址关键词识别活跃席位并按股票汇总。双向金额接近的股票归入分歧对冲，不同时进入进攻/撤退主榜。", ""]
        def _youzi_table(title, items, mode):
            out = [f"### {title}", "", "| 排名 | 股票 | 买入（万元） | 卖出（万元） | 净额（万元） | 买/卖席位 | 持续 | 等级/分数 |", "|---:|---|---:|---:|---:|---:|---:|---|"]
            for rank, item in enumerate(items[:10], 1):
                buy = float(item.get('buy_wan', 0) or 0); sell = float(item.get('sell_wan', 0) or 0); net = float(item.get('net_wan', buy - sell) or 0)
                out.append(f"| {rank} | {item.get('code', '')} {item.get('name', '')} | {buy:,.1f} | {sell:,.1f} | {net:+,.1f} | {int(item.get('buy_seat_count', 0) or 0)} / {int(item.get('sell_seat_count', 0) or 0)} | 买{int(item.get('buy_days', 0) or 0)}日 / 卖{int(item.get('sell_days', 0) or 0)}日 | {item.get('grade', '观察')} · {float(item.get('flow_score', 0) or 0):.0f}，{item.get('signal', '等待确认')} |")
            return out + [""]
        lines += _youzi_table("净进攻榜（前10）", youzi.get('attack_stocks', []), 'attack')
        lines += _youzi_table("净撤退榜（前10）", youzi.get('retreat_stocks', []), 'retreat')
        lines += _youzi_table("分歧对冲榜（前10）", youzi.get('dispute_stocks', []), 'dispute')
    lines += [
        "## 今日候选",
        "",
        "| 股票 | 评分 | 建议 | 主力净流入占比 | 买入参考价 | 止损 | 止盈一 | 止盈二 |",
        "|---|---:|---|---:|---:|---:|---:|---:|",
    ]
    for r in eligible[:10]:
        s, sc, lv = r["stock"], r["score"], r["levels"]
        lines.append(f"| {s.code} {s.name} | {sc['score']} | {r['decision']} | {s.main_net_ratio:.2f}% | {s.price:.2f} | {lv['stop']:.2f} | {lv['tp1']:.2f} | {lv['tp2']:.2f} |")
    lines += ["", "## 自选股与持仓", "", "> 波段支撑位和压力位基于已收盘日线 MA20/MA60、20 日突破和量能计算；动作需等日线确认，不因盘中几分钟波动反复跳变，仅作条件触发参考。", "", "| 股票 | 当前状态 | 评分 | 当前价 | 成本 | 波段支撑位（买入参考） | 波段压力位（卖出参考） | 波段动作 | 止损 | 止盈一 | 主要依据 |", "|---|---|---:|---:|---:|---:|---:|---|---:|---:|---|"]
    for r in held:
        s, sc, lv = r["stock"], r["score"], r["levels"]
        signal = (intraday_signals or {}).get(s.code, {})
        if signal.get("available"):
            buy, sell, action = f"{signal['buy_point']:.2f}", f"{signal['sell_point']:.2f}", signal["action"]
            if r["decision"] == "止损提醒":
                action = "风险退出"
            elif r["decision"] == "止盈观察":
                action = "分批卖出观察"
            if signal.get("signal") == "buy" and action != "买入":
                action = "买入 · " + action
            elif signal.get("signal") == "sell" and action != "卖出":
                action = "卖出 · " + action
        else:
            buy = sell = action = signal.get("reason", "暂无日线数据")
        lines.append(f"| {s.code} {s.name} | {r['decision']} | {sc['score']} | {s.price:.2f} | {s.holding_cost:.2f} | {buy} | {sell} | {action} | {lv['stop']:.2f} | {lv['tp1']:.2f} | {'；'.join(sc['reasons'])} |")
    lines += ["", "## 全部信号", "", "| 股票 | 评分 | 趋势 | 资金 | 行业 | 基本面 | 风险 | 信号 |", "|---|---:|---:|---:|---:|---:|---:|---|"]
    for r in results:
        s, sc = r["stock"], r["score"]
        lines.append(f"| {s.code} {s.name} | {sc['score']} | {sc['trend']} | {sc['capital']} | {sc['industry']} | {sc['fundamentals']} | {sc['risk']} | {r['decision']} |")
    lines += ["", "## 说明", "", "- 主力资金字段是数据源统计口径，不等同于真实主力账户行为。", "- 止盈止损是基于 ATR、近期高低点和成本的参考值，需要结合个人风险承受能力。", "- 盘中数据应显示更新时间，并在信号确认后再改变状态。"]
    return "\n".join(lines) + "\n"
