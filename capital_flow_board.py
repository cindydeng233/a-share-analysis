"""Three completed sessions, signed net sum, stable membership and dated live overlay."""
import copy,json,math,os,random,threading,time
from dataclasses import asdict
from datetime import datetime,timedelta
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request,urlopen
import strategy_engine as engine

ROOT=Path(__file__).resolve().parent/'data'
_LOCK=threading.RLock()
_HTTP_LOCK=threading.Lock()
_last_http=0
_cache={}

def number(v):
    try:
        x=float(v)
        return x if math.isfinite(x) else None
    except (ValueError,TypeError):return None

def get(url):
    global _last_http
    with _HTTP_LOCK:
        delay=1.05+random.random()*.2-(time.monotonic()-_last_http)
        if delay>0:time.sleep(delay)
        try:
            with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0','Referer':'https://quote.eastmoney.com/'}),timeout=8) as r:
                return json.loads(r.read().decode('utf8'))
        finally:_last_http=time.monotonic()

def days(now):
    end=datetime.strptime(engine.expected_bar_date(now),'%Y%m%d')
    result=[]
    while len(result)<3:
        if engine.is_trading_day(end):result.append(end.strftime('%Y%m%d'))
        end-=timedelta(days=1)
    return sorted(result)

def summarize(rows,expected,flow):
    byday={str(d)[:10].replace('-',''):number(v) for d,v in rows}
    if any(byday.get(d) is None for d in expected):return None
    values=[byday[d] for d in expected];net=sum(values)
    if flow=='all':return {'net':net,'days':sum(v>0 if net>=0 else v<0 for v in values),'latest_net':values[-1],'dates':list(expected)}
    n=sum(v>0 if flow=='inflow' else v<0 for v in values)
    if n<2 or (net<=0 if flow=='inflow' else net>=0):return {}
    return {'net':net,'days':n}

def history(code,expected,flow):
    secid=('1.' if code.startswith('6') else '0.')+code
    params={'secid':secid,'fields1':'f1,f2,f3,f7','fields2':'f51,f52','lmt':12}
    try:
        node=get('https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get?'+urlencode(params))
        rows=[str(x).split(',') for x in (node.get('data') or {}).get('klines',[])]
        result=summarize([(x[0],x[1]) for x in rows if len(x)>1],expected,flow)
        if result is not None:return result,'东方财富'
    except Exception:pass
    try:
        symbol=('sh' if code.startswith('6') else 'sz')+code
        rows=get('https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/MoneyFlow.ssl_qsfx_zjlrqs?'+urlencode({'page':1,'num':12,'sort':'opendate','asc':0,'daima':symbol}))
        return summarize([(x.get('opendate',''),x.get('netamount')) for x in rows],expected,flow),'新浪（与当日东财口径可能不同）'
    except Exception:return None,''

def overlay(items):
    if not items:return items
    try:
        params={'secids':','.join(('1.' if x.code.startswith('6') else '0.')+x.code for x in items),'fields':'f12,f2,f3,f62,f184,f124','fltt':2,'invt':2}
        node=get('https://push2.eastmoney.com/api/qt/ulist.np/get?'+urlencode(params))
        raw=(node.get('data') or {}).get('diff',[])
        lookup={str(x.get('f12')):x for x in (raw.values() if isinstance(raw,dict) else raw)}
        for p in items:
            x=lookup.get(p.code,{})
            epoch=number(x.get('f124'))
            if not epoch or number(x.get('f62')) is None or number(x.get('f184')) is None:continue
            from zoneinfo import ZoneInfo
            stamp=datetime.fromtimestamp(epoch,ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S')
            p.current_net=number(x['f62']);p.current_ratio=number(x['f184']);p.current_at=stamp
            p.main_net_ratio=p.current_ratio
            if number(x.get('f2')) is not None:p.price=float(x['f2'])
            if number(x.get('f3')) is not None:p.change_pct=float(x['f3'])
    except Exception:pass
    return items

def fetch(limit=10,force=False,flow='inflow'):
    from capital_rank import CapitalFlow,read_sustained_capital_cache
    if flow not in ('inflow','outflow'):raise ValueError(flow)
    with _LOCK:
        cached=_cache.get(flow)
        if not force and cached and time.time()-cached[0]<900:return copy.deepcopy(cached[1][:limit])
        path=ROOT/('capital_signed_'+flow+'.json');now=datetime.now();expected=days(now)
        try:state=json.loads(path.read_text(encoding='utf8'))
        except (OSError,ValueError):state={}
        items=[CapitalFlow(**p) for p in state.get('items',[])]
        if state.get('dates')!=expected:
            try:
                params={'pn':1,'pz':100,'po':1 if flow=='inflow' else 0,'np':1,'fltt':2,'invt':2,'fid':'f164','fs':'m:0+t:6+f:!2,m:1+t:2,m:1+t:23','fields':'f12,f14,f2,f3,f62,f184,f124'}
                node=get('https://push2delay.eastmoney.com/api/qt/clist/get?'+urlencode(params))
                raw=(node.get('data') or {}).get('diff',[])
                raw=list(raw.values()) if isinstance(raw,dict) else raw
                candidates=[x for x in raw if str(x.get('f12','')).startswith(('000','001','002','003','600','601','603','605'))][:35]
                verified=[];failed=0
                for x in candidates:
                    code=str(x['f12']);r,source=history(code,expected,flow)
                    if r is None:failed+=1;continue
                    if not r:continue
                    verified.append(CapitalFlow(0,code,str(x.get('f14','')),number(x.get('f2')) or 0,number(x.get('f3')) or 0,r['net'],0,0,now.isoformat(timespec='seconds'),r['days'],history_dates=','.join(expected),history_source=source,flow_version=2))
                # Incomplete source coverage never erases a saved board.
                if candidates and failed<=len(candidates)*.2:
                    verified.sort(key=lambda p:(-p.sustained_days,-abs(p.main_net_inflow),p.code))
                    items=verified[:10]
                    for i,p in enumerate(items,1):p.rank=i
                    state={'dates':expected,'items':[asdict(p) for p in items],'checked':len(candidates),'failed':failed}
                else:
                    for p in items:p.history_note='本期历史数据未齐，保留上期榜单'
            except Exception:
                for p in items:p.history_note='历史接口暂不可用，保留上期榜单'
        if not items and not state.get('dates'):
            items=read_sustained_capital_cache(flow)[:10]
            for p in items:p.history_note='旧榜保留；旧同向累计不可作为三日净额，待核验'
        items=overlay(items)
        if items or state.get('dates'):
            state['items']=[asdict(p) for p in items]
            temp=path.with_suffix('.tmp');temp.write_text(json.dumps(state,ensure_ascii=False),encoding='utf8');os.replace(temp,path)
        _cache[flow]=(time.time(),copy.deepcopy(items))
        return items[:limit]

_started=False

def start_background():
    global _started
    if _started:return
    _started=True
    def work():
        while True:
            for flow in ('inflow','outflow'):
                try:fetch(flow=flow)
                except Exception as exc:print('capital-signed',flow,type(exc).__name__)
            time.sleep(900)
    threading.Thread(target=work,name='capital-signed',daemon=True).start()
