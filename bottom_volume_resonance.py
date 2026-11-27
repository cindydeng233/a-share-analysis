"""Dated daily recommendations; missing data never becomes a recommendation."""
import copy
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
import strategy_engine as engine

FILE=Path(__file__).resolve().parent/'data/bottom_volume_resonance.json'
_lock=threading.RLock()
_refresh_lock=threading.Lock()
_started=False
LABELS=('低位回踩转强＋资金支持','低位回踩守住｜等待突破','尚未回踩或位置偏离｜候选观察')

def failed(p):
    from bottom_volume_trial import FILE as trial_file
    key='|'.join(str(p.get(k,'')) for k in ('code','signal_date','pullback_day','stop_date','stop'))
    try:saved=json.loads(trial_file.read_text(encoding='utf8'))
    except (OSError,ValueError):saved={}
    return bool(p.get('broken') or p.get('live_risk') or (p.get('trial_state') or {}).get('tone')=='down' or saved.get(key,{}).get('label')=='有效跌破｜本次计划失效')

def low_position(p):
    e=p.get('resonance_evidence') or {}
    return e.get('version')==2 and isinstance(e.get('pre_percentile'),(int,float)) and isinstance(e.get('current_percentile'),(int,float)) and e['pre_percentile']<=35 and e['current_percentile']<=50


def evidence(p,bars):
    """bars use scanner order: date, open, high, low, close, volume."""
    if len(bars)<6:return {}
    last=bars[-1];base=float(p.get('pullback_support') or p.get('box_high') or 0)
    stop=float(p.get('stop') or 0)
    valid=not p.get('broken') and base>0 and last[4]>=base and last[4]>stop
    turns=[];held=False
    for i in range(max(5,len(bars)-5),len(bars)-1):
        b=bars[i]
        if b[0]<=p.get('signal_date',''):continue
        avg=sum(x[5] for x in bars[i-5:i])/5
        if avg>0 and b[5]<avg*.85 and b[3]>=base and b[4]<bars[i-1][4]:
            held=held or (min(x[3] for x in bars[i:])>=base and last[4]>=bars[-2][4])
            high=max(x[2] for x in bars[i:-1])
            volume=sum(x[5] for x in bars[-6:-1])/5
            if min(x[3] for x in bars[i:])>=base and last[4]>high and volume>0 and last[5]>=volume*1.2:
                turns.append(high)
    trigger=turns[-1] if turns else float(p.get('signal_high') or 0)
    extended=bool(trigger and last[4]>trigger*1.03)
    rising=last[4]>sum(x[4] for x in bars[-5:])/5>sum(x[4] for x in bars[-6:-1])/5 and last[4]>float(p.get('signal_close') or 0)
    index=next((i for i,b in enumerate(bars) if b[0]==p.get('signal_date')),0)
    pre=[b[4] for b in bars[max(0,index-250):index]]
    current=[b[4] for b in bars[-250:]]
    percentile=lambda values:sum(v<values[-1] for v in values)/len(values)*100 if values else None
    return dict(version=2,valid=valid,held=held,pre_percentile=percentile(pre),current_percentile=percentile(current),pre_samples=len(pre),current_samples=len(current),turned=bool(turns),extended=extended,rising=rising,trigger=trigger,day=last[0])


def classify(p,flow,day):
    e=p.get('resonance_evidence') or {}
    if p.get('latest_date')!=day or e.get('day')!=day or not e.get('valid'):return None
    if not low_position(p) or failed(p):return None
    if not flow or not flow.get('dates') or flow['dates'][-1]!=day:return None
    if flow.get('net',0)<=0 or flow.get('days',0)<2 or flow.get('latest_net',0)<=0:return None
    if e.get('extended') and not e.get('rising'):return None
    tier=2 if e.get('extended') or not e.get('held') else 0 if e.get('turned') else 1
    return dict(p,resonance_tier=tier,resonance_label=LABELS[tier],resonance_day=day,resonance_flow=flow,resonance_historical=False)


def rank(p):
    e=p.get('resonance_evidence') or {}
    preferred=low_position(p) and e['pre_percentile']<=25 and e['current_percentile']<=40
    return (bool(p.get('resonance_historical')),p.get('resonance_tier',99),not preferred,-float(p.get('score') or 0),p.get('code',''))


def select(items):
    unique={}
    for p in sorted(items,key=rank):
        if p.get('resonance_tier') in (0,1) and low_position(p) and not failed(p):unique.setdefault(p['code'],p)
    return list(unique.values())[:5]


def read():
    with _lock:
        try:return json.loads(FILE.read_text(encoding='utf8'))
        except (OSError,ValueError):return {}


def display(now=None):
    s=read();day=engine.expected_bar_date(now or datetime.now())
    items=copy.deepcopy(s.get('items',[]))
    for p in items:
        p['resonance_historical']=p.get('resonance_day',s.get('day'))!=day
    return select(items)


def status_text():
    s=read();day=engine.expected_bar_date(datetime.now())
    items=display();current=sum(not p['resonance_historical'] for p in items)
    return f"已核验范围内优选 · 最新日线 {day} · 当期 {current}只，历史保留 {len(items)-current}只 / 合计最多5只 · 已核验 {s.get('checked',0)}/{s.get('total',0)}只，数据待补 {s.get('missing',0)}只"+(' · 正在逐只核验' if s.get('running') else '')


def write(state):
    with _lock:
        FILE.parent.mkdir(parents=True,exist_ok=True)
        temp=FILE.with_suffix('.tmp');temp.write_text(json.dumps(state,ensure_ascii=False),encoding='utf8');os.replace(temp,FILE)


def candidate_pool(state,old,day):
    """Partial scans count; older candidates are seeds to recheck, not new picks."""
    pool={p['code']:dict(p) for p in old.get('items',[])}
    import bottom_volume_schedule as schedule
    formal,_=schedule.formal_round(state)
    recent=sorted((x for x in state.get('rounds',{}).values() if x.get('phase')=='close' and x.get('day','')<=day),key=lambda x:x.get('day',''))
    rounds=[formal]+recent[-1:]+[state.get('partial_round',{})]
    for round_ in rounds:
        if round_.get('phase') not in ('close','daily_recovery') or round_.get('day','')>day:continue
        for p in round_.get('items',[]):pool[p['code']]=dict(p)
    return sorted(pool.values(),key=lambda p:(p.get('latest_date')!=day,-float(p.get('score') or 0),p['code']))


def refresh():
    if not _refresh_lock.acquire(blocking=False):return
    try:_refresh()
    finally:_refresh_lock.release()


def _refresh():
    import bottom_volume_schedule as schedule
    import capital_flow_board as capital
    day=engine.expected_bar_date(datetime.now())
    old=read();candidates=candidate_pool(schedule.read(),old,day)
    previous=old.get('verified',{}) if old.get('day')==day else {}
    expected=capital.days(datetime.strptime(day+'1600','%Y%m%d%H%M'))
    verified=copy.deepcopy(previous);items={p['code']:p for p in old.get('items',[])};missing=0;checked=0
    rejected={p['code']:p for p in old.get('rejected',[])}
    for p in items.values():p['resonance_historical']=p.get('resonance_day',old.get('day'))!=day
    def publish(running):
        all_items=list(items.values())
        write(dict(day=day,items=all_items,rejected=list(rejected.values()),verified=verified,checked=checked,total=len(candidates),missing=missing,running=running,updated_at=datetime.now().isoformat(timespec='seconds')))
    publish(True)
    for candidate in candidates:
        p=dict(candidate);code=p['code']
        if p.get('latest_date')!=day or p.get('resonance_evidence',{}).get('day')!=day or p.get('resonance_evidence',{}).get('version')!=2:
            try:
                p=schedule.evaluate(candidate,day,'close')
            except Exception:
                missing+=1;publish(True);continue
            if p is None:
                items.pop(code,None);checked+=1;publish(True);continue
        if not p.get('resonance_evidence',{}).get('valid') or p.get('broken'):
            items.pop(code,None);checked+=1;publish(True);continue
        if failed(p):
            rejected[code]=dict(p,excluded_reason='计划已失效');items.pop(code,None);checked+=1;publish(True);continue
        if not low_position(p):
            rejected[code]=dict(p,excluded_reason='低位分位不符合');items.pop(code,None);checked+=1;publish(True);continue
        rejected.pop(code,None)
        flow=verified.get(code)
        if flow is None:
            flow,source=capital.history(code,expected,'all')
            if flow is not None:
                flow=dict(flow,source=source);verified[code]=flow
        if flow is None or p.get('resonance_evidence',{}).get('day')!=day:
            missing+=1;publish(True);continue
        checked+=1
        pick=classify(p,flow,day)
        items.pop(code,None)
        if pick:items[code]=pick
        publish(True)
    publish(False)


def start_background():
    global _started
    if _started:return
    _started=True
    def work():
        while True:
            try:refresh()
            except Exception as exc:print('bottom-resonance',type(exc).__name__,str(exc))
            time.sleep(900)
    threading.Thread(target=work,name='bottom-resonance',daemon=True).start()
