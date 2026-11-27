"""Independent watchlist minute pipeline; no page-render dependency."""
import copy,threading,time
from concurrent.futures import ThreadPoolExecutor,as_completed
from datetime import datetime,timedelta
from types import SimpleNamespace
from pathlib import Path
import os
from quant_core import load_stocks
from live_quotes import fetch_realtime_quotes
from intraday_points import _fetch_bars,_parse_bars,_macd_frame
from intraday_trading import context_from_bars
from trial_signals import minute_evidence,trading
import intraday_volume_action as action
from intraday_trading import display_priority
_lock=threading.Lock()
_started=False
_state={}
_health={}

def fetch_signal(code):
 now=datetime.now();frames={}
 for interval in ('m5','m15'):
  try:
   raw=_fetch_bars(code,interval)
   if not raw:raise ValueError('Empty minute data')
  except Exception:
   if interval=='m5':raise
   frames[interval]={'available':False}
   continue
  cutoff=(now-timedelta(minutes=1)).strftime('%Y%m%d%H%M')
  bars=[b for b in _parse_bars(raw) if b[0][:12]<=cutoff]
  frame=_macd_frame(bars)
  if interval=='m5':
   frame['trade_context']=context_from_bars(bars,now)
   frame['entry_evidence']=minute_evidence(raw,now,5)
  frames[interval]=frame
 return {'minute_resonance':{'minute_resonance':frames}}

def refresh():
 path=Path(os.environ.get('QUANT_DATA_FILE',Path(__file__).resolve().parent/'data/stocks.csv'))
 codes=list(dict.fromkeys(s.code for s in load_stocks(path)))
 quotes=fetch_realtime_quotes(codes)
 with _lock:
  _health.update(started_at=datetime.now().isoformat(timespec='seconds'),total=len(codes),quotes=len(quotes),completed=0,failures=0)
  for c in list(_state):
   if c not in codes:del _state[c]
 with ThreadPoolExecutor(max_workers=8) as pool:
  futures={pool.submit(fetch_signal,c):c for c in codes}
  for future in as_completed(futures):
   code=futures[future]
   try:
    signal=future.result()
    value=dict(signal=signal,quote=quotes.get(code,{}),fetched_at=datetime.now().isoformat(timespec='seconds'),error='')
   except Exception as exc:
    value=dict(error=type(exc).__name__)
   with _lock:
    if value.get('error'):
     _health['failures']+=1
     _state.setdefault(code,{})['error']=value['error']
    else:_state[code]=value
    _health['completed']+=1
 with _lock:_health['finished_at']=datetime.now().isoformat(timespec='seconds')

def start():
 global _started
 with _lock:
  if _started:return
  _started=True
 def run():
  while True:
   if trading(datetime.now()):
    try:refresh()
    except Exception as exc:
     with _lock:_health['error']=type(exc).__name__
   time.sleep(15)
 threading.Thread(target=run,name='watch-live',daemon=True).start()

def snapshot():
 start()
 with _lock:state=copy.deepcopy(_state);health=dict(_health)
 now=datetime.now();rows={}
 holdings={s.code:s.holding for s in load_stocks(Path(os.environ.get('QUANT_DATA_FILE',Path(__file__).resolve().parent/'data/stocks.csv')))}
 try:
  daily=__import__('json').loads((Path(__file__).resolve().parent/'data/intraday_signals_cache.json').read_text(encoding='utf8'))
 except (OSError,ValueError):daily={}
 try:
  saved_actions=__import__('json').loads((Path(__file__).resolve().parent/'data/display_last_good.json').read_text(encoding='utf8'))
 except (OSError,ValueError):saved_actions={}
 for code,data in state.items():
  q=data.get('quote') or {}
  if data.get('error'):
   r=dict(label='分钟数据连接失败',detail='正在重试，暂停旧信号',tone='neutral',confirmed=False,side='',note=data['error'])
  else:
   stock=SimpleNamespace(price=q.get('price',0),updated_at=q.get('updated_at',''))
   r=action.evaluate(stock,data.get('signal',{}),now)
  frame=data.get('signal',{}).get('minute_resonance',{}).get('minute_resonance',{}).get('m5',{})
  rows[code]=dict(html=action.render(r),label=r['label'],tone=r['tone'],priority=display_priority({'volume_action':r}),confirmed=r.get('confirmed',False),quote_time=q.get('updated_at',''),bar_time=frame.get('trade_context',{}).get('stamp',''),fetched_at=data.get('fetched_at',''))
  from strategy_engine import quote_fresh
  from rebound_state import attach, evaluate
  from swing_watch_view import trend_cell
  signal=daily.get(code) or {}
  saved= saved_actions.get('watch:'+code+':True') or saved_actions.get('watch:'+code+':False') or {}
  a=copy.deepcopy(saved.get('value') or {})
  a.update(position_trend=signal.get('position_trend') or {},short_trend=signal.get('ma5_trend') or {},reference_current_price=q.get('price',0),display_cached=False,display_quote_fresh=not data.get('error') and quote_fresh(q.get('updated_at',''),now),rebound_minutes=frame.get('trade_context') or {},volume_action=r)
  from daily_divergence import evaluate as evaluate_divergence
  a['divergence_alert']=evaluate_divergence(SimpleNamespace(price=q.get('price',0),updated_at=q.get('updated_at','')),signal,a,now)
  attach(a,code,now)
  s=evaluate(a,now)
  if s.get('version')==2:
   rows[code]['trend_html']=trend_cell(a)
  rows[code]['priority']=display_priority(a)
  from swing_operation_plan import render as operation_plan
  rows[code]['html']+=operation_plan(a,holdings.get(code,False),now)
 return dict(rows=rows,health=health,checked_at=now.isoformat(timespec='seconds'))

SCRIPT="""<script>(()=>{if(window.watchLiveTimer)return;let busy=false;function syncNames(){document.querySelectorAll('.watch-table tr').forEach(tr=>{const name=tr.querySelector('.stock-cell'),main=tr.querySelector('.stage-summary>b');if(!name||!main)return;const color=main.classList.contains('status-up')?'#dc2626':main.classList.contains('status-down')?'#15803d':'#ca8a04';name.style.setProperty('color',color,'important');name.title='名称颜色跟随波段主状态：'+main.textContent;});}syncNames();async function update(){if(busy)return;busy=true;try{const r=await fetch('/api/watch-live',{cache:'no-store'});if(!r.ok)return;const d=await r.json();document.querySelectorAll('[data-live-operation]').forEach(el=>{const item=d.rows[el.dataset.liveOperation];if(item){el.innerHTML=item.html;const tr=el.closest('tr');const trend=tr&&tr.querySelector('.stage-summary');if(trend&&item.trend_html)trend.outerHTML=item.trend_html;el.title='报价 '+item.quote_time+'；5分钟收线 '+item.bar_time+'；刷新 '+item.fetched_at;}});const groups=new Map();document.querySelectorAll('[data-live-operation]').forEach(el=>{const tr=el.closest('tr'),item=d.rows[el.dataset.liveOperation];if(tr&&item){const parent=tr.parentElement;if(!groups.has(parent))groups.set(parent,[]);groups.get(parent).push({tr,p:item.priority});}});groups.forEach((rows,parent)=>{if(parent.contains(document.activeElement))return;rows.sort((a,b)=>(a.p[0]-b.p[0])||((a.p[1]||0)-(b.p[1]||0)));rows.forEach(x=>parent.appendChild(x.tr));});}catch(e){}finally{syncNames();busy=false;}}window.watchLiveTimer=setInterval(update,10000);update();})();</script>"""
