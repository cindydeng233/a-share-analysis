"""Durable intraday breakouts keyed by stock, session and unchanged daily anchor."""
import json
from datetime import datetime
from strategy_engine import quote_fresh,expected_bar_date,VERSION
from intraday_trading import latest_slot
from trial_signals import SLOTS15,trading
from signal_rules import buffer

def transition(previous, state, level, atr, price, e, now, hard_risk=False):
    result=dict(previous or {})
    stamp=e.get('stamp','')
    if stamp and stamp<result.get('last_stamp',''):return result
    if hard_risk:
        if result:result.update(status='突破失效',valid=False,last_stamp=stamp,invalidated_at=stamp)
        return result
    if result and not result.get('valid') and stamp<=result.get('invalidated_at',''):return result
    if state.get('status')=='15分钟有效突破':
        return dict(status='15分钟有效突破',valid=True,confirmed_at=result.get('confirmed_at') if result.get('valid') else stamp,last_stamp=stamp)
    if not result:return {}
    result['last_stamp']=stamp
    if not result.get('valid'):return result
    margin=buffer(level,atr)
    # A completed close beyond the lower buffer invalidates the old breakout;
    # lack of volume does not excuse a structural failure.
    if e.get('close',0)<level-margin:
        return dict(result,status='突破失效',valid=False,invalidated_at=stamp)
    if price<level-margin:return dict(result,status='跌回突破位·待确认')
    if min(price,e.get('close',0))<=level+margin:return dict(result,status='突破回踩观察')
    return dict(result,status='突破后保持')

def apply(stock,signal,action,states,now=None):
    from strategy_store import connect
    now=now or datetime.now()
    f=signal.get('strategy_features') or {}
    m=((signal.get('minute_resonance') or {}).get('minute_resonance') or {}).get('m15') or {}
    e=m.get('entry_evidence') or {}
    fresh=(trading(now) and f.get('version')==VERSION and f.get('bar_date')==expected_bar_date(now)
           and quote_fresh(stock.updated_at,now) and m.get('available') and e.get('available')
           and e.get('stamp')==latest_slot(now,SLOTS15) and m.get('last_stamp')==e.get('stamp'))
    if not fresh:return states
    # Risk instructions do not change the independently verified price structure.
    hard=False
    with connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS breakout_memory(code TEXT, day TEXT, anchor TEXT, payload TEXT, PRIMARY KEY(code,day,anchor))')
        db.execute('BEGIN IMMEDIATE')
        for key in ('reduce','breakout'):
            state=states.get(key,{})
            level=state.get('price',0)
            if not level:continue
            anchor=f"{f.get('bar_date')}:{key}:{level:.4f}"
            day=now.strftime('%Y-%m-%d')
            row=db.execute('SELECT payload FROM breakout_memory WHERE code=? AND day=? AND anchor=?',(stock.code,day,anchor)).fetchone()
            previous=json.loads(row[0]) if row else {}
            result=transition(previous,state,level,f.get('atr',0),float(stock.price),e,now,hard)
            if not result:continue
            db.execute('INSERT OR REPLACE INTO breakout_memory VALUES(?,?,?,?)',(stock.code,day,anchor,json.dumps(result,ensure_ascii=False)))
            state.update(status=result['status'],tone='down' if not result['valid'] else 'neutral' if '观察' in result['status'] or '待确认' in result['status'] else 'up',breakout_valid=result['valid'],confirmed_at=result.get('confirmed_at',''))
            state['detail']=state.get('detail','')+'；本日突破确认记录：'+result.get('confirmed_at','')+'；缩量保持不撤销；已完成15分钟收盘跌破下方缓冲才判结构失效，盘中跌回先暂停保护。'
    return states

def operation(stock, action):
    """Display context only; explicit risk and stronger sell evidence take priority."""
    state=(action.get('price_states') or {}).get('breakout') or {}
    t=action.get('intraday') or {};p=(action.get('entry') or {}).get('primary') or {}
    holding=bool(stock.holding)
    if action.get('label') in ('退出风险','止损','回避'):
        return dict(label='退出风险' if holding else '停止入场',tone='down',note=action.get('note') or '已触及既定失效条件',summary='已触发失效条件，停止低吸')
    # Confirmed support loss blocks entry even when another entry setup is actionable.
    prices=action.get('price_states') or {}
    broken=next((name for key,name in [('structural','结构支撑'),('add','近端支撑')]
                 if (prices.get(key) or {}).get('status')=='15分钟确认跌破'),None)
    if broken:
        note=broken+'已确认跌破'
        if t.get('side')=='sell' and t.get('triggered'):
            return dict(label='日内减仓信号' if holding else '暂缓买入',tone='down' if holding else 'neutral',note=note+'；'+t.get('note',''),summary=note,lower=t.get('lower',0) if holding else 0,upper=t.get('upper',0) if holding else 0)
        return dict(label='支撑破位观察' if holding else '暂缓买入',tone='neutral',note=note+'；暂停新增买入，等待收回与承接确认',summary=note)
    if t.get('side')=='risk' and t.get('note')!='日线减仓风险优先，暂停日内买点':
        note=t.get('note','')
        summary={'今日分钟线曾跌破失效位，暂停低吸':'盘中触及失效价，等待修复',
                 '日线减仓风险优先，暂停日内买点':'日线转弱，暂停低吸',
                 '失效位已破，停止低吸观察':'失效位已破，停止低吸'}.get(note,note or '风险条件触发，暂停低吸')
        return dict(label='风险观察' if holding else '暂缓买入',tone='neutral',note=note,summary=summary)
    strong=t.get('side')=='sell' and t.get('triggered')
    if strong:return dict(label='日内减仓信号' if holding else '暂缓买入',tone='down' if holding else 'neutral',note=t.get('note',''),lower=t.get('lower',0) if holding else 0,upper=t.get('upper',0) if holding else 0)
    failed=[name for key,name in [('reduce','压力价'),('breakout','突破价')] if (prices.get(key) or {}).get('status') in ('突破失效','突破失败')]
    if failed:
        return dict(label='突破失败，暂停买入',tone='down',note='已完成15分钟收盘跌回'+ '及'.join(failed)+'下方缓冲；回落本身不等于正式卖出',summary='及'.join(failed)+'确认失守，等待重新确认')
    if action.get('breakout_warning'):return action['breakout_warning']
    if p.get('actionable') or (t.get('triggered') and t.get('side')=='buy'):
        if p.get('kind')!='left':return dict(label='买入',tone='up',lower=p.get('lower') or t.get('lower',0),upper=p.get('upper') or t.get('upper',0),note='完整买入条件已确认；普通观察不覆盖确认信号')
    if state.get('breakout_valid') and not p.get('actionable'):
        status=state.get('status','')
        if status=='跌回突破位·待确认':return dict(label='突破回落观察',tone='neutral',note='盘中跌回，暂停突破保护，等待收线',summary='盘中跌回突破位，等待收线')
        return dict(label='突破回踩观察' if '回踩' in status else '突破后持有观察' if holding else '突破后观察',tone='neutral',note='突破记录仍有效，普通分钟卖出观察不升级；等待合适入场' if not holding else '突破仍有效，关注回踩承接')
    if p.get('actionable') and p.get('kind')=='left':return dict(label='左侧试仓',tone='up',note='止跌条件满足，不代表右侧反转确认',lower=p.get('lower',0),upper=p.get('upper',0))
    w=action.get('early_warning') or {}
    if w.get('active') and w.get('side')=='sell':return dict(label='减仓预警' if holding else '暂缓买入',tone='down' if holding else 'neutral',note=w.get('reason',''),lower=w.get('lower',0) if holding else 0,upper=w.get('upper',0) if holding else 0)
    if t.get('side')=='sell':return dict(label='减仓观察' if holding else '暂缓买入',tone='neutral',note=t.get('note',''),lower=t.get('lower',0) if holding else 0,upper=t.get('upper',0) if holding else 0)
    # These are observations only; confirmed entries keep their existing display.
    if p.get('actionable') or (t.get('triggered') and t.get('side')=='buy'):return {}
    if action.get('label') in ('数据不足','数据待更新','减仓','暂缓'):return {}
    if state.get('status')=='越过·待确认':
        return dict(label='向上突破观察',tone='neutral',summary='已越过突破区域，等待确认',note='现价越过突破价，尚未通过15分钟确认；不代表买入条件满足')
    pressure=prices.get('reduce') or {}
    if pressure.get('breakout_valid') and pressure.get('status') in ('15分钟有效突破','重新站稳','突破后保持','突破回踩观察'):
        target=float(state.get('price') or 0)
        hint=f'压力突破仍保持，关注{target:.2f}' if target>float(pressure.get('price') or 0) else '压力突破仍保持，等待入场条件'
        return dict(label='压力突破观察',tone='neutral',summary=hint,note='压力位已确认突破，尚未满足更高突破位或买点条件')
    if pressure.get('status')=='越过·待确认':
        return dict(label='压力突破观察',tone='neutral',summary='已越过压力，等待确认',note='仅价格越过压力位，尚未通过15分钟确认')
    return {}


def observe_event(stock, action, now=None):
    """Record first observation, not a fabricated historical crossing timestamp."""
    from strategy_store import connect
    now=now or datetime.now()
    context=action.get('operation_context') or {}
    label=context.get('label','')
    if label not in ('向上突破观察','压力突破观察','突破后观察','突破后持有观察','突破回踩观察'):return
    key='reduce' if label=='压力突破观察' else 'breakout'
    state=(action.get('price_states') or {}).get(key) or {}
    kind='越过待确认' if state.get('status')=='越过·待确认' else '回踩观察' if state.get('status')=='突破回踩观察' else '确认保持'
    anchor=f"{key}:{state.get('price',0):.4f}:{kind}"
    day=now.strftime('%Y-%m-%d')
    with connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS upward_observations(code TEXT, day TEXT, anchor TEXT, observed_at TEXT, PRIMARY KEY(code,day,anchor))')
        db.execute('INSERT OR IGNORE INTO upward_observations VALUES(?,?,?,?)',(stock.code,day,anchor,now.isoformat(timespec='seconds')))
        stamp=db.execute('SELECT observed_at FROM upward_observations WHERE code=? AND day=? AND anchor=?',(stock.code,day,anchor)).fetchone()[0]
    context['observed_at']=stamp
    context['note']=context.get('note','')+'；本日首次观察到此状态：'+stamp+'（非历史穿越时刻）'
