"""Early-session T bias, independent of entry permission and never an order."""
import json
from datetime import datetime
from entry_methods import number
from intraday_trading import latest_slot
from trial_signals import SLOTS5, SLOTS15
from strategy_engine import VERSION, expected_bar_date, quote_fresh

LABELS={'positive':'正T优先','reverse':'反T优先','strong':'强势持有','wait':'方向不明'}

def transition(old,candidate,stamp):
    old=dict(old or {})
    if stamp<old.get('stamp',''):return old,'wait','旧数据，等待更新'
    accepted=old.get('accepted','wait')
    if candidate=='wait':
        old.update(stamp=stamp,pending='',count=0)
        return old,'wait','暂停原倾向' if accepted!='wait' else '继续等待'
    if accepted in ('wait',candidate):
        old.update(stamp=stamp,accepted=candidate,pending='',count=0)
        return old,candidate,'早盘初判' if accepted=='wait' else '方向延续'
    if stamp==old.get('stamp'):return old,'wait','方向变化待确认'
    prior=old.get('stamp','')
    adjacent=(prior[:8]==stamp[:8] and prior[8:] in SLOTS5 and stamp[8:] in SLOTS5 and SLOTS5.index(stamp[8:])-SLOTS5.index(prior[8:])==1)
    count=old.get('count',0)+1 if adjacent and old.get('pending')==candidate else 1
    old.update(stamp=stamp,pending=candidate,count=count)
    if count>=2:
        old.update(accepted=candidate,pending='',count=0)
        return old,candidate,'新方向确认'
    return old,'wait','方向变化待确认'

def waiting_reasons(price,c,m5,m15,volume):
    """Describe failed evidence only; does not alter the decision thresholds."""
    reasons=[]
    up=m5.get('rising');down=m5.get('falling')
    if (up and m15.get('falling')) or (down and m15.get('rising')):
        reasons.append('5分钟与15分钟方向相反，等待同步')
    if volume<.8:reasons.append('5分钟同时间量比不足0.8，等待量能')
    vwap=c['vwap'];previous=c['previous_vwap']
    if vwap==previous:reasons.append('当日均价线走平，等待方向')
    elif price>=vwap and vwap<previous:
        reasons.append('现价已收回均价线，但均价线仍向下')
    elif price<vwap and vwap>previous:
        reasons.append('现价在均价线下方，均价线仍向上')
    elif price>=vwap and vwap>previous:
        if m15.get('falling'):reasons.append('15分钟仍偏弱，等待止跌')
        if not up:reasons.append('5分钟动能尚未转强，等待确认')
        if c['low']<c['previous_low']:reasons.append('5分钟低点仍在降低，等待承接')
        if c['close']<=c['open']:reasons.append('最新5分钟未收阳，等待回踩修复')
    elif price<vwap and vwap<previous:
        if not m15.get('falling'):reasons.append('15分钟尚未转弱，反T方向待确认')
        if not down:reasons.append('5分钟动能尚未转弱，等待确认')
        if c['high']>c['previous_high']:reasons.append('5分钟反弹高点抬高，反T证据不足')
        if c['close']>=c['open']:reasons.append('最新5分钟未收阴，等待遇阻证据')
    return reasons or ['尚未形成明确T方向，等待下一根完整5分钟线']

def evaluate(stock,signal,action,now=None):
    now=now or datetime.now()
    if not stock.holding or now.weekday()>=5 or not '09:30'<=now.strftime('%H:%M')<'11:30':return {}
    def output(key,phase,reason,stamp=''):
        return dict(label=LABELS[key],direction=key,tone='up' if key in ('positive','strong') else 'down' if key=='reverse' else 'neutral',phase=phase,reason=reason,stamp=stamp,
                    note='早盘T倾向，不等于买卖触发；仅在有可卖隔夜底仓时适用，可卖数量需自行核对；'+reason)
    if now.strftime('%H:%M')<'09:46':return output('wait','等待首轮数据','等待9:45完整15分钟线，最早9:46分析')
    frames=(signal.get('minute_resonance') or {}).get('minute_resonance') or {}
    m5=frames.get('m5') or {};m15=frames.get('m15') or {};c=m5.get('trade_context') or {};e=m5.get('entry_evidence') or {};f=signal.get('strategy_features') or {}
    stamp=c.get('stamp',''); price=number(stock.price)
    fresh=(f.get('version')==VERSION and f.get('bar_date')==expected_bar_date(now) and quote_fresh(stock.updated_at,now)
           and m5.get('available') and m15.get('available') and stamp==latest_slot(now,SLOTS5)
           and m15.get('last_stamp')==latest_slot(now,SLOTS15) and e.get('available') and e.get('stamp')==stamp)
    if not fresh:return output('wait','数据待更新','等待最新完整5分钟、15分钟及同时间量能')
    fields=['open','close','high','low','previous_low','previous_high','vwap','previous_vwap','opening_high','opening_low']
    if min(number(c.get(k)) for k in fields)<=0:return output('wait','依据不足','等待开盘区间与均价线依据',stamp)
    vwap=c['vwap'];previous=c['previous_vwap'];close=c['close'];volume=number(e.get('volume_ratio'))
    reasons=waiting_reasons(price,c,m5,m15,volume)
    key='wait';reason=reasons[0]
    context=action.get('operation_context') or {};label=context.get('label','')
    stop=number((action.get('levels') or {}).get('stop'))
    hard=(action.get('label') in ('退出风险','止损','回避') or 0<price<=stop or label in ('风险观察','支撑破位观察','突破失败，暂停买入','日内减仓信号') or action.get('breakout_warning'))
    if hard:reason='已有风险、减仓或回落提醒，暂停T方向判断'
    elif price>c['opening_high'] and close>=c['opening_high'] and m5.get('rising') and m15.get('rising') and volume>=1.2 and price>=vwap:
        key='strong';reason='放量站上开盘高点，5分钟与15分钟偏强，暂不预设卖出'
    elif price>=vwap and vwap>previous and c['low']>=c['previous_low'] and close>c['open'] and m5.get('rising') and not m15.get('falling') and volume>=.8:
        key='positive';reason='均价线上行、5分钟低点抬高，回踩后走强'
    elif price<vwap and vwap<previous and c['high']<=c['previous_high'] and close<c['open'] and m5.get('falling') and m15.get('falling') and volume>=.8:
        key='reverse';reason='均价线下行、反弹高点降低，5分钟与15分钟偏弱'
    levels=action.get('levels') or {}
    # Conservative gross-space floor, not a claim about actual account fees.
    target=min([x for x in (number(levels.get('reduce')),c['opening_high']) if x>price],default=0)
    support=max([x for x in (number(levels.get('add')),c['opening_low']) if 0<x<price],default=0)
    if key=='positive' and (not target or (target-price)/price<.01):key='wait';reason='上方参考空间不足1%或目标未形成，暂不做T'
    if key=='reverse' and (not support or (price-support)/price<.01):key='wait';reason='下方参考空间不足1%或承接未形成，暂不做T'
    from strategy_store import connect
    with connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS early_t_bias(code TEXT,day TEXT,payload TEXT,PRIMARY KEY(code,day))')
        db.execute('BEGIN IMMEDIATE')
        day=now.strftime('%Y-%m-%d');row=db.execute('SELECT payload FROM early_t_bias WHERE code=? AND day=?',(stock.code,day)).fetchone()
        state,direction,phase=transition(json.loads(row[0]) if row else {},key,stamp)
        db.execute('INSERT OR REPLACE INTO early_t_bias VALUES(?,?,?)',(stock.code,day,json.dumps(state,ensure_ascii=False)))
    if direction=='wait' and key!='wait':reason='新方向需连续两根完整5分钟线支持，暂不切换'
    result=output(direction,phase,reason,stamp)
    if reason==reasons[0]:
        result['waiting_reasons']=reasons
        result['note']+='；'+'；'.join(reasons[1:]) if len(reasons)>1 else ''
    result['hint']={'positive':'等待回踩，不追入','reverse':'等待反弹，不追卖','strong':'暂不做T，关注突破保持','wait':reason}[direction]
    return result
