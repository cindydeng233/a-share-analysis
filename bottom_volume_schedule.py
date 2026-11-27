"""Two persisted full-universe sessions: 11:35 preview and 15:10 close confirmation."""
import copy,json,threading,time,os,tempfile
from pathlib import Path
from datetime import datetime,timedelta
from concurrent.futures import ThreadPoolExecutor,as_completed
import strategy_engine as engine
import bottom_volume as bv
from trial_signals import SLOTS5
FILE=Path(__file__).resolve().parent/'data/bottom_volume_rounds.json'
_lock=threading.RLock()
_started=False
_state=None

def complete(r):
    total=r.get('total',0)
    return total>0 and r.get('processed',0)>=total and r.get('failed',total)<=total*.05

def read():
    global _state
    with _lock:
        if _state is None:
            try:_state=json.loads(FILE.read_text(encoding='utf8'))
            except (OSError,ValueError):_state={'rounds':{}}
            _state['running']=False
        return copy.deepcopy(_state)

def save():
    FILE.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile('w',encoding='utf8',dir=FILE.parent,delete=False) as f:
        json.dump(_state,f,ensure_ascii=False);name=f.name
    os.replace(name,FILE)

def due(now,state):
    if state.get('running'):return None
    hm=now.strftime('%H:%M')
    target=now if engine.is_trading_day(now) and hm>='15:10' else now-timedelta(days=1)
    while not engine.is_trading_day(target):target-=timedelta(days=1)
    day=target.strftime('%Y%m%d')
    # After close, don't reconstruct today's noon from a later daily quote.
    phase='close'
    r=state.get('rounds',{}).get(day+'-'+phase)
    if not r:
        if target.date()==now.date():return day,phase
        return None
    if complete(r):return None
    attempts=r.get('attempts',1)
    if attempts>=12:return None
    try:last=datetime.fromisoformat(r.get('completed_at') or state.get('started_at',''))
    except ValueError:last=now-timedelta(hours=1)
    if (now-last).total_seconds()>=min(60,15*attempts)*60:return day,phase
    return None


def daily_rows(code,day):
    """Validate freshness; replace whole histories, never splice adjustment bases."""
    try:raw=bv._fetch(code)
    except Exception:raw=[]
    rows=engine.normalize(raw)
    if len(rows)>=70 and any(r[0]==day for r in rows):return raw
    import swing_points as sp
    for fetch in (sp._fetch_baidu,sp._fetch_sina):
        try:
            candidate=fetch(code)
            normalized=engine.normalize(candidate)
            if len(normalized)>=70 and any(r[0]==day for r in normalized):return candidate
        except Exception:pass
    return raw

def morning(raw,day):
    required=[s for s in SLOTS5 if s<='1130']
    rows={str(r[0])[:12]:r for r in raw if len(r)>=6}
    group=[rows.get(day+s) for s in required]
    if any(r is None for r in group):return None
    values=[[float(x) for x in r[1:6]] for r in group]
    import math
    if any(not all(math.isfinite(x) for x in v) or min(v[:4])<=0 or v[4]<0 or v[2]<max(v[0],v[1],v[3]) or v[3]>min(v[0],v[1]) for v in values):return None
    return (day,values[0][0],max(v[2] for v in values),min(v[3] for v in values),values[-1][1],sum(v[4] for v in values))

def evaluate(item,day,phase):
    raw=daily_rows(item['code'],day) if phase=='close' else bv._fetch(item['code'])
    normalized=engine.normalize(raw)
    bars=[(r[0],r[1],r[3],r[4],r[2],r[5]) for r in normalized if r[0]<=day]
    if len(bars)<70:raise ValueError('日线不足70根')
    if phase=='close':
        if not bars or bars[-1][0]!=day:raise ValueError('当日日线未到齐')
        p=bv.analyze(item['code'],item.get('name',''),bars=bars)
        if not p or p.get('broken') or p.get('days_since',999)>bv.MAX_SIGNAL_AGE:return None
        p['volume_basis']='全天 / 前5日全天均量'
    else:
        from intraday_points import _fetch_bars
        minutes=_fetch_bars(item['code'],'m5')
        current=morning(minutes,day)
        history=[b for b in bars if b[0]<day]
        if not current or len(history)<69:raise ValueError('午盘或历史日线不足')
        expected=engine.expected_bar_date(datetime.strptime(day+'1135','%Y%m%d%H%M'))
        if history[-1][0]!=expected:raise ValueError('历史日线过期')
        # Multi-day candidates use completed daily bars, never half-day stabilization.
        previous=bv.analyze(item['code'],item.get('name',''),bars=history)
        if previous and not previous.get('broken') and previous.get('days_since',999)<=bv.MAX_SIGNAL_AGE:
            previous.update(round_phase=phase,round_day=day,strategy='bottom_volume',strategy_name='底部三倍放量',
                            stage=previous['buy_state'],historical_state=previous['buy_state'],support=previous.get('pullback_support') or previous['box_high'],
                            pressure=previous['box_high'],trigger=previous['signal_high'],bar_date=history[-1][0],volume_basis='信号日 / 前5日全天均量',flow_available=False)
            return previous
        prior=[morning(minutes,b[0]) for b in history[-5:]]
        # Minute OHLC is unadjusted; reject a changed adjustment basis.
        if any(m and (m[2]>b[2]*1.002 or m[3]<b[3]*.998) for m,b in zip(prior,history[-5:])):raise ValueError('分钟与日线口径需核验')
        same=all(prior)
        avg=sum(m[5] for m in prior)/5 if same else sum(b[5] for b in history[-5:])/5
        if avg<=0:raise ValueError('量能基数无效')
        p=bv.analyze(item['code'],item.get('name',''),bars=history+[current],volume_average=avg)
        if not p:
            if not same:raise ValueError('午盘历史不足；未达到半日对全天3倍兜底条件')
            return None
        p['volume_basis']='上午 / 前5日上午均量' if same else '半日已达前5日全天均量3倍（非同时间比）'
    p.update(round_phase=phase,round_day=day,strategy='bottom_volume',strategy_name='底部三倍放量',stage='午盘候选' if phase=='noon' else '收盘确认',support=p.get('box_high'),pressure=p.get('box_high'),trigger=p.get('signal_high'),bar_date=day,
             buy_state='午盘候选·待收盘确认' if phase=='noon' else p.get('buy_state','等待买点'),historical_state=p.get('buy_state'),flow_available=False)
    if phase=='close':
        from bottom_volume_resonance import evidence
        p['resonance_evidence']=evidence(p,bars)
    return p

def run_round(day,phase):
    global _state
    read()
    from opportunity_service import universe
    stocks=universe()
    if not stocks:return
    with _lock:
        if _state.get('running'):return
        _state.update(running=True,phase=phase,day=day,processed=0,total=len(stocks),failed=0,started_at=datetime.now().isoformat(timespec='seconds'));save()
    candidates=[];failures=[]
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures={pool.submit(evaluate,s,day,phase):s['code'] for s in stocks}
            for f in as_completed(futures):
                try:
                    p=f.result()
                    if p:candidates.append(p)
                except Exception as exc:failures.append({'code':futures[f],'reason':str(exc)[:120]})
                with _lock:
                    _state['processed']+=1;_state['failed']=len(failures)
                    if phase=='close':
                        _state['partial_round']=dict(day=day,phase=phase,items=list(candidates),processed=_state['processed'],total=len(stocks))
        candidates.sort(key=lambda p:p.get('score',0),reverse=True)
        attempts=_state.get('rounds',{}).get(day+'-'+phase,{}).get('attempts',0)+1
        result=dict(mode='daily_pullback_v2',attempts=attempts,day=day,phase=phase,items=candidates,total=len(stocks),processed=len(stocks),failed=len(failures),failures=failures,completed_at=datetime.now().isoformat(timespec='seconds'))
        with _lock:
            _state['rounds'][day+'-'+phase]=result
            _state['rounds']=dict(sorted(_state['rounds'].items())[-20:])
            _state['latest']=day+'-'+phase
    finally:
        with _lock:_state['running']=False;save()
    if phase=='close':
        from bottom_volume_resonance import refresh
        refresh()

def formal_round(state=None):
    """Noon never replaces the formal list; failed close retains an older close."""
    state=read() if state is None else state
    rounds=sorted((r for r in state.get('rounds',{}).values() if r.get('phase')=='close'),key=lambda r:r.get('day',''),reverse=True)
    for r in rounds:
        if complete(r):
            return copy.deepcopy(r), bool(rounds and r is not rounds[0])
    recovered=state.get('daily_recovery',{})
    return copy.deepcopy(recovered), bool(rounds)


def noon_reminders(state=None, day=None):
    state=read() if state is None else state
    day=day or datetime.now().strftime('%Y%m%d')
    r=copy.deepcopy(state.get('rounds',{}).get(day+'-noon',{}))
    r['items']=[p for p in r.get('items',[]) if p.get('signal_date')==day]
    return r


def display(limit=5):
    r,fallback=formal_round()
    items=copy.deepcopy(r.get('items',[])[:limit])
    for p in items:p['round_fallback']=fallback or r.get('phase')=='daily_recovery'
    return items


def status_text(state=None):
    state=read() if state is None else state
    r,fallback=formal_round(state)
    date=r.get('day','暂无')
    latest=state.get('rounds',{}).get(state.get('latest'),{})
    if state.get('running'):
        return f"收盘扫描中 {state.get('processed',0)}/{state.get('total',0)} · 当前名单依据 {date} · 完成后统一发布"
    if fallback or r.get('phase')=='daily_recovery':
        return f"历史跟踪，非当日新推荐 · 依据 {date} · 最近扫描缺失 {latest.get('failed',0)}/{latest.get('total',0)} · 数据不足自动重试（每轮最多12次）"
    if not r:return '等待完整收盘扫描，暂无正式推荐'
    return f"日线推荐 · 依据 {date} 收盘 · 数据覆盖 {r.get('total',0)-r.get('failed',0)}/{r.get('total',0)} · "+('本轮暂无符合条件的股票' if not r.get('items') else '盘中名单保持稳定')


def current_state(p,quote=None):
    from datetime import datetime
    q=quote or {};now=datetime.now()
    if engine.quote_fresh(q.get('updated_at'),now):
        p.update(price=q['price'],quote_updated_at=q['updated_at'])
        price=p['price'];stop=p.get('stop',0);support=p.get('support',0);trigger=p.get('trigger',0)
        p['current_status']=('盘中跌破失效价' if price<stop else '回落至支撑下方，等待承接' if price<support else '越过突破参考，待量价确认' if price>=trigger else '支撑上方，等待新买点')
    else:p['current_status']='报价待更新；保留本轮信号'
    return p

def start_background():
    global _started
    with _lock:
        if _started:return
        _started=True
    def work():
        while True:
            try:
                task=due(datetime.now(),read())
                if task:run_round(*task)
            except Exception as exc:print('bottom-volume-round',type(exc).__name__,str(exc))
            time.sleep(30)
    threading.Thread(target=work,name='bottom-volume-schedule',daemon=True).start()
