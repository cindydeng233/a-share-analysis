from fast_dates import minute_date
"""Experimental pre-breakout signals. Pure decisions, no orders or account edits."""
from datetime import datetime, timedelta
import math

from strategy_engine import expected_bar_date, quote_fresh, ema, mean

VERSION = 2
SLOTS = ("1030", "1130", "1400", "1500")
SLOTS15 = ('0945','1000','1015','1030','1045','1100','1115','1130',
           '1315','1330','1345','1400','1415','1430','1445','1500')


SLOTS5 = tuple(f'{m//60:02d}{m%60:02d}' for start, end in ((575,690),(785,900)) for m in range(start,end+1,5))

def trading(now):
    from strategy_engine import is_trading_day
    hm = now.strftime("%H:%M")
    return is_trading_day(now) and ("09:30" <= hm < "11:30" or "13:00" <= hm < "15:00")


def minute_evidence(raw, now, interval=60):
    """Tencent end-stamped minute bars; require one minute after the period end."""
    bars = {}
    slots = SLOTS5 if interval == 5 else SLOTS15 if interval == 15 else SLOTS
    for r in raw or []:
        try:
            stamp = str(r[0])[:12]
            end = minute_date(stamp)
            o, c, h, low, v = map(float, r[1:6])
            if stamp[8:] not in slots or end + timedelta(minutes=1) > now:
                continue
            if not all(math.isfinite(x) for x in (o, c, h, low, v)):
                continue
            if min(o, c, low) <= 0 or h < max(o, c, low) or low > min(o, c) or v <= 0:
                continue
            bars[stamp] = (stamp, o, c, h, low, v)
        except (ValueError, TypeError, IndexError):
            continue
    rows = [bars[k] for k in sorted(bars)]
    today = now.strftime("%Y%m%d")
    expected = [today+s for s in slots
                if minute_date(today+s) + timedelta(minutes=1) <= now]
    if not expected or len(rows) < 35 or rows[-1][0] != expected[-1]:
        return {"available": False, "reason": f"等待今日已完成的{interval}分钟K线；缺失或延迟时不升级"}
    last = rows[-1]
    peers = [b[5] for b in rows if b[0][:8] < today and b[0][8:] == last[0][8:]][-5:]
    if len(peers) < 3:
        return {"available": False, "reason": "同时间段历史量能不足3日"}
    closes = [b[2] for b in rows]
    dif = [a-b for a,b in zip(ema(closes,12),ema(closes,26))]
    dea = ema(dif,9)
    day_rows = [b for b in rows if b[0][:8] == today]
    return {"available": True, "stamp": last[0], "close": last[2], "open": last[1],
            "atr": mean([max(rows[i][3]-rows[i][4],abs(rows[i][3]-rows[i-1][2]),abs(rows[i][4]-rows[i-1][2])) for i in range(max(1,len(rows)-14),len(rows))]),
            "high": last[3], "low": last[4], "previous_low": rows[-2][4],
            "previous_high": rows[-2][3], "previous_close": rows[-2][2],
            "day_low": min(b[4] for b in day_rows), "volume_ratio": last[5]/mean(peers),
            "volume_days": len(peers), "rising": dif[-1] > dif[-2] and dif[-1]-dea[-1] >= dif[-2]-dea[-2]}


def evaluate(item, quote=None, raw=None, now=None):
    now = now or datetime.now()
    p = item
    result = {"version": VERSION, "actionable": False, "status": "等待触发", "reason": "",
              "plan_date": p["bar_date"], "valid_date": now.strftime("%Y%m%d"),
              "stop": p["stop"], "pressure": p.get("pressure",0), "signal_at": "",
              "quote_at": (quote or {}).get("updated_at", ""), "buy_min": 0, "buy_max": 0,
              "code": p.get("code", ""), "name": p.get("name", ""),
              "risk_budget": "模拟单笔风险不超过账户总资产0.25%；未配置总资产，不生成股数",
              "cancel": "跌破失效位取消；超出买区不追价；当日有效；次日重新评估",
              "followup": "突破大平台并获量能确认后再评估加仓；3个交易日未启动重新评估",
              "limitations": "实验规则，优先模拟；行业、公告与除权未完整核验；T+1及跳空可能扩大损失"}
    def finish(status, reason):
        result.update(status=status, reason=reason)
        return result
    if p.get("trend") != "上升" or p.get("slope60",0) <= 0 or p.get("dif",-1) < 0 or p.get("dea",-1) < 0:
        return finish("仅观察·趋势未合格", "下降与逆势修复不发提前试仓信号；需60日线向上、站上均线且MACD在零轴上方")
    if not ((p.get("contract") or p.get("shrink")) and p.get("rising")):
        return finish("仅观察·蓄势未完成", "需缩量或收窄至少一项，且日线动能回升")
    if (p.get("relative_percentile") or 0) < 50:
        return finish("仅观察·相对强度不足", "同日扫描样本20日涨幅排名需达到50%，并非行业超额收益")
    if p["bar_date"] != expected_bar_date(now):
        return finish("数据待更新", "日线尚未对齐；暂停买点判断")
    if not trading(now):
        return finish("非交易时段·观察计划", "盘前、午休或收盘后不显示当前可买；交易时段重新确认")
    if not quote or not quote_fresh(quote.get("updated_at"), now):
        return finish("报价待更新", "需要180秒内的实时报价")
    price = quote.get("price",0)
    if not isinstance(price,(int,float)) or not math.isfinite(price) or price <= 0:
        return finish("报价待更新", "有效现价缺失")
    day_low = quote.get('low',0)
    if not isinstance(day_low,(int,float)) or not math.isfinite(day_low) or not 0 < day_low <= price:
        return finish("报价待更新", "今日最低价缺失或异常，无法排除盘中曾经破位")
    if price <= p["stop"] or (0 < quote.get("low",0) <= p["stop"]):
        return finish("计划取消·破位", "现价或今日最低价已跌破预设失效位")
    if price >= p["trigger"]:
        return finish("已到平台突破位", "提前埋伏窗口结束；转为观察突破确认，不追价")
    m = minute_evidence(raw,now)
    if not m["available"]:
        return finish("分钟数据待确认", m["reason"])
    result.update(signal_at=m["stamp"], volume_ratio=round(m["volume_ratio"],2), volume_days=m["volume_days"])
    result['evidence'] = m
    if m["day_low"] <= p["stop"]:
        return finish("计划取消·破位", "今日已完成分钟线曾跌破失效位，反弹不恢复本日信号")
    support = p["support"]
    pullback = support*0.99 <= m["day_low"] <= support*1.01 and m["close"] >= support and m["close"] > m["previous_close"]
    early = m["close"] > m["previous_high"] and m["close"] >= p["trigger"]*0.98
    if not (m["rising"] and m["close"] > m["open"] and m["volume_ratio"] >= 1.2 and (pullback or early)):
        return finish("等待企稳／转强", "需完成60分钟回踩收复或突破前一周期高点，动能向上且同时间段量比≥1.2")
    lower = max(support, m["close"]*0.995) if pullback else max(p["trigger"]*0.98,m["previous_high"]+0.01)
    upper = min(p["trigger"]-0.01, m["close"]*1.005, support*1.02 if pullback else p["trigger"]-0.01)
    lower, upper = round(lower+0.005,2), round(upper-0.005,2)
    result.update(buy_min=lower,buy_max=upper,kind="回踩企稳试仓" if pullback else "平台突破前试仓")
    if lower > upper or not lower <= price <= upper:
        return finish("价格不在试仓区", "已出现技术触发，但现价偏离触发买区；不追价、不接回落")
    risk = upper-p["stop"]
    reward = p.get("pressure",0)-upper
    result.update(risk_pct=round(risk/upper*100,2), reward_risk=round(reward/risk,2) if risk>0 else 0)
    if risk <= 0 or risk/upper > 0.06:
        return finish("暂缓·止损距离不合适", "按买区上限计算，结构失效距离需在0至6%以内")
    if reward <= 0 or reward/risk < 2:
        return finish("暂缓·上方空间不足", "需有已知压力位，且到压力位的空间至少为风险距离2倍；缺失不作无限空间")
    result["actionable"] = True
    return finish("可试仓·待人工核验", "趋势、蓄势、已完成60分钟转强、同时间段量能和风险条件通过；先核对公告与行业，再小仓尝试")


def pending_plan(p, trial, quote=None, now=None):
    """A prequalified observation plan, never an executable entry range."""
    now = now or datetime.now()
    allowed = {'非交易时段·观察计划', '分钟数据待确认', '等待企稳／转强'}
    if trial.get('status') not in allowed or trial.get('actionable'):
        return None
    price = (quote or {}).get('price',0) if trading(now) else p['close']
    if not p['stop'] < price < p['trigger']:
        return None
    # Upper bound of a possible pullback zone, not a promise of execution.
    reference = min(p['support']*1.02, p['trigger']-0.01)
    risk = reference-p['stop']
    reward = p.get('pressure',0)-reference
    if reference <= 0 or risk <= 0 or risk/reference > .06 or reward/risk < 2:
        return None
    day = now
    if now.strftime('%H:%M') >= '15:05':
        day += timedelta(days=1)
    while day.weekday()>=5:
        day += timedelta(days=1)
    return {'status':'次日待观察' if day.date()!=now.date() else '今日待触发',
            'valid_date':day.strftime('%Y-%m-%d'), 'reference':round(reference,2),
            'stop':p['stop'], 'risk_pct':round(risk/reference*100,2),
            'reward_risk':round(reward/risk,2),
            'condition':'等待回踩支撑后60分钟转强，同时间段量比≥1.2；触发时重新核验买区与风险',
            'reason':trial['reason'], 'actionable':False}
