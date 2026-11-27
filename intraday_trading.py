from fast_dates import minute_date
"""Completed-bar intraday observations, triggers and durable same-day history."""
from datetime import datetime, timedelta
import json
from strategy_engine import quote_fresh
from trial_signals import trading, SLOTS5, SLOTS15
from signal_rules import meaningful, noise


def context_from_bars(bars, now):
    cutoff=(now-timedelta(minutes=1)).strftime('%Y%m%d%H%M')
    rows=[b for b in bars if len(b)>=6 and b[0][:12]<=cutoff]
    today=[b for b in rows if b[0][:8]==now.strftime('%Y%m%d') and b[0][8:12] in SLOTS5]
    if len(today)<3 or len(rows)<5:
        return {}
    last=today[-1]
    prior=today[:-1]
    volume=sum(b[5] for b in today)
    if volume<=0:
        return {}
    vwap=sum(b[2]*b[5] for b in today)/volume
    previous_volume=sum(b[5] for b in prior)
    previous_vwap=sum(b[2]*b[5] for b in prior)/previous_volume if previous_volume>0 else 0
    opening=[b for b in today if b[0][8:12]<='0945']
    # Two candles to the right are required to confirm a local pivot.
    lows=[today[i][4] for i in range(2,len(today)-2)
          if today[i][4]<=min(b[4] for b in today[i-2:i]) and today[i][4]<=min(b[4] for b in today[i+1:i+3])]
    highs=[today[i][3] for i in range(2,len(today)-2)
           if today[i][3]>=max(b[3] for b in today[i-2:i]) and today[i][3]>=max(b[3] for b in today[i+1:i+3])]
    return dict(recent_bars=today[-8:],stamp=last[0][:12],open=last[1],close=last[2],high=last[3],low=last[4],
                previous_close=prior[-1][2],previous_low=prior[-1][4],previous_open=prior[-1][1],
                previous_high=prior[-1][3],previous_previous_close=prior[-2][2],
                minute_atr=sum(max(rows[i][3]-rows[i][4],abs(rows[i][3]-rows[i-1][2]),abs(rows[i][4]-rows[i-1][2])) for i in range(max(1,len(rows)-14),len(rows)))/min(14,len(rows)-1),
                previous_vwap=previous_vwap,opening_high=max((b[3] for b in opening),default=0),opening_low=min((b[4] for b in opening),default=0),
                ma5=sum(b[2] for b in rows[-5:])/5,ma20=sum(b[2] for b in rows[-20:])/min(20,len(rows)),vwap=vwap,
                support=lows[-1] if lows else 0,pressure=highs[-1] if highs else max(b[3] for b in prior),
                day_low=min(b[4] for b in today))


def latest_slot(now, slots):
    stamps=[now.strftime('%Y%m%d')+s for s in slots
            if minute_date(now.strftime('%Y%m%d')+s)+timedelta(minutes=1)<=now]
    return stamps[-1] if stamps else ''


def evaluate(stock, signal, base, now):
    result=dict(status='等待',side='',triggered=False,note='尚未到日内买卖观察位置',stamp='',stabilization='等待止跌',bar_interval='5分钟已完成K线')
    def out(status,note,side='',triggered=False,**kw):
        item=dict(result,status=status,note=note,side=side,triggered=triggered,**kw)
        item['reference_locked']=bool(triggered and item.get('lower') and item.get('upper'))
        if side=='risk' or status=='风险优先': item['stabilization']='企稳失败'
        elif status=='买点触发': item['stabilization']='企稳转强'
        elif status=='买点观察': item['stabilization']='企稳观察'
        elif status in ('数据待更新','非交易时段'): item['stabilization']='等待确认'
        return item
    if base.get('label') in ('止损','回避'):
        return out('风险优先','失效位已破，停止低吸观察','risk')
    if base.get('label') in ('数据不足','数据待更新') or not quote_fresh(stock.updated_at,now):
        return out('数据待更新','行情或日线过期，暂停日内触发')
    if not trading(now):
        return out('非交易时段','保留当日记录，开市后重新判断')
    minute=(signal.get('minute_resonance') or {}).get('minute_resonance') or {}
    m5,m15=minute.get('m5') or {},minute.get('m15') or {}
    c=m5.get('trade_context') or {}
    if not c or c.get('stamp')!=latest_slot(now,SLOTS5):
        return out('数据待更新','等待最新已完成5分钟K线')
    result['stamp']=c['stamp']
    price=float(stock.price or 0)
    stop=float((base.get('levels') or {}).get('stop',0))
    if c['day_low']<=stop:
        return out('风险优先','今日分钟线曾跌破失效位，暂停低吸','risk')
    anchors=[x for x in (c['vwap'],c.get('ma20',0),c['support']) if x>stop and abs(price/x-1)<=.008]
    support=min(anchors,key=lambda x:abs(price/x-1)) if anchors else 0
    pressure=c['pressure']
    ma20=float(c.get('ma20',0) or 0)
    margin=noise(c['close'],c.get('minute_atr',0))
    e=m5.get('entry_evidence') or {}
    volume=e.get('available') and e.get('stamp')==c['stamp'] and e.get('volume_ratio',0)>=1.0
    pressure_test=pressure>0 and c['high']>=pressure-margin and pressure-2*margin<=price<=pressure+margin
    ma_rejection=ma20>0 and c['high']>=ma20 and c['close']<ma20-margin
    near_sell=pressure_test or ma_rejection
    fresh15=m15.get('available') and m15.get('last_stamp')==latest_slot(now,SLOTS15)
    bearish=c['close']<c['open'] and meaningful(c['open'],c['close'],c.get('minute_atr',0))
    consecutive=(c.get('previous_open',0)>c['previous_close'] and meaningful(c.get('previous_open',0),c['previous_close'],c.get('minute_atr',0)) and c['close']<c['previous_close']-margin)
    support_broken=c.get('support',0)>0 and c['close']<c['support']-margin
    stronger=(e.get('available') and e.get('stamp')==c['stamp'] and e.get('volume_ratio',0)>=1.2) or consecutive
    sell=bool(near_sell and fresh15 and m5.get('falling') and bearish
              and c['close']<c['ma5']-margin and (ma20<=0 or c['close']<ma20-margin)
              and (m15.get('falling') or m15.get('bearish_divergence')) and stronger
              and (support_broken or consecutive) and c['close']-margin<=price<=c['close']+margin)
    if sell:
        return out('卖点触发','有效阴线跌破短线均线，15分钟转弱；局部支撑破位或连续两根走弱，并有量能/延续证据','sell',True,
                   lower=round(c['close']-margin,2),upper=round(c['close']+margin,2),reference=round(pressure,2))
    if base.get('label') in ('减仓','暂缓'):
        return out('风险优先','日线减仓风险优先，暂停日内买点','risk')
    e=m5.get('entry_evidence') or {}
    volume=e.get('available') and e.get('stamp')==c['stamp'] and e.get('volume_ratio',0)>=1.0
    absorption=c['high']>c['low'] and (c['close']-c['low'])/(c['high']-c['low'])>=.7 and c['low']>=c['previous_low']
    buy=bool(support and fresh15 and m15.get('rising') and m5.get('rising')
             and c['close']>c['open'] and c['close']>c['previous_close'] and c['close']>=c['ma5']
             and c['low']>=c['previous_low'] and support<=c['close']<=support*1.012 and volume and absorption and meaningful(c['open'],c['close'],c.get('minute_atr',0)))
    if buy:
        return out('买点触发','回踩近似均价/MA20后有效阳线收回，5分钟站回MA5；量能与承接同时满足','buy',True,
                   lower=round(max(stop,support*.992),2),upper=round(support*1.012,2),reference=round(support,2))
    if support:
        return out('买点观察','回踩当日均价线或5分钟MA20附近，等待5分钟止跌确认','buy',
                   lower=round(max(stop,support*.992),2),upper=round(support*1.012,2),reference=round(support,2))
    if pressure_test and round(max(stop,pressure-margin),2)<=price<=round(pressure+margin,2):
        return out('卖点观察','接近日内压力，等待5分钟冲高遇阻确认','sell',
                   lower=round(max(stop,pressure-margin),2),upper=round(pressure+margin,2),reference=round(pressure,2))
    if ma_rejection and round(c['close']-margin,2)<=price<=round(c['close']+margin,2):
        return out('卖点观察','5分钟均线反抽回落，等待进一步走弱确认','sell',
                   lower=round(c['close']-margin,2),upper=round(c['close']+margin,2),reference=round(ma20,2))
    return result


def remember(code, current, price, stop, now):
    from strategy_store import connect
    day=now.strftime('%Y-%m-%d')
    with connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS intraday_triggers(code TEXT, day TEXT, payload TEXT, PRIMARY KEY(code,day))')
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT payload FROM intraday_triggers WHERE code=? AND day=?',(code,day)).fetchone()
        events=json.loads(row[0]) if row else []
        if current['triggered']:
            key=(current['side'],current['stamp'])
            if not any((e['side'],e['stamp'])==key for e in events):
                events.append(dict(current,trigger_price=price,observed_at=now.strftime('%H:%M:%S')))
                events=events[-30:]
        for e in events:
            if e.get('invalidated') or price<=stop or current['side']=='risk':
                e['invalidated']=True
                e['validity']='已失效'
            elif current['status'] in ('数据待更新','非交易时段'):
                e['validity']='待重新确认' if current['status']=='数据待更新' else '交易时段已结束/暂停'
            elif current['triggered'] and current['side']==e['side'] and current['stamp']==e['stamp']:
                e['validity']='仍有效'
            elif not e.get('lower',0)<=price<=e.get('upper',0):
                e['validity']='已离开买区' if e['side']=='buy' else '已离开卖区'
            else:
                e['validity']='条件已变化'
        if events:
            db.execute('INSERT OR REPLACE INTO intraday_triggers VALUES (?,?,?)',(code,day,json.dumps(events,ensure_ascii=False)))
    return events


def attention_priority(action):
    t=action.get('intraday') or {}
    if action.get('label') in ('止损','回避') or t.get('side')=='risk': return 0
    if action.get('label') in ('减仓','暂缓') or t.get('triggered') and t.get('side')=='sell': return 1
    if t.get('triggered') or action.get('label') in ('买入条件','加仓条件'): return 2
    if t.get('status') in ('买点观察','卖点观察') or action.get('tier') in ('盘中条件触发','等待确认'): return 3
    if t.get('history'): return 4
    if action.get('label') in ('数据不足','数据待更新'): return 7
    return 5


def display_priority(action):
    """Visible operation/reference colors only; red wins ties with green."""
    from entry_methods import number
    from rebound_state import evaluate as rebound_status
    rebound = rebound_status(action)
    if rebound.get('version') == 2 and rebound.get('exit_level',0)>0:
        return (1,0) if rebound['exit_level']>=2 else (2,0)
    alert=action.get("divergence_alert") or {}
    # Confirmed daily divergence plus its subsequent golden cross is the user's
    # highest-priority setup, even when no intraday execution signal exists yet.
    if alert.get('side') == 'buy' and alert.get('strengthened'):
        from swing_watch_view import buy_watch_reference
        reference = buy_watch_reference(action)
        if reference and reference[1] == 'up':
            return (-2, 0)
    stages = rebound
    if stages.get('available') and stages.get('tone') == 'up':
        from swing_watch_view import daily_basis_note
        risk = action.get('label') in ('退出风险', '止损', '回避')
        broken = any('有效跌破' in str(((action.get('price_states') or {}).get(k) or {}).get('status', ''))
                     for k in ('add', 'structural', 'stop'))
        fresh = not any(x in daily_basis_note(stages.get('asof')) for x in ('待补齐', '待核验', '缺失'))
        if fresh and not risk and not broken:
            return (-1, 0)
    if action.get('volume_action'):
        v=action['volume_action']
        label=v.get('label','')
        # Other rows retain their intraday color and confirmation ordering.
        if label.startswith('暂无日内买卖信号'):
            return (4,0)
        if any(label.startswith(x) for x in ('报价延迟','分钟线待更新','分钟线不连续','量价数据待补齐','量能待确认','休市参考','现价已离开信号区间')):
            return (3,0)
        return ({'up':0,'down':1}.get(v.get('tone'),2),0 if v.get('confirmed') else 1)
    if alert.get("side") in ("buy","sell"):return (-1,0 if alert["side"]=="buy" else 1,0 if alert.get("strengthened") else 1)
    candidates=[]
    context=action.get('operation_context') or {}
    t=action.get('intraday') or {};p=(action.get('entry') or {}).get('primary') or {}
    w=action.get('early_warning') or {}
    if context:
        label=context.get('label','')
        priced=number(context.get('lower'))>0 and number(context.get('upper'))>=number(context.get('lower'))
        if label in ('买入','左侧试仓','上升结构内试仓','波段试仓｜回踩承接'):candidates.append((0,0))
        elif label in ('卖出','日内减仓信号','退出风险','停止入场'):candidates.append((1,0))
        elif priced and label in ('买入观察','买入预警'):candidates.append((0,1))
        elif priced and label in ('减仓观察','减仓预警','卖出观察','卖出预警'):candidates.append((1,1))
    else:
        # Match entry_explanation: a sell candidate takes precedence over entries.
        if t.get('side')=='sell':
            if t.get('triggered'):candidates.append((1,0))
            elif number(t.get('lower'))>0 and number(t.get('upper'))>=number(t.get('lower')):candidates.append((1,1))
        elif p.get('actionable'):candidates.append((0,0))
        elif action.get('label') in ('退出风险','止损'):candidates.append((1,0))
        elif w.get('active') and number(w.get('lower'))>0:
            if w.get('side') in ('buy','sell'):candidates.append((0 if w['side']=='buy' else 1,1))
        elif number(p.get('lower'))>0 and number(p.get('upper'))>=number(p.get('lower')):candidates.append((0,1))
    current=number(action.get('reference_current_price',action.get('price')))
    states=action.get('price_states') or {};levels=action.get('levels') or {}
    for key in ('add','structural','reduce','breakout','stop'):
        state=states.get(key) or {}
        value=number(state.get('price',levels.get('add' if key=='structural' else key)))
        up=key in ('reduce','breakout')
        if current>0 and value>0 and (current>=value if up else current<=value):candidates.append((0 if up else 1,2))
        if state.get('status') and state.get('tone') in ('up','down'):candidates.append((0 if state['tone']=='up' else 1,2))
    return min(candidates,default=(2,0))
