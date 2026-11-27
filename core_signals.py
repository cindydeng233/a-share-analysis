"""三指标共振第一版：趋势、资金与机构行为代理。

所有分数均为可解释规则评分。“隐性资金”和“机构活跃度”是成交行为代理，
不代表识别到真实账户，也不等同于券商专有指标。
"""
from __future__ import annotations


def _num(source, key: str, default: float = 0.0) -> float:
    try:
        value = source.get(key, default) if isinstance(source, dict) else getattr(source, key, default)
        return float(value or 0)
    except (TypeError, ValueError):
        return default


def _clip(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 1)


def _gs(source, technical: dict | None) -> dict:
    technical = technical or {}
    stage = int(_num(technical, "stage_code", _num(source, "stage_code", 0)))
    price = _num(source, "price", _num(technical, "latest", _num(source, "weekly_close")))
    ma20 = _num(technical, "ma20")
    ma60 = _num(technical, "ma60")
    ma30w = _num(source, "ma30_week", _num(technical, "ma30_week"))
    slope = _num(source, "ma30_slope", _num(technical, "ma30_slope"))
    macd = _num(technical, "macd", _num(source, "macd"))
    # 必须和上一行一样回落到 source：调用方常常不传 technical，
    # 否则 DEA 恒为 0，金叉判定会退化成“DIF 是否在零轴上方”。
    macd_signal = _num(technical, "macd_signal", _num(source, "macd_signal"))
    gain13 = _num(source, "gain13_week", _num(technical, "gain13_week"))
    breakout = bool((source.get("breakout_week") if isinstance(source, dict) else False) or "放量突破20日高点" in technical.get("signal_reasons", []))
    score = 50.0
    reasons = []

    if stage == 2:
        score += 20; reasons.append("周线第二阶段")
    elif stage == 1:
        score += 5; reasons.append("周线筑底")
    elif stage == 3:
        score -= 10; reasons.append("周线筑顶")
    elif stage == 4:
        score -= 25; reasons.append("周线下跌")
    if ma30w > 0:
        score += 10 if price > ma30w else -10
        score += max(-10, min(15, slope * 1.2))
        reasons.append("30周线上方" if price > ma30w else "30周线下方")
    elif ma60 > 0:
        score += 12 if price > ma60 else -12
        if ma20 > ma60 > 0:
            score += 8; reasons.append("MA20/60多头")
        elif 0 < ma20 < ma60:
            score -= 8; reasons.append("MA20/60空头")
    if macd or macd_signal:
        if macd > macd_signal and macd > 0:
            score += 12; reasons.append("MACD零轴上方偏强")
        elif macd < macd_signal and macd < 0:
            score -= 12; reasons.append("MACD零轴下方偏弱")
    if breakout:
        score += 10; reasons.append("放量突破")
    if 5 <= gain13 <= 35:
        score += 5
    if bool(source.get("far_from_breakout")) if isinstance(source, dict) else False:
        score -= 12; reasons.append("偏离突破点较远")
    score = _clip(score)
    label = "G" if score >= 70 else ("S" if score <= 35 else "观察")
    return {"score": score, "label": label, "reasons": reasons or ["趋势数据不足"]}


def _capital(source, price_change: float, volume_ratio: float) -> dict:
    current = _num(source, "main_net_inflow")
    ratio = _num(source, "main_net_ratio")
    five = _num(source, "five_day_main_net")
    super_large = _num(source, "super_large_net")
    available = bool(current or ratio or five or super_large or (source.get("flow_available") is True if isinstance(source, dict) else False))
    if not available:
        return {"score": 50.0, "label": "数据不足", "proxy": "低置信", "confidence": "低", "reasons": ["资金字段缺失"]}
    score = 50.0
    reasons = []
    score += 14 if current > 0 else (-14 if current < 0 else 0)
    score += 14 if five > 0 else (-14 if five < 0 else 0)
    score += 12 if super_large > 0 else (-12 if super_large < 0 else 0)
    score += max(-18, min(18, ratio * 1.5))
    if current > 0: reasons.append("当前主力净流入")
    if current < 0: reasons.append("当前主力净流出")
    if five > 0: reasons.append("5日资金为正")
    if five < 0: reasons.append("5日资金为负")

    proxy = "无明显隐性信号"
    if current > 0 and price_change <= 1.0 and 0.6 <= volume_ratio <= 2.5:
        score += 6; proxy = "隐性承接"; reasons.append("价弱但资金承接")
    elif current < 0 and price_change >= 0 and volume_ratio >= 1.0:
        score -= 6; proxy = "隐性派发"; reasons.append("价涨但资金流出")
    score = _clip(score)
    label = "强流入" if score >= 72 else ("偏流入" if score >= 58 else ("强流出" if score <= 28 else ("偏流出" if score <= 42 else "分歧")))
    confidence = "高" if sum(bool(v) for v in (current, ratio, five, super_large)) >= 3 else "中"
    return {"score": score, "label": label, "proxy": proxy, "confidence": confidence, "reasons": reasons or ["资金方向分歧"]}


def _institution(source, technical: dict | None, capital: dict, price_change: float, volume_ratio: float) -> dict:
    technical = technical or {}
    super_large = _num(source, "super_large_net")
    five = _num(source, "five_day_main_net")
    stage = int(_num(source, "stage_code", _num(technical, "stage_code", 0)))
    score = 45.0
    reasons = []
    if capital.get("confidence") == "低":
        return {"score": 45.0, "label": "低置信", "confidence": "低", "reasons": ["缺少大单与持续资金数据"]}
    if super_large > 0:
        score += 22; reasons.append("超大单净流入")
    elif super_large < 0:
        score -= 22; reasons.append("超大单净流出")
    if five > 0:
        score += 15; reasons.append("资金具有持续性")
    elif five < 0:
        score -= 15
    if stage == 2:
        score += 8; reasons.append("趋势环境配合")
    elif stage == 4:
        score -= 8
    if 0.7 <= volume_ratio <= 2.2 and abs(price_change) <= 5:
        score += 7; reasons.append("量价运行较有序")
    elif volume_ratio >= 3 or abs(price_change) >= 8:
        score -= 8; reasons.append("短线波动过热")
    score = _clip(score)
    label = "活跃" if score >= 68 else ("一般" if score >= 45 else "低")
    confidence = "中" if capital.get("confidence") == "中" else "高"
    return {"score": score, "label": label, "confidence": confidence, "reasons": reasons or ["未见明显机构型行为"]}


def calculate_core_signals(source, technical: dict | None = None, market_score: float = 50.0) -> dict:
    """同时支持长线候选 dict 和自选股 Stock。"""
    price_change = _num(source, "change_pct")
    # Stock.change_pct 是 property，不会出现在 __dict__，显式再取一次。
    if not isinstance(source, dict):
        price_change = _num(source, "change_pct")
    volume_ratio = _num(technical or {}, "volume_ratio", _num(source, "volume_ratio", _num(source, "volume_ratio_week", 1.0)))
    gs = _gs(source, technical)
    capital = _capital(source, price_change, volume_ratio)
    institution = _institution(source, technical, capital, price_change, volume_ratio)
    bullish = sum((gs["score"] >= 60, capital["score"] >= 58, institution["score"] >= 58))
    bearish = sum((gs["score"] <= 40, capital["score"] <= 42, institution["score"] <= 42))
    if bullish == 3 and market_score >= 40:
        resonance, tone = "三项共振", "positive"
    elif bullish >= 2:
        resonance, tone = "两项确认", "watch"
    elif bearish >= 2:
        resonance, tone = "风险共振", "negative"
    elif gs["label"] == "S":
        resonance, tone = "趋势转弱", "negative"
    else:
        resonance, tone = "等待确认", "neutral"
    if market_score < 40 and tone == "positive":
        resonance, tone = "大盘弱，降级观察", "watch"
    return {"gs": gs, "capital": capital, "institution": institution,
            "resonance": resonance, "tone": tone, "market_score": round(float(market_score), 1)}


def resonance_priority(core: dict) -> int:
    """用于列表默认排序，优先展示共振明确的股票。"""
    return {
        "三项共振": 6,
        "两项确认": 5,
        "大盘弱，降级观察": 4,
        "等待确认": 3,
        "趋势转弱": 2,
        "风险共振": 1,
    }.get(str(core.get("resonance", "")), 0)


def combine_recommendation(source: dict, core: dict) -> dict:
    """把 Weinstein 趋势基础分与三指标共振合成为最终推荐度。"""
    trend_score = _num(source, "trend_score", _num(source, "recommendation_score"))
    gs = core.get("gs", {})
    capital = core.get("capital", {})
    institution = core.get("institution", {})
    gs_score = _num(gs, "score", 50)
    capital_score = _num(capital, "score", 50)
    institution_score = _num(institution, "score", 45)

    # 三指标内部权重：GS 15、资金 15、机构活跃 10，归一到 100 分。
    core_score = gs_score * 0.375 + capital_score * 0.375 + institution_score * 0.25
    raw_score = trend_score * 0.60 + core_score * 0.40
    score = raw_score
    gates: list[str] = []
    resonance = str(core.get("resonance", "等待确认"))

    if resonance == "风险共振":
        score = min(score, 49.9)
        gates.append("风险共振，限制为谨慎")
    elif gs.get("label") == "S":
        score = min(score, 64.9)
        gates.append("GS为S，不进入重点关注")
    if capital_score <= 28:
        score = min(score, 64.9)
        gates.append("资金强流出，最高观察")
    if (gs_score + capital_score + institution_score) / 3 < 45:
        score = min(score, 55.0)
        gates.append("三指标均值偏低")
    if resonance in {"等待确认", "大盘弱，降级观察"}:
        score = min(score, 79.9)
        gates.append("共振未完成，不进入重点关注")

    score = _clip(score)
    if score >= 80:
        level = "重点关注"
    elif score >= 65:
        level = "关注"
    elif score >= 50:
        level = "观察"
    else:
        level = "谨慎"

    stage = str(source.get("stage", "阶段待确认"))
    if resonance == "三项共振":
        basis = f"三项共振 · {stage}"
    elif resonance == "两项确认":
        basis = f"两项确认 · {capital.get('label', '资金待确认')}"
    elif resonance == "风险共振":
        basis = "风险共振 · 不追高"
    elif gs.get("label") == "S":
        basis = "GS为S · 趋势转弱"
    elif gs.get("label") == "G" and capital.get("confidence") == "低":
        basis = "趋势强 · 资金待确认"
    else:
        basis = f"{resonance} · {capital.get('label', '资金待确认')}"

    explanation = (
        f"趋势基础分 {trend_score:.1f}×60% + 三指标分 {core_score:.1f}×40%"
        + ("；" + "；".join(gates) if gates else "")
    )
    return {
        "score": score,
        "raw_score": round(raw_score, 1),
        "trend_score": round(trend_score, 1),
        "core_score": round(core_score, 1),
        "level": level,
        "basis": basis,
        "explanation": explanation,
        "gates": gates,
    }
