"""Date-bounded third-party regulatory watchlist; not a complete exchange feed."""
import json,threading,os,tempfile
from pathlib import Path
from datetime import datetime,timezone,timedelta
import requests
FILE=Path(__file__).resolve().parent/'data/regulatory_watch.json'
URL='https://mobappconfig.securities.eastmoney.com/emcfg/stock_monitor.json'

def today():return datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d')
def read():
    try:return json.loads(FILE.read_text(encoding='utf8'))
    except (OSError,ValueError):return {}
def active(state=None,day=None):
    state=read() if state is None else state;day=day or today()
    return {x['code']:x for x in state.get('items',[]) if x['start']<=day<=x['end']}
def fresh(state):return state.get('checked_day')==today()
def eligible(items):
    state=read()
    if not fresh(state):return []
    blocked=active(state)
    return [p for p in items if p['code'] not in blocked]
def refresh():
    response=requests.get(URL,headers={'User-Agent':'Mozilla/5.0','Referer':'https://vipmoney.eastmoney.com/'},timeout=15)
    response.raise_for_status();rows=response.json()
    if not isinstance(rows,list):raise ValueError('监管名单格式异常')
    items=[]
    for x in rows:
        start=datetime.strptime(x['VALIDATESTARTDATE'][:10],'%Y-%m-%d').strftime('%Y-%m-%d')
        end=datetime.strptime(x['VALIDATEENDDATE'][:10],'%Y-%m-%d').strftime('%Y-%m-%d')
        code=str(x['STKCODE'])
        if len(code)!=6 or not code.isdigit() or start>end:raise ValueError('监管记录无效')
        items.append(dict(code=code,name=x.get('STKNAME',code),start=start,end=end))
    state=dict(checked_day=today(),updated_at=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds'),source=URL,items=items)
    FILE.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile('w',dir=FILE.parent,encoding='utf8',delete=False) as f:json.dump(state,f,ensure_ascii=False);name=f.name
    os.replace(name,FILE);return state
def start():
    def work():
        while True:
            try:refresh()
            except Exception as exc:print('regulatory watch',str(exc))
            threading.Event().wait(900)
    threading.Thread(target=work,daemon=True,name='regulatory-watch').start()
