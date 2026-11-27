"""Background-only market flow monitor. Missing/stale inputs never confirm signals."""
from __future__ import annotations
import copy
import json
import math
import statistics
import threading
from datetime import datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from zoneinfo import ZoneInfo
from strategy_engine import expected_bar_date, is_trading_day

PATH = Path(__file__).resolve().parent / 'data/market_warning.json'
LOCK = threading.RLock()
STARTED = False
STATE = {}
SOURCE = '东方财富沪深大盘主力资金（上证+深证合并口径）'

def now_cn():
    return datetime.now(ZoneInfo('Asia/Shanghai')).replace(tzinfo=None)

def read():
    try:
        v=json.loads(PATH.read_text('utf-8'))
        return v if v.get('version')==1 else {}
    except (OSError,ValueError,AttributeError): return {}

def request(url):
    with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0','Referer':'https://quote.eastmoney.com/'}),timeout=10) as r:
        return json.load(r)

def number(v):
    n=float(v)
    if not math.isfinite(n): raise ValueError('non-finite')
    return n

def parse_flow(payload):
    rows={}
    for line in (payload.get('data') or {}).get('klines',[]):
        try:
            f=line.split(','); day=datetime.strptime(f[0],'%Y-%m-%d').strftime('%Y%m%d')
            # f52 is main net amount in yuan; do not substitute missing values with zero.
            rows[day]={'date':day,'net':number(f[1])/1e8}
        except (ValueError,IndexError,TypeError): continue
    return [rows[k] for k in sorted(rows)]

def fetch_flow():
    params={'lmt':80,'klt':101,'secid':'1.000001','secid2':'0.399001','fields1':'f1,f2,f3,f7','fields2':','.join('f'+str(i) for i in range(51,66))}
    d=request('https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get?'+urlencode(params))
    rows=parse_flow(d)
    if not rows: raise ValueError('empty flow')
    return rows

def fetch_breadth():
    params={'fltt':2,'secids':'1.000001,0.399001','fields':'f12,f13,f104,f105,f106,f124'}
    d=request('https://push2.eastmoney.com/api/qt/ulist.np/get?'+urlencode(params))
    rows=(d.get('data') or {}).get('diff') or []
    if isinstance(rows,dict): rows=list(rows.values())
    by={str(r.get('f13'))+'.'+str(r.get('f12')):r for r in rows}
    items=[by[k] for k in ('1.000001','0.399001')]
    stamps=[datetime.fromtimestamp(number(r['f124']),ZoneInfo('Asia/Shanghai')).replace(tzinfo=None) for r in items]
    if max(stamps)-min(stamps)>timedelta(minutes=5): raise ValueError('timestamps differ')
    values={k:sum(int(number(r[f])) for r in items) for k,f in [('up','f104'),('down','f105'),('flat','f106')]}
    if min(values.values())<0 or sum(values.values())<=0: raise ValueError('invalid breadth')
    return dict(values,stamp=min(stamps).isoformat(timespec='seconds'))

def calendar_days(end,n):
    d=datetime.strptime(end,'%Y%m%d'); days=[]
    while len(days)<n:
        if is_trading_day(d): days.append(d.strftime('%Y%m%d'))
        d-=timedelta(days=1)
    return days[::-1]

def closed_flow(rows,now):
    end=expected_bar_date(now)
    return sorted((r for r in rows if r['date']<=end),key=lambda r:r['date'])

def window(rows,n,end):
    by={r['date']:r for r in rows}; days=calendar_days(end,n)
    found=[by[d] for d in days if d in by]
    ready=len(found)==n
    return {'days':n,'coverage':len(found),'ready':ready,'rows':found,'net':sum(r['net'] for r in found) if ready else None,
            'up':sum(r['net']>0 for r in found),'down':sum(r['net']<0 for r in found),'flat':sum(r['net']==0 for r in found)}

def index_signal(history,end):
    signs=[]; labels=[]; repairs=[]
    for symbol,name in [('sh000001','上证'),('sz399001','深证')]:
        try:
            rows=sorted([r for r in history.get(symbol,[]) if str(r[0])[:10].replace('-','')<=end],key=lambda r:r[0])
            if len(rows)<22 or str(rows[-1][0])[:10].replace('-','')!=end: raise ValueError()
            if [str(r[0])[:10].replace('-','') for r in rows[-22:]] != calendar_days(end,22): raise ValueError()
            upper=max(number(r[3]) for r in rows[-22:-2]); lower=min(number(r[4]) for r in rows[-22:-2])
            closes=[number(r[2]) for r in rows[-2:]]
            sign=1 if min(closes)>upper else -1 if max(closes)<lower else 0
            signs.append(sign);labels.append(name+('突破站稳' if sign==1 else '跌破确认' if sign==-1 else '区间内'))
            values=[number(r[2]) for r in rows]
            ma5=sum(values[-5:])/5;old5=sum(values[-6:-1])/5
            repairs.append(values[-1]>ma5 and ma5>old5 and values[-1]>values[-2])
        except (ValueError,TypeError,IndexError): return {'ready':False,'sign':0,'label':'指数日线待更新','note':'需要两大指数连续22个交易日数据'}
    sign=signs[0] if signs[0]==signs[1] else 0
    repair=all(repairs) and sign!=-1
    return {'ready':True,'sign':sign,'repair':repair,'label':'突破站稳' if sign==1 else '关键位失守' if sign==-1 else '短期修复｜突破待确认' if repair else '区间整理｜突破待确认','note':' / '.join(labels)+'；强突破需日线连续2日确认；短期修复需两指数收盘站上向上5日线且较前收上涨'}

def evaluate(data,now=None):
    now=now or now_cn(); end=expected_bar_date(now)
    rows=closed_flow(data.get('flow',[]),now)
    checked=data.get('flow_checked')
    if checked:
        stamp=datetime.fromisoformat(checked)
        if stamp.strftime('%Y%m%d')<end or (stamp.strftime('%Y%m%d')==end and stamp.strftime('%H:%M')<'15:05'):
            rows=[r for r in rows if r['date']<end]
    w7=window(rows,7,end);w20=window(rows,20,end)
    base=window(rows,23,end); money={'ready':False,'sign':0,'label':'资金历史待补齐','note':'需要最近23个完整交易日'}
    if base['ready']:
        vals=[r['net'] for r in base['rows']]; recent=vals[-3:]; avg=statistics.mean(abs(v) for v in vals[:-3]); net=sum(recent)
        sign=1 if net>0 and sum(v>0 for v in recent)>=2 else -1 if net<0 and sum(v<0 for v in recent)>=2 else 0
        direction=sign
        if avg==0 or abs(net)/3 < avg*.8:sign=0
        money={'ready':True,'sign':sign,'direction':direction,'label':'净流入增强' if sign==1 else '净流出加重' if sign==-1 else '资金回流｜力度一般' if direction==1 else '净流出｜力度一般' if direction==-1 else '资金方向分歧','note':f'近3日净额 {net:+.1f} 亿；强度对照前20日'}
    b=copy.deepcopy(data.get('breadth',{})); fresh=False;confirmed=False
    try:
        stamp=datetime.fromisoformat(b['stamp']); age=(now-stamp).total_seconds()
        confirmed=stamp.strftime('%Y%m%d')==end and stamp.strftime('%H:%M')>='15:00' and age>=-30
        fresh=confirmed or (stamp.date()==now.date() and is_trading_day(now) and -30<=age<=300)
    except (ValueError,KeyError,TypeError):pass
    total=sum(b.get(k,0) for k in ['up','down','flat'])
    b.update(ready=fresh and total>0,confirmed=confirmed,total=total)
    b['sign']=1 if b['ready'] and b.get('up',0)/total>=.65 else -1 if b['ready'] and b.get('down',0)/total>=.65 else 0
    b['direction']=1 if b['ready'] and b.get('up',0)/total>=.60 else -1 if b['ready'] and b.get('down',0)/total>=.60 else 0
    b['label']='上涨扩散' if b['sign']==1 else '下跌扩散' if b['sign']==-1 else '上涨占优' if b['direction']==1 else '下跌占优' if b['direction']==-1 else '涨跌分歧'
    idx=index_signal(data.get('indexes',{}),end)
    if data.get('index_day') and data['index_day']<end:
        idx={'ready':False,'sign':0,'label':'指数日线待更新','note':'等待本期收盘日线同步'}
    ready=money['ready'] and b['ready'] and idx['ready']; signs=[money['sign'],b['sign'],idx['sign']]
    up=signs.count(1); down=signs.count(-1); title='数据待确认'; tone='yellow'; count=max(up,down)
    if ready:
        if down==3:title='下跌风险共振' if confirmed else '下跌风险共振 · 盘中观察';tone='green'
        elif up==3:title='启动条件共振' if confirmed else '启动条件共振 · 盘中观察';tone='red'
        elif down>=2 or idx['sign']==-1:title='风险升温'
        elif money.get('direction')==1 and b['direction']==1:
            title='反弹启动观察' if idx.get('repair') else '市场修复｜反弹观察';tone='red'
            if not confirmed:title+=' · 盘中观察'
        elif up>=2 or (money['sign']==1 and w20['net'] is not None and w20['net']<0):title='资金回流观察'
        else:title='方向不明'
    improving=sum((money.get('direction')==1,b['direction']==1,idx.get('repair',False) or idx['sign']==1))
    return {'title':title,'tone':tone,'count':count,'improving':improving,'ready':ready,'confirmed':ready and confirmed,'money':money,'breadth':b,'index':idx,'windows':[w7,w20],
            'asof':end,'source':SOURCE,'last_attempt':data.get('last_attempt',''),'errors':data.get('errors',[]),'events':data.get('events',[])[:8]}

def fetch_index_close(symbol):
    """Independent daily endpoint; never promote an intraday quote to a close."""
    secid = '1.000001' if symbol == 'sh000001' else '0.399001'
    params={'secid':secid,'klt':101,'fqt':0,'beg':'0','end':'20500101','lmt':80,
            'fields1':'f1,f2,f3,f4,f5,f6','fields2':'f51,f52,f53,f54,f55,f56'}
    payload=request('https://push2his.eastmoney.com/api/qt/stock/kline/get?'+urlencode(params))
    rows=[]
    for line in (payload.get('data') or {}).get('klines',[]):
        try:
            f=line.split(','); day=datetime.strptime(f[0],'%Y-%m-%d').strftime('%Y%m%d')
            values=[number(v) for v in f[1:6]]
            if len(values)!=5 or min(values[:4])<=0: continue
            rows.append([day,*values])
        except (ValueError,TypeError):continue
    return rows


def display_state(data,now=None):
    now=now or now_cn()
    current=evaluate(data,now)
    current['display_mode']='close' if current['confirmed'] else 'live'
    current['display_note']='收盘数据已确认' if current['confirmed'] else ''
    # During the trading session, old conclusions must not masquerade as current alerts.
    after_close=not is_trading_day(now) or now.strftime('%H:%M')>='15:00' or now.strftime('%H:%M')<'09:25'
    if not current['ready'] and after_close:
        saved=data.get('last_close')
        if saved and saved.get('confirmed') and saved.get('asof','')<=current['asof']:
            result=copy.deepcopy(saved)
            result.update(display_mode='saved_close', display_note='当前收盘数据同步中；展示最近完整收盘结果 '+saved['asof'],
                          last_attempt=current['last_attempt'],errors=current['errors'],events=current['events'])
            return result
        current['display_mode']='closing_pending'
        current['display_note']='收盘数据同步中；已取得的数据继续展示，缺失项后台补齐'
        current['title']='收盘数据同步中'
        # Expose the latest genuine index close, without allowing it to vote on today's signal.
        dates=[str(v[-1][0])[:10].replace('-','') for v in data.get('indexes',{}).values() if v]
        if dates:
            day=min(min(dates),current['asof']); ref=index_signal(data.get('indexes',{}),day)
            if ref['ready'] and not current['index']['ready']:
                current['index']=dict(current['index'], label=ref['label']+'（最近收盘）',note=day+'：'+ref['note']+'；本期日线同步中')
    return current


def snapshot():
    with LOCK: data=copy.deepcopy(STATE)
    result=display_state(data)
    import display_last_good
    return display_last_good.preserve('market-warning',result,valid=bool(result.get('ready')))

def refresh():
    with LOCK:data=copy.deepcopy(STATE)
    now=now_cn(); errors=[]
    try:
        data['flow']=fetch_flow(); data['flow_checked']=now.isoformat(timespec='seconds')
    except Exception as e:errors.append('资金源暂不可用（'+type(e).__name__+'）')
    try:data['breadth']=fetch_breadth()
    except Exception as e:errors.append('涨跌分布暂不可用（'+type(e).__name__+'）')
    end=expected_bar_date(now)
    if data.get('index_day')!=end:
        from indices import _fetch_history
        histories={}
        for symbol in ['sh000001','sz399001']:
            histories[symbol]=_fetch_history(symbol)
        if not index_signal(histories,end)['ready']:
            for symbol in ['sh000001','sz399001']:
                try:
                    fallback=fetch_index_close(symbol)
                    merged={str(r[0])[:10].replace('-',''):r for r in histories.get(symbol,[])}
                    merged.update({str(r[0])[:10].replace('-',''):r for r in fallback})
                    histories[symbol]=[merged[d] for d in sorted(merged)]
                except Exception:pass
        if index_signal(histories,end)['ready']:
            data['indexes']=histories;data['index_day']=end
        else:errors.append('指数历史未齐')
    data.update(version=1,last_attempt=now.isoformat(timespec='seconds'),errors=errors)
    state=evaluate(data,now)
    if state['confirmed']:
        saved=copy.deepcopy(state);saved.pop('events',None)
        data['last_close']=saved
    state=display_state(data,now); previous=data.get('last_state')
    label=state['title']; events=data.get('events',[])
    if previous!=label:
        events.insert(0,{'time':now.strftime('%Y-%m-%d %H:%M'),'label':label,'tone':state['tone']})
    data['events']=events[:40];data['last_state']=label
    with LOCK:
        STATE.clear();STATE.update(data)
        PATH.parent.mkdir(exist_ok=True);temp=PATH.with_suffix('.tmp');temp.write_text(json.dumps(data,ensure_ascii=False),'utf-8');temp.replace(PATH)

def start_background():
    global STARTED
    with LOCK:
        if STARTED:return
        STARTED=True;STATE.update(read())
    def work():
        while True:
            try:refresh()
            except Exception:pass
            # Slow polling isolates unreliable data sources from HTTP rendering.
            threading.Event().wait(300)
    threading.Thread(target=work,name='market-warning',daemon=True).start()
