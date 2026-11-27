"""Five-minute failure warnings for observed intraday pressure/breakout crossings."""
import json
from datetime import datetime
from entry_methods import number
from strategy_engine import VERSION,expected_bar_date,quote_fresh
from intraday_trading import latest_slot
from trial_signals import SLOTS5,SLOTS15,trading
from signal_rules import buffer,noise


def step(old,level,atr,price,c):
    state=dict(old or {})
    stamp=c['stamp']
    if stamp<state.get('stamp',''):return state,None
    state['stamp']=stamp
    margin=buffer(level,atr)
    close=number(c.get('close'));op=number(c.get('open'));high=number(c.get('high'));low=number(c.get('low'))
    if price>level+margin or high>level+margin or number(c.get('previous_high'))>level+margin or number(c.get('previous_close'))>level+margin:
        state['crossed']=True
    if not state.get('crossed'):return state,None
    n=noise(close,c.get('minute_atr'))
    bearish=close<op and op-close>=n
    rejection=high-max(op,close)>=max(abs(op-close),n) and high>low and (close-low)/(high-low)<=.5
    warning=close<level-margin and price<level-margin and (bearish or rejection)
    if warning:
        state['warned']=True
        return state,('突破回落预警',f'5分钟未守住{level:.2f}，暂停追入','5分钟回落预警')
    if state.get('warned'):
        recovered=(close>=level and price>=level and close>op and high>low and (close-low)/(high-low)>=.5)
        if recovered:
            state.update(warned=False,recovered_stamp=stamp)
            return state,('收回观察',f'已收回{level:.2f}，等待后续承接','5分钟收回观察')
        return state,('突破回落观察',f'关注{level:.2f}，等待收回确认','回落后待修复')
    if price<level-margin:
        state['warned']=True
        return state,('突破回落观察',f'盘中跌回{level:.2f}，等待5分钟收线','跌回·待5分钟确认')
    if state.get('recovered_stamp'):
        return state,('收回观察',f'已收回{level:.2f}，等待后续承接','5分钟收回观察')
    return state,None


def evaluate(stock,signal,action,now=None):
    from strategy_store import connect
    now=now or datetime.now()
    f=signal.get('strategy_features') or {}
    m=((signal.get('minute_resonance') or {}).get('minute_resonance') or {}).get('m5') or {}
    c=m.get('trade_context') or {}
    if not (trading(now) and f.get('version')==VERSION and f.get('bar_date')==expected_bar_date(now)
            and quote_fresh(stock.updated_at,now) and m.get('available') and c.get('stamp')==latest_slot(now,SLOTS5)):
        return {}
    if min(number(c.get(k)) for k in ('open','close','high','low'))<=0:return {}
    choices=[]
    with connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS breakout_five_warnings(code TEXT, day TEXT, anchor TEXT, payload TEXT, PRIMARY KEY(code,day,anchor))')
        db.execute('BEGIN IMMEDIATE')
        for key,title in [('breakout','突破'),('reduce','压力')]:
            price_state=(action.get('price_states') or {}).get(key) or {}
            level=number(price_state.get('price'))
            if level<=0:continue
            anchor=f"{f['bar_date']}:{key}:{level:.4f}";day=now.strftime('%Y-%m-%d')
            row=db.execute('SELECT payload FROM breakout_five_warnings WHERE code=? AND day=? AND anchor=?',(stock.code,day,anchor)).fetchone()
            old=json.loads(row[0]) if row else {}
            if price_state.get('breakout_valid'):old['crossed']=True
            state,event=step(old,level,number(f.get('atr')),number(stock.price),c)
            m15=((signal.get('minute_resonance') or {}).get('minute_resonance') or {}).get('m15') or {}
            e15=m15.get('entry_evidence') or {}
            recovered15=(m15.get('available') and e15.get('available')
                         and m15.get('last_stamp')==e15.get('stamp')==latest_slot(now,SLOTS15)
                         and number(e15.get('close'))>=level+buffer(level,number(f.get('atr')))
                         and number(stock.price)>=level+buffer(level,number(f.get('atr'))))
            if (event and event[0]=='收回观察' and price_state.get('breakout_valid') and recovered15
                    and m15.get('last_stamp','')>state.get('recovered_stamp','')):
                state.pop('recovered_stamp',None)
                price_state.update(status='重新站稳',tone='up')
                event=None
            db.execute('INSERT OR REPLACE INTO breakout_five_warnings VALUES(?,?,?,?)',(stock.code,day,anchor,json.dumps(state,ensure_ascii=False)))
            if event and price_state.get('status') not in ('突破失效','突破失败'):
                label,summary,status=event
                severity={'突破回落预警':0,'突破回落观察':1,'收回观察':2}[label]
                label=('压力位回落观察' if key=='reduce' else '突破回落观察') if severity<2 else '收回观察'
                price_state.update(status=status,tone='neutral')
                detail=f'{title}价{level:.2f}；5分钟线{c["stamp"]}；下方缓冲{level-buffer(level,number(f.get("atr"))):.2f}；回落预警不等于正式卖出。'
                price_state['detail']=price_state.get('detail','')+'；'+detail
                choices.append(dict(label=label,tone='neutral',summary=summary,note=detail,stamp=c['stamp'],level=level,key=key,severity=severity))
    if not choices:return {}
    result=min(choices,key=lambda x:(x['severity'],x['key']!='breakout'))
    falling=[x for x in choices if x['severity']<2]
    if len(falling)==2:
        result=dict(result,label='突破回落观察',summary='已跌回压力价及突破价，暂停追入',note='；'.join(x['note'] for x in falling))
    return result
