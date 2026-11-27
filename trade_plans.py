"""Stable price levels and position-aware daily actions."""
from datetime import datetime
import math

from strategy_engine import expected_bar_date, quote_fresh, VERSION
from strategy_store import daily_plan, record

PLAN_VERSION = 10


def structural_levels(signal):
    f = signal.get("strategy_features") or {}
    if not f or f.get("version") != VERSION:
        return {}
    structure=f.get('pullback_structure') or {}
    support=float(structure.get('price',0) or 0)
    if structure.get('version') != 4 or structure.get('source') not in ('前平台','抬高低点','确认前低') or not math.isfinite(support) or support <= f['stop']:
        support=0
    return {"add": round(support, 2), "add_basis": structure.get('source','待形成'),
            "add_anchor_date": structure.get('anchor_date',''), "breakout": f["trigger"], "reduce": f["pressure"],
            "stop": f["stop"], "trend": f["trend"], "bar_date": f["bar_date"],
            "close": f["close"], "version": PLAN_VERSION,
            "entry_max": round(f["trigger"] + min(f["atr"]*0.5, f["trigger"]*0.03), 2)}


def _base_action(stock, signal, now=None):
    now = now or datetime.now()
    holding = stock.holding
    proposed = structural_levels(signal)
    result = {"label": "数据不足", "tier": "", "tone": "watch", "group": 5,
              "tier_rank": 2, "note": "日线数据待更新", "levels": {}, "reasons": [], "loss_pct": None}
    if not proposed:
        return result
    day = now.strftime("%Y-%m-%d")
    # Finalized bars feed the next day's plan; same-day plans never move intraday.
    if now.strftime("%H:%M") >= "15:05":
        from datetime import timedelta
        next_day = now + timedelta(days=1)
        while next_day.weekday() >= 5:
            next_day += timedelta(days=1)
        day = next_day.strftime("%Y-%m-%d")
    valid_day = proposed["bar_date"] == expected_bar_date(now)
    plan = daily_plan(stock.code, day, proposed, holding) if valid_day else proposed
    import weekly_plans
    weekly = weekly_plans.get_plan(stock.code, signal, now, holding) if valid_day else None
    plan = dict(plan)
    plan['add'] = weekly['add'] if weekly and not weekly.get('unavailable') else 0
    if weekly:
        plan['add_basis'] = weekly.get('source','结构支撑')
        plan['add_anchor_date'] = weekly['asof']
    if weekly:
        plan['stop'] = max(plan['stop'], weekly.get('stop',0))
        result['weekly_plan'] = weekly
    result.update(levels=plan, trend=proposed["trend"], plan_day=day)
    active = now.weekday() < 5 and "09:25" <= now.strftime("%H:%M") <= "15:00"
    session = now.weekday() < 5 and ('09:30' <= now.strftime('%H:%M') < '11:30' or '13:00' <= now.strftime('%H:%M') < '15:00')
    price = stock.price if active else proposed["close"]
    closed = not active
    stale = proposed["bar_date"] != expected_bar_date(now) or (active and not quote_fresh(stock.updated_at, now))
    def finish(label, tier, tone, note, group):
        result.update(label=label, tier=tier, tone=tone, note=note, group=group,
                      price=price, quote_updated_at=stock.updated_at if active else proposed["bar_date"] + " 收盘")
        record(stock.code, "持仓" if holding else "自选", f"{label}·{tier}", result)
        return result
    if stale:
        return finish("数据待更新", "暂停升级", "watch", "报价或日线尚未对齐；保留原计划价位", 5)
    if price <= plan["stop"]:
        if weekly:
            result['weekly_plan']=weekly_plans.transition(stock.code,weekly['id'],'cancelled')
        return finish("止损" if holding else "回避", "收盘失效" if closed else "盘中破位", "sell",
                      f"{'已收盘价格' if closed else '实时价格'}跌破保存的失效位 {plan['stop']:.2f}", 0)
    ma20=float(signal.get('ma20') or (signal.get('strategy_features') or {}).get('ma20',0) or 0)
    ma60=float(signal.get('ma60') or (signal.get('strategy_features') or {}).get('ma60',0) or 0)
    below_ma20 = ma20 > 0 and price < ma20
    above_ma60 = ma60 > 0 and price >= ma60*.995
    bear=bool(signal.get('macd_bearish_divergence'))
    death=bool(signal.get('macd_death_cross'))
    if signal.get("signal") == "sell" or (bear and death):
        if weekly:
            result['weekly_plan']=weekly_plans.transition(stock.code,weekly['id'],'cancelled')
        return finish("减仓" if holding else "暂缓", "立即减" if below_ma20 else "反弹减", "sell", "日线波段转弱且失守20日线，先降低仓位" if below_ma20 else "日线波段转弱，反弹到压力附近评估减仓", 1)
    if bear or (death and below_ma20):
        return finish("减仓" if holding else "暂缓", "动能预警", "sell", "MACD顶背离，逢高评估减仓" if bear else "MACD死叉并失守20日线", 2)
    minute = (signal.get('minute_resonance') or {}).get('minute_resonance') or {}
    m15, m5 = minute.get('m15') or {}, minute.get('m5') or {}
    sell_intraday = (session and m15.get('available') and m5.get('available')
                     and m15.get('falling') and m15.get('bearish_divergence') and m5.get('death_cross')
                     and quote_fresh(m15.get('last_stamp'),now,1200)
                     and quote_fresh(m5.get('last_stamp'),now,600))
    if sell_intraday:
        return finish('减仓' if holding else '暂缓', '盘中卖出条件成立', 'sell',
                      '15分钟顶背离且动能向下，5分钟死叉确认；按可卖数量处理', 1)
    if plan["reduce"] > 0 and price >= plan["reduce"] and float(signal.get("volume_ratio", 0)) < 1.3:
        return finish("减仓" if holding else "不追高", "压力减仓", "sell" if holding else "watch", "到达保存的压力位且最近收盘量能不足，评估分批减仓" if holding else "到达压力位，暂不追高", 2)
    stable_day=signal.get('stabilize_day') or {}
    if signal.get('stabilize_confirmed') and 0 < float(stable_day.get('low',0) or 0) > price:
        return finish('观望','企稳破位','watch','现价跌破已确认企稳低点，暂停买入或加仓',3)
    if price > plan["entry_max"]:
        return finish("持有" if holding else "不追高", "远离买区", "watch", "价格已超过原计划突破买区", 3)
    f = signal.get("strategy_features", {})
    minute = (signal.get("minute_resonance") or {}).get("minute_resonance") or {}
    m15 = minute.get("m15") or {}
    breakout = price >= plan["breakout"]
    pullback = bool(weekly and not weekly.get('unavailable') and weekly['state']=='active'
                    and plan['add'] > plan['stop'] and plan["add"] <= price <= plan["add"]*1.02)
    from stabilization import passed
    stable = passed(signal.get('stabilize_score', 0), signal.get('stabilize_missing'))
    daily_buy = signal.get('signal')=='buy' or (signal.get('macd_bullish_divergence') and signal.get('macd_golden_cross'))
    eligible = above_ma60 and (daily_buy or pullback or (breakout and f.get('trend')=='上升' and f.get('rising')))
    if eligible and not stable:
        return finish('观望','等企稳','watch','价格或日线买入条件到位，等待止跌且缩量或承接至少一项通过',3)
    if eligible and stable:
        e = m15.get('entry_evidence') or {}
        from datetime import timedelta
        from trial_signals import SLOTS15
        completed_slots = [now.strftime('%Y%m%d')+slot for slot in SLOTS15
                           if datetime.strptime(now.strftime('%Y%m%d')+slot,'%Y%m%d%H%M')+timedelta(minutes=1)<=now]
        evidence_fresh = e.get('available') and bool(completed_slots) and e.get('stamp') == completed_slots[-1]
        shape = evidence_fresh and e.get('close',0) > e.get('open',0) and e.get('rising')
        minute_entry = bool(shape and e.get('volume_ratio',0) >= (1.2 if breakout else 1.0)
                            and e.get('close',0) <= plan['entry_max']
                            and e.get('day_low',0) > plan['stop']
                            and (e.get('close',0) >= plan['breakout'] if breakout else
                                 (not pullback or plan['add']*.99 <= e.get('day_low',0) <= plan['add']*1.01)
                                 and (not pullback or e.get('close',0) >= plan['add'])
                                 and e.get('close',0) > e.get('previous_close',0)))
        confirmed = session and minute_entry
        tier = '盘中买入条件成立' if confirmed else ('盘中条件触发' if session else '等待确认')
        label = ("加仓条件" if holding else "买入条件") if confirmed else "观望"
        if confirmed and pullback and not breakout and weekly and not weekly.get('notified'):
            result['weekly_plan']=weekly_plans.transition(stock.code,weekly['id'],'notified')
        note = ("突破" if breakout else "支撑回踩" if pullback else "日线波段买点") + ("条件成立；已完成15分钟转强及同时间段量能确认" if confirmed else "到位；等待已完成15分钟转强及同时间段量能确认")
        if holding:
            note += "；账户总资产与可用资金未配置，未给加仓数量"
        return finish(label, tier, "buy" if confirmed else "watch", note, 2)
    if weekly and (weekly['state']!='active' or weekly.get('unavailable')):
        return finish('持有' if holding else '观望','回踩计划暂停','watch','本次回踩计划已取消或结构支撑待确认；继续分析，下一有效计划自动提醒',4)
    if plan['add'] > 0 and price < plan['add']:
        return finish('持有' if holding else '观望', '支撑下方', 'watch', '现价低于保存的结构支撑，暂停本次回踩加仓；日内买卖点独立判断', 4)
    if plan['add'] > 0 and plan['add'] <= plan['stop']:
        return finish('持有' if holding else '观望', '回踩不可用', 'watch', '回踩支撑不高于当前失效位，暂停该回踩方案', 4)
    return finish("持有" if holding else "观望", "等待", "hold" if holding else "watch", "未满足计划触发条件", 4)


def action(stock, signal, now=None):
    """Two independent outputs: trend holding status and today's intraday T points."""
    now = now or datetime.now()
    holding = stock.holding
    proposed = structural_levels(signal)
    result = {"label":"数据不足", "tier":"", "tone":"watch", "group":5,
              "tier_rank":2, "note":"日线或周线数据待更新", "levels":{}, "reasons":[], "loss_pct":None}
    if not proposed:
        return result
    active = now.weekday() < 5 and "09:25" <= now.strftime("%H:%M") <= "15:00"
    price = float(stock.price or 0) if active else float(proposed.get('close',0) or 0)
    valid = proposed.get('bar_date') == expected_bar_date(now)
    plan = dict(proposed)
    import weekly_plans
    weekly = weekly_plans.get_plan(stock.code, signal, now, holding) if valid else None
    if weekly:
        result['weekly_plan']=weekly
        if not weekly.get('unavailable'):
            plan['add']=weekly.get('add',0)
            plan['add_basis']=weekly.get('source','结构支撑')
            plan['add_anchor_date']=weekly.get('asof','')
            plan['stop']=max(plan.get('stop',0),weekly.get('stop',0))
    result['levels']=plan; result['trend']=proposed.get('trend','待确认'); result['plan_day']=now.strftime('%Y-%m-%d')
    stale=not valid or (active and not quote_fresh(stock.updated_at,now))
    if stale:
        result.update(label='数据待更新',tier='趋势待确认',tone='watch',group=6,price=price,
                      note='行情或日线尚未对齐，暂不判断趋势和日内买卖点')
        result['intraday']={'status':'数据待更新','side':'','triggered':False,'note':'行情或日线过期，暂停日内触发','stamp':'','history':[],'stabilization':'等待确认'}
        return result
    stop=float(plan.get('stop',0) or 0)
    if price>0 and stop>0 and price<=stop:
        if weekly and weekly.get('state')=='active':
            result['weekly_plan']=weekly_plans.transition(stock.code,weekly['id'],'cancelled')
        result.update(label='退出风险',tier='跌破失效位',tone='sell',group=0,price=price,
                      note=f'现价跌破保存的失效位 {stop:.2f}')
        from intraday_trading import remember
        t=dict(status='风险优先',side='risk',triggered=False,note='失效位已破，停止日内低吸',stamp='',history=[],stabilization='企稳失败')
        t['history']=remember(stock.code,t,price,stop,now); result['intraday']=t
        record(stock.code,'持仓' if holding else '自选','趋势·退出风险',result)
        return result
    from position_trend import current
    position=current(signal,now)
    result['position_trend']=position
    trend_ok=position.get('state')=='holding'
    if position.get('state')=='weak':
        result.update(label='趋势转弱',tier='底仓转弱',tone='sell',group=1,price=price,
                      note='连续3天及以上收盘在20日线下方，且20日线下降；底仓转弱预警')
    elif position.get('state') in ('holding','pullback'):
        result.update(label='持有',tier='底仓'+position['label'],tone='hold',group=4,price=price,
                      note='底仓按20日线方向与收盘位置判断；'+position['label'])
    else:
        result.update(label='观望',tier='底仓'+position['label'],tone='watch',group=4,price=price,
                      note='20日线底仓'+position['label']+'；正式入场等待底仓转强，日内观察独立判断')
    from intraday_trading import evaluate, remember
    intraday_base={'label':'暂缓' if position.get('state')=='weak' else '持有','levels':plan}
    t=evaluate(stock,signal,intraday_base,now)
    t['history']=remember(stock.code,t,price,stop,now)
    result['intraday']=t
    # Independent observation candidate; never changes the confirmed-entry result.
    result['intraday_observation']=evaluate(stock,signal,{'label':'持有','levels':plan},now)
    record(stock.code,'持仓' if holding else '自选','趋势·'+result['label'],result)
    return result


def portfolio_risk(stocks, actions):
    held = [s for s in stocks if s.holding]
    prices = {s.code: actions.get(s.code,{}).get("price",s.price) for s in held}
    total = sum(prices[s.code]*s.holding_qty for s in held)
    exposure = sum(max(0, prices[s.code]-actions.get(s.code, {}).get("levels", {}).get("stop", prices[s.code]))*s.holding_qty for s in held)
    groups = {}
    for s in held:
        industry = s.industry if s.industry and s.industry != "其他" else "行业未填写"
        groups[industry] = groups.get(industry, 0) + prices[s.code]*s.holding_qty
    return {"market_value": round(total, 2), "to_stop_loss": round(exposure, 2),
            "weights": {s.code: round(prices[s.code]*s.holding_qty/total*100, 1) for s in held} if total else {},
            "industries": {k: round(v/total*100, 1) for k,v in groups.items()} if total else {},
            "missing": "未含现金、其他账户、滑点和跳空；占比为已录入持仓市值占比"}
