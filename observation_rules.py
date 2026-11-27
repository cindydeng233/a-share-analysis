"""Evidence-based observation display and persistent per-session direction guard."""
from datetime import datetime
import json
from entry_methods import number
from intraday_trading import latest_slot
from trial_signals import SLOTS5,SLOTS15,trading
from strategy_engine import quote_fresh,expected_bar_date,VERSION
from signal_rules import noise, buffer


def rejection(o,c,h,l,previous,margin):
    if min(o,c,h,l,previous)<=0 or h<=l:return False
    return ((c<o and c<previous and o-c>=margin) or
            (h-max(o,c)>=max(abs(c-o),margin) and (c-l)/(h-l)<=.5))


def transition(old,side,stamp,confirmed=False):
    old=dict(old or {})
    if stamp<old.get('stamp',''):return old,False
    if stamp==old.get('stamp'):
        if confirmed and side:old.update(accepted=side,pending='',count=0)
        elif not side:old.update(pending='',count=0)
        return old,bool(side and side==old.get('accepted') and not old.get('pending'))
    previous=old.get('stamp','')
    adjacent=(previous[:8]==stamp[:8] and previous[8:] in SLOTS5 and stamp[8:] in SLOTS5
              and SLOTS5.index(stamp[8:])-SLOTS5.index(previous[8:])==1)
    old['stamp']=stamp
    if not side:
        old.update(pending='',count=0)
        return old,False
    if confirmed or not old.get('accepted') or side==old.get('accepted'):
        old.update(accepted=side,pending='',count=0)
        return old,True
    count=old.get('count',0)+1 if adjacent and old.get('pending')==side else 1
    old.update(pending=side,count=count)
    if count>=2:
        old.update(accepted=side,pending='',count=0)
        return old,True
    return old,False


def remember(code,day,side,stamp,confirmed=False):
    from strategy_store import connect
    with connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS observation_directions(code TEXT, day TEXT, payload TEXT, PRIMARY KEY(code,day))')
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT payload FROM observation_directions WHERE code=? AND day=?',(code,day)).fetchone()
        state,allowed=transition(json.loads(row[0]) if row else {},side,stamp,confirmed)
        db.execute('INSERT OR REPLACE INTO observation_directions VALUES(?,?,?)',(code,day,json.dumps(state,ensure_ascii=False)))
    return allowed


def apply(stock,signal,action,now=None):
    now=now or datetime.now()
    t=action.get('intraday') or {};p=(action.get('entry') or {}).get('primary') or {}
    context=action.get('operation_context') or {};label=context.get('label','')
    frames=(signal.get('minute_resonance') or {}).get('minute_resonance') or {}
    m5=frames.get('m5') or {};m15=frames.get('m15') or {};c=m5.get('trade_context') or {};e=m5.get('entry_evidence') or {}
    f=signal.get('strategy_features') or {};stamp=c.get('stamp','')
    fresh=(trading(now) and quote_fresh(stock.updated_at,now) and f.get('version')==VERSION
           and f.get('bar_date')==expected_bar_date(now) and m5.get('available') and stamp==latest_slot(now,SLOTS5)
           and m15.get('available') and m15.get('last_stamp')==latest_slot(now,SLOTS15))
    def display(title,reason):
        action['operation_context']=dict(label=title,tone='neutral',note=reason,summary=reason)
    soft_trend_risk=t.get('side')=='risk' and t.get('note')=='日线减仓风险优先，暂停日内买点'
    risk=label in ('退出风险','停止入场','风险观察','支撑破位观察') or (t.get('side')=='risk' and not soft_trend_risk) or action.get('label') in ('退出风险','止损','回避')
    breakout_context=label in ('突破后观察','突破后持有观察','突破回踩观察')
    if risk or (context and not breakout_context and label not in ('减仓观察','减仓预警','暂缓买入','左侧试仓','日内减仓信号')):
        if fresh:remember(stock.code,now.strftime('%Y-%m-%d'),'',stamp)
        return
    confirmed_sell=t.get('side')=='sell' and t.get('triggered')
    confirmed_buy=(p.get('actionable') or (t.get('triggered') and t.get('side')=='buy')) and label not in ('暂缓买入','减仓观察','减仓预警')
    if confirmed_sell or confirmed_buy:
        if fresh:remember(stock.code,now.strftime('%Y-%m-%d'),'sell' if confirmed_sell else 'buy',stamp,True)
        return
    if breakout_context:
        def wait_breakout(reason):
            display('突破保持',reason)
            action['operation_context']['note']=context.get('note','')+'；'+reason
            if fresh:remember(stock.code,now.strftime('%Y-%m-%d'),'',stamp)
        if not fresh:
            wait_breakout('行情或分钟数据待更新，等待量价确认');return
        levels=action.get('levels') or {}
        state=(action.get('price_states') or {}).get('breakout') or {}
        trigger=number(state.get('price') or levels.get('breakout'))
        cap=number(levels.get('entry_max'));stop=number(levels.get('stop'));price=number(stock.price)
        margin=buffer(trigger,number(f.get('atr')))
        # Reuse the planned cap: never invent a higher chase limit or an upside target.
        if not (trigger>stop>0 and cap>=trigger):
            wait_breakout('突破入场区间待形成');return
        if price>cap:
            wait_breakout('偏离较大，等待整理');return
        if price<trigger or number(c.get('close'))<trigger:
            wait_breakout('等待收回突破价并站稳');return
        if number(c.get('day_low'))<=stop:
            wait_breakout('盘中触及失效价，等待修复');return
        if m15.get('falling'):
            wait_breakout('15分钟动能回落，等待企稳');return
        if not (number(c.get('high'))>number(c.get('low'))>0 and c['close']>c['open'] and c['close']>=number(c.get('previous_close')) and (c['close']-c['low'])/(c['high']-c['low'])>=.5):
            wait_breakout('5分钟承接不足，等待收线确认');return
        if not (e.get('available') and e.get('stamp')==stamp and number(e.get('volume_ratio'))>=.8):
            wait_breakout('5分钟量能不足或待更新');return
        retest=trigger-margin<=number(c.get('low'))<=trigger+margin
        if not retest and not m15.get('rising'):
            wait_breakout('突破仍保持，等待15分钟动能转强');return
        if not remember(stock.code,now.strftime('%Y-%m-%d'),'buy',stamp):
            display('方向待确认','原观察方向变化，等待两根新5分钟线确认');return
        mode='回踩承接' if retest else '突破跟随'
        pressure=number(levels.get('reduce'))
        space='上方空间待评估' if pressure<=cap else '空间偏小，谨慎观察' if (pressure-cap)/(cap-stop)<1.5 else '上方仍有参考压力'
        action['operation_context']=dict(label='买入观察',tone='neutral',lower=round(trigger,2),upper=round(cap,2),space_hint=mode+'｜'+space,note=context.get('note','')+'；'+mode+'：有效突破仍保持，5分钟阳线承接、量比≥0.8，15分钟未转弱；原压力已突破，不再作为上方目标；仅观察，不升级正式买入')
        return
    # Structural failure contexts must not be replaced by ordinary observations.
    if context and context.get('summary') and label in ('暂缓买入','减仓观察'):return
    t=action.get('intraday_observation') or t
    w=action.get('early_warning') or {}
    side='sell' if t.get('side')=='sell' or (w.get('active') and w.get('side')=='sell') else 'buy' if t.get('side')=='buy' or p.get('lower') and p.get('upper') or (w.get('active') and w.get('side')=='buy') else ''
    if not side:
        if fresh:remember(stock.code,now.strftime('%Y-%m-%d'),'',stamp)
        return
    if not fresh:
        display('等待确认','行情或分钟数据待更新，暂停方向观察')
        return
    price=number(stock.price);margin=noise(c.get('close'),c.get('minute_atr'))
    if side=='buy':
        source=t if t.get('side')=='buy' and t.get('lower') and t.get('upper') else p if p.get('lower') and p.get('upper') else w
        lower=number(source.get('lower'));upper=number(source.get('upper'));stop=number((action.get('levels') or {}).get('stop'));pressure=number((action.get('levels') or {}).get('reduce'))
        valid_zone=lower>stop>0 and lower<=price<=upper
        ratio=(pressure-upper)/(upper-stop) if upper>stop else 0
        reason=''
        if not valid_zone:reason='有效入场区间未形成或现价已离开'
        elif m15.get('falling'):reason='15分钟动能仍下降，等待止跌'
        elif not (number(c.get('high'))>number(c.get('low')) and c['close']>c['open'] and c['close']>=c['previous_close'] and (c['close']-c['low'])/(c['high']-c['low'])>=.5):reason='5分钟止跌证据不足，等待收线确认'
        elif not (e.get('available') and e.get('stamp')==stamp and number(e.get('volume_ratio'))>=.8):reason='同时间量能不足或待更新'
        if not reason and pressure<=upper:reason='上方目标待评估，暂不提供买入参考'
        if reason:
            remember(stock.code,now.strftime('%Y-%m-%d'),'',stamp)
            display('买点待确认' if '目标' in reason else '等待止跌',reason)
            return
    else:
        source=w if w.get('active') and w.get('side')=='sell' else t
        lower=number(source.get('lower'));upper=number(source.get('upper'))
        current=rejection(number(c.get('open')),number(c.get('close')),number(c.get('high')),number(c.get('low')),number(c.get('previous_close')),margin)
        previous=rejection(number(c.get('previous_open')),number(c.get('previous_close')),number(c.get('previous_high')),number(c.get('previous_low')),number(c.get('previous_previous_close')),margin)
        if not (lower>0 and lower<=price<=upper and current and (not m15.get('rising') or previous)):
            remember(stock.code,now.strftime('%Y-%m-%d'),'',stamp)
            display('压力附近观察','遇阻证据不足，暂不提供减仓参考')
            return
    if not remember(stock.code,now.strftime('%Y-%m-%d'),side,stamp):
        display('方向待确认','原观察条件已变化，等待两根新5分钟线确认')
        return
    if side=='buy':
        action['operation_context']=dict(label='买入观察',tone='neutral',lower=lower,upper=upper,space_hint='空间偏小，谨慎观察' if ratio<1.5 else '',space_ratio=ratio,note='5分钟初步止跌、量比≥0.8；空间比仅作辅助提示，不再否决观察；仅日内观察，正式买入仍须通过趋势及完整确认条件')
    else:
        action['operation_context']=dict(label='减仓观察' if stock.holding else '暂缓买入',tone='neutral',lower=lower if stock.holding else 0,upper=upper if stock.holding else 0,note='5分钟已出现遇阻；正式减仓仍待完整确认',summary='5分钟遇阻，等待进一步确认')
