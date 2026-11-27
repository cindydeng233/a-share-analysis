"""Five-minute previews. Never upgrade the existing confirmed-entry decision."""
from datetime import datetime
import json
from signal_rules import meaningful, noise
from entry_methods import number
from position_trend import entry_allowed
from strategy_engine import VERSION, expected_bar_date, quote_fresh
from trial_signals import trading, SLOTS5
from intraday_trading import latest_slot

def evaluate(stock, signal, action, now=None):
    now=now or datetime.now()
    result=dict(active=False,side='',label='观察',reason='等待5分钟条件',stamp='',lower=0,upper=0)
    def out(reason,**kw):return dict(result,reason=reason,**kw)
    if not trading(now):return out('非交易时段')
    slot=latest_slot(now,SLOTS5)
    if not slot:return out('等待首根5分钟收线（最早9:36）')
    f=signal.get('strategy_features') or {}
    m=((signal.get('minute_resonance') or {}).get('minute_resonance') or {}).get('m5') or {}
    e=m.get('entry_evidence') or {}
    if f.get('version')!=VERSION or f.get('bar_date')!=expected_bar_date(now) or not quote_fresh(stock.updated_at,now):return out('日线或行情待更新')
    if not e.get('available') or e.get('stamp')!=slot:return out('等待最新完整5分钟数据及同时间量能')
    result['stamp']=slot
    levels=action.get('levels') or {};price=number(stock.price)
    stop=number(levels.get('stop'));pressure=number(levels.get('reduce'))
    close=number(e.get('close'));op=number(e.get('open'));low=number(e.get('low'));high=number(e.get('high'))
    t=action.get('intraday') or {}
    if action.get('label') in ('退出风险','止损','回避') or t.get('side')=='risk':return out('风险优先，沿用原风险提示')
    if (action.get('entry') or {}).get('primary',{}).get('actionable') or t.get('triggered'):return out('已有确认信号，优先显示确认结果')
    if min(price,stop,close,op,low,high)<=0:return out('5分钟价格依据不足')
    if price<=stop or number(e.get('day_low'))<=stop:return out('失效位已触及，暂停买入预警')
    # Failed pressure test on a completed bearish bar; no forecast of a new intraday pivot.
    if pressure>stop and high>=pressure*.995 and close<pressure and close<op and price<pressure and m.get('falling') and meaningful(op,close,e.get('atr',0)) and number(e.get('volume_ratio'))>=1.0:
        margin=noise(close,e.get('atr',0));lower=round(close-margin,2);upper=round(close+margin,2)
        if lower<=price<=upper:return out('5分钟触及日线压力后回落、动能转弱；15分钟尚未确认',active=True,side='sell',label='卖出预警',lower=lower,upper=upper)
    if action.get('label') in ('数据不足','数据待更新','趋势转弱','减仓','暂缓') or t.get('side')=='sell':return out('风险条件限制，暂停买入预警')
    if not entry_allowed(signal,now):return out('20日线底仓未转强或数据待确认，暂停买入预警')
    if not m.get('rising') or close<=op or not meaningful(op,close,e.get('atr',0)):return out('5分钟尚未初步走强')
    def buy(kind,lower,upper,reason):
        lower,upper=round(lower,2),round(upper,2)
        if lower<=stop or not lower<=price<=upper or not lower<=close<=upper:return None
        if pressure<=upper or (pressure-upper)/(upper-stop)<2:return None
        return out(reason+'；仅5分钟预警，15分钟条件待确认',active=True,side='buy',label='买入预警',kind=kind,lower=lower,upper=upper)
    trigger=number(levels.get('breakout'));cap=number(levels.get('entry_max'))
    if trigger>stop and cap>=trigger and f.get('contract') and entry_allowed(signal,now) and number(e.get('volume_ratio'))>=1.2:
        r=buy('breakout',trigger,cap,'5分钟阳线放量站上盘前突破位')
        if r:return r
    daily_support=number(levels.get('add'))
    if daily_support>stop and high>low and daily_support*.992<=low<=daily_support*1.008 and close>=daily_support and (close-low)/(high-low)>=.7 and number(e.get('volume_ratio'))>=1.0:
        r=buy('pullback',daily_support*.995,daily_support*1.012,'回踩盘前支撑后5分钟阳线收回，量能配合')
        if r:return r
    structure=f.get('pullback_structure') or {};support=number(structure.get('price'))
    if structure.get('version')==4 and structure.get('source') in ('前平台','抬高低点','确认前低') and support>stop and high>low:
        recovered=support*.992<=low<=support*1.008 and close>=support and (close-low)/(high-low)>=.7
        if recovered and f.get('shrink'):
            r=buy('left',support*.995,support*1.005,'日线支撑附近探低收回，止跌预警；尚未确认反转')
            if r:return r
    return out('未满足5分钟预警条件，或现价/上方空间不合适')

def remember(code, current, now=None):
    """Persist changes separately from confirmed trades, including cancellation."""
    from strategy_store import connect
    now=now or datetime.now();day=now.strftime('%Y-%m-%d')
    with connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS early_warning_events(code TEXT, day TEXT, payload TEXT, PRIMARY KEY(code,day))')
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT payload FROM early_warning_events WHERE code=? AND day=?',(code,day)).fetchone()
        events=json.loads(row[0]) if row else []
        previous=events[-1] if events else {}
        if not current['active'] and not previous.get('active'):return previous
        identity=lambda x:(x.get('active'),x.get('side'),x.get('stamp'),x.get('lower'),x.get('upper'))
        if identity(previous)!=identity(current):
            event=dict(current,observed_at=now.isoformat(timespec='seconds'),event='预警延续' if current['active'] and previous.get('active') else '预警出现' if current['active'] else '预警撤销')
            events.append(event);events=events[-200:]
            db.execute('INSERT OR REPLACE INTO early_warning_events VALUES(?,?,?)',(code,day,json.dumps(events,ensure_ascii=False)))
        return events[-1] if events else {}
