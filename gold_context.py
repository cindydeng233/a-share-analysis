"""Public-source gold context. Rule interpretation, never automated trade advice."""
import copy
import csv
import io
import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import escape, unescape
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.parse import urlparse

TZ=timezone(timedelta(hours=8))
FILE=Path(__file__).resolve().parent/'data/gold_context.json'
SOURCES={
 'fed':('美联储政策公告','https://www.federalreserve.gov/feeds/press_monetary.xml'),
 'speech':('美联储讲话','https://www.federalreserve.gov/feeds/speeches.xml'),
 'bls':('美国劳工统计局','https://www.bls.gov/feed/bls_latest.rss'),
 'world':('CNBC国际财经','https://www.cnbc.com/id/100003114/device/rss/rss.html'),
 'real':('FRED 10年期实际利率','https://fred.stlouisfed.org/graph/fredgraph.csv?id=DFII10&cosd='+ (datetime.now(TZ)-timedelta(days=45)).strftime('%Y-%m-%d'))}
_lock=threading.Lock()
_state={}
_started=False

def now():return datetime.now(TZ)
def stale_source(source,at):
 try:return bool(source.get('error')) or (at-datetime.fromisoformat(source['updated_at'])).total_seconds()>3600
 except (KeyError,ValueError,TypeError):return True
def clean(s):return re.sub(r'\s+',' ',unescape(re.sub('<[^>]+>',' ',s or ''))).strip()
def fetch(url):
 with urlopen(Request(url,headers={'User-Agent':'Mozilla/5.0'}),timeout=18) as r:
  return r.read(2000000).decode('utf-8-sig',errors='replace')
def parse_feed(text,source,at=None):
 at=at or now();items=[];seen=set()
 for x in ET.fromstring(text).findall('.//item'):
  title=clean(x.findtext('title'));description=clean(x.findtext('description'))
  link=x.findtext('link') or ''
  try:
   dt=parsedate_to_datetime(x.findtext('pubDate')).astimezone(TZ)
  except (ValueError,TypeError,AttributeError):continue
  if dt>at+timedelta(minutes=5) or dt<at-timedelta(days=30):continue
  if not link.startswith('https://') or title.casefold() in seen:continue
  seen.add(title.casefold())
  items.append(dict(title=title,description=description[:1800],url=link,date=dt.isoformat(),source=source))
 return items[:40]
def interpret(item):
 text=(item['title']+' '+item['description']).lower()
 if item['source']=='fed':
  # Require explicit completed policy action, not forecasts or hypothetical headlines.
  if re.search(r'(?:committee|fomc) (?:decided|voted|has decided) to (?:lower|reduce) the target range',text):
   return '政策偏利好','利率目标下调，方向上降低持金机会成本；缺少市场预期对比，不能判断是否超预期。','up'
  if re.search(r'(?:committee|fomc) (?:decided|voted|has decided) to raise the target range',text):
   return '政策偏利空','利率目标上调，方向上增加持金机会成本；缺少市场预期对比，不能判断是否已被消化。','down'
  return '政策信息待解读','官方公告已收录；摘要未提供可确定的政策动作，不据标题推断利好利空。','neutral'
 if item['source']=='speech':return '官员表态待确认','讲话不等于政策落地；本版不自动推断鹰鸽方向。','neutral'
 if item['source']=='bls':return '经济数据待对比','就业或通胀信息需与预期值、前值对比；当前未接入可靠的一致预期。','neutral'
 if re.search(r'iran|israel|russia|ukraine|ceasefire|war\b|strait|sanction|missile',text):
  return '地缘事件风险','相关国际事件可能影响避险需求，升级、降温及真实性仍需核验；不直接视为黄金利好。','neutral'
 return '宏观消息待确认','需核对公布结果、市场预期与美元及利率反应；不把媒体标题直接当作交易方向。','neutral'

def parse_rates(text):
 rows=[]
 for r in csv.DictReader(io.StringIO(text)):
  try:
   d=r.get('observation_date') or r.get('DATE');v=float(r['DFII10'])
   datetime.strptime(d,'%Y-%m-%d')
   if not (-10<v<30):continue
   rows.append(dict(date=d,value=v))
  except (ValueError,TypeError,KeyError):continue
 if not rows:raise ValueError('No valid actual-yield observations')
 return sorted(rows,key=lambda r:r['date'])[-30:]

def refresh():
 with _lock:s=copy.deepcopy(_state)
 at=now();sources=s.setdefault('sources',{})
 def task(k):
  try:
   raw=fetch(SOURCES[k][1]);data=parse_rates(raw) if k=='real' else parse_feed(raw,k,at)
   if k=='fed':
    for item in data[:3]:
     if 'issues FOMC statement' in item['title'] and urlparse(item['url']).hostname=='www.federalreserve.gov':
      try:
       article=clean(fetch(item['url']))
       decision=re.search(r'(?:The )?(?:Committee|FOMC) (?:decided|voted|has decided) to (?:lower|reduce|raise|maintain)[^.]{10,500}\.',article)
       if decision:item['description']=decision.group(0)
      except Exception:item['description']+=' 正文读取失败，仅保留原始摘要。'
   return k,data,None
  except Exception as e:return k,None,type(e).__name__
 with ThreadPoolExecutor(max_workers=5) as pool:
  for k,data,error in pool.map(task,SOURCES):
   old=sources.setdefault(k,{})
   old['checked_at']=at.isoformat();old['error']=error
   if error is None:old.update(data=data,updated_at=at.isoformat())
 s['checked_at']=at.isoformat();s['rule_version']=1
 with _lock:_state.clear();_state.update(s)
 FILE.parent.mkdir(exist_ok=True)
 tmp=FILE.with_suffix('.tmp');tmp.write_text(json.dumps(s,ensure_ascii=False),encoding='utf8');tmp.replace(FILE)
 # Preserve daily source snapshots so later review does not rewrite previous evidence.
 archive=FILE.parent/'gold_context_history';archive.mkdir(exist_ok=True)
 (archive/(at.strftime('%Y-%m-%d')+'.json')).write_text(json.dumps(s,ensure_ascii=False),encoding='utf8')

def snapshot():
 start()
 with _lock:return copy.deepcopy(_state)

def start():
 global _started
 with _lock:
  if _started:return
  _started=True
  try:_state.update(json.loads(FILE.read_text(encoding='utf8')))
  except (OSError,ValueError):pass
 def run():
  while True:
   try:refresh()
   except Exception:pass
   time.sleep(1800)
 threading.Thread(target=run,name='gold-context',daemon=True).start()

def factors(data,at=None):
 at=at or now();src=data.get('sources',{});groups={}
 for key,source in src.items():
  if key=='real' or stale_source(source,at):continue
  for item in source.get('data',[]):
   try:dt=datetime.fromisoformat(item['date'])
   except (ValueError,KeyError):continue
   if not at-timedelta(hours=48)<=dt<=at:continue
   title=item['title'].lower();label,why,tone=interpret(item)
   if key=='fed' and tone in ('up','down'):
    category='政策';label='美联储降息｜偏利好黄金' if tone=='up' else '美联储加息｜偏利空黄金'
   elif key=='world' and re.search(r'iran|israel|russia|ukraine|ceasefire|war\b|strait|sanction|missile',title):
    category='地缘';label='地缘消息变化｜影响待确认';tone='neutral'
    # Proposals, negation and forecasts cannot establish an actual escalation or ceasefire.
    uncertain=re.search(r'may|might|could|reportedly|suggest|propos|talks|hopes|fear|risk|if |not |no |denies|fails|failed|reject',title)
    if not uncertain:
     if re.search(r'(?:conflict|war|fighting|attacks) (?:escalates|intensifies)|launches (?:missile )?strikes',title):
      label='地缘冲击加大｜避险偏利好';tone='up';why='新闻报道冲突升级，通常增加避险需求；单一来源事件判断，尚非金价上涨确认。'
     elif re.search(r'ceasefire (?:takes effect|begins)|(?:sign|signs|signed) (?:a )?peace (?:deal|agreement)',title):
      label='地缘局势缓和｜避险偏利空';tone='down';why='新闻报道停火生效或和平协议签署，可能减少避险溢价；不代表长期趋势转空。'
   elif key=='world' and re.search(r'gold|inflation|federal reserve|\bfed\b|treasury|dollar|payroll',title):
    category='宏观';label='宏观消息变化｜影响待确认';tone='neutral'
   else:continue
   entry=dict(label=label,tone=tone,date=item['date'],detail=why+'\n'+SOURCES[key][0]+' · '+item['date'][:16].replace('T',' ')+'\n'+item['title']+'\n'+item['url'])
   groups.setdefault(category,[]).append(entry)
 result=[]
 for entries in groups.values():
  entries.sort(key=lambda x:x['date'],reverse=True)
  directions={e['tone'] for e in entries if e['tone']!='neutral'}
  if directions=={'up','down'}:
   result.append(dict(label='消息方向分歧｜影响待确认',tone='neutral',detail='\n\n'.join(e['detail'] for e in entries[:4])))
  else:result.append(entries[0])
 rates=src.get('real',{});rows=[r for r in rates.get('data',[]) if r['date']<=at.strftime('%Y-%m-%d')]
 if len(rows)>=6 and not stale_source(rates,at):
  last=rows[-1];age=(at.date()-datetime.strptime(last['date'],'%Y-%m-%d').date()).days
  delta=last['value']-rows[-6]['value']
  if age<=5 and abs(delta)>=.10:
   result.append(dict(label='实际利率下降｜偏利好黄金' if delta<0 else '实际利率上升｜偏利空黄金',tone='up' if delta<0 else 'down',detail=f"FRED · {last['date']} · {last['value']:.2f}% · 近5个观测间隔 {delta*100:+.0f}基点。±10基点为提醒阈值，不代表预测胜率。"))
 return result[:3]

def render(data=None,at=None):
 s=snapshot() if data is None else data;at=at or now();rows=factors(s,at)
 esc=lambda v:escape(str(v),quote=True)
 status=[]
 for key,(name,_) in SOURCES.items():
  source=s.get('sources',{}).get(key,{})
  status.append(name+'：'+('未更新或连接失败' if stale_source(source,at) else '已连接'))
 tip='近48小时消息因素；规则判断不等于买卖指令。'+ '\n'.join(status)+'\n未接入市场一致预期、ETF及央行购金。'
 parts=[f"<div style='border-top:1px solid #e5e7eb;margin-top:12px;padding-top:10px;font-size:13px'><b title='{esc(tip)}'>消息影响</b>"]
 if not rows:parts.append(f"<div style='color:#a16207;margin-top:5px' title='{esc(tip)}'>暂无可确认的新影响</div>")
 for row in rows:
  color={'up':'#dc2626','down':'#15803d'}.get(row['tone'],'#a16207')
  parts.append(f"<div style='color:{color};margin-top:5px;line-height:1.5' title='{esc(row['detail'])}'>{esc(row['label'])}</div>")
 parts.append('</div>')
 return ''.join(parts)
