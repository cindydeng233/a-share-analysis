"""Single-session signed capital ranking, independently refreshed."""
import json,os,re,threading,time
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from urllib.parse import urlencode
from html import escape
from capital_flow_board import get,number

FILE=Path(__file__).resolve().parent/'data/capital_daily_board.json'
_started=False

def read():
 try:return json.loads(FILE.read_text(encoding='utf8'))
 except (OSError,ValueError):return {}

def parse(raw,side):
 rows=[]
 for x in raw:
  code=str(x.get('f12',''));net=number(x.get('f62'));epoch=number(x.get('f124'))
  if not code.startswith(('000','001','002','003','600','601','603','605')) or net is None or not epoch:continue
  if (net<=0 if side=='inflow' else net>=0):continue
  stamp=datetime.fromtimestamp(epoch,ZoneInfo('Asia/Shanghai')).strftime('%Y-%m-%d %H:%M:%S')
  rows.append(dict(code=code,name=str(x.get('f14','')),net=net,ratio=number(x.get('f184')),price=number(x.get('f2')),change=number(x.get('f3')),stamp=stamp))
 if not rows:return []
 newest=max(p['stamp'][:10] for p in rows)
 return sorted((p for p in rows if p['stamp'][:10]==newest),key=lambda p:(-abs(p['net']),p['code']))[:10]

def refresh():
 s=read()
 for side in ('inflow','outflow'):
  params=dict(pn=1,pz=100,po=1 if side=='inflow' else 0,np=1,fltt=2,invt=2,fid='f62',fs='m:0+t:6,m:0+t:80,m:1+t:2',fields='f12,f14,f2,f3,f62,f184,f124')
  try:
   node=get('https://push2.eastmoney.com/api/qt/clist/get?'+urlencode(params))
   raw=(node.get('data') or {}).get('diff')
   if raw is None:raise ValueError('missing daily ranking')
   rows=parse(list(raw.values()) if isinstance(raw,dict) else raw,side)
   if raw and not rows:raise ValueError('no valid dated rows')
   s[side]=dict(items=rows,error='',checked_at=datetime.now().isoformat(timespec='seconds'))
  except Exception as exc:
   s.setdefault(side,dict(items=[]))['error']='接口待恢复：'+type(exc).__name__
 FILE.parent.mkdir(parents=True,exist_ok=True)
 temp=FILE.with_suffix('.tmp');temp.write_text(json.dumps(s,ensure_ascii=False),encoding='utf8');os.replace(temp,FILE)

def render():
 s=read();today=datetime.now().strftime('%Y-%m-%d')
 out=["<div id='capital-flow' class='card signed-flow section-anchor'><h2>主力资金 · 当日净流入与净流出</h2><details><summary>统计口径与数据时间</summary><p>按单个交易日主力净额排序，沪深主板各最多10只；不要求连续流入或近3日累计。盘中约60秒请求更新，收盘保留最近快照。时间为数据源行情时间，旧日期或接口异常明确标注。主力资金为供应商估算，不等于买卖信号。</p></details><div class='capital-panels'>"]
 for side,title in [('inflow','当日净流入'),('outflow','当日净流出')]:
  block=s.get(side,{})
  out.append(f"<div><h3>{title} · {len(block.get('items',[]))}只</h3><table class='capital-table'><thead><tr><th>排名</th><th>股票</th><th>最新价 / 涨跌幅</th><th>当日净额</th><th>净额占比</th><th>数据时间</th></tr></thead><tbody>")
  for i,p in enumerate(block.get('items',[]),1):
   color='up' if p['net']>0 else 'down'
   status='历史快照，待更新' if p['stamp'][:10]!=today else '当日快照'
   if block.get('error'):status='更新失败，保留快照'
   fmt=lambda v,suffix='': '—' if v is None else f'{v:+.2f}{suffix}'
   out.append(f"<tr><td>{i}</td><td>{escape(p['code'])}<br>{escape(p['name'])}</td><td>{'—' if p['price'] is None else format(p['price'],'.2f')}<br>{fmt(p['change'],'%')}</td><td class='{color}'>{p['net']/1e8:+.2f}亿</td><td class='{color}'>{fmt(p['ratio'],'%')}</td><td>{escape(p['stamp'])}<br><small>{status}</small></td></tr>")
  if not block.get('items'):out.append('<tr><td colspan="6">当日资金榜待同步，不使用三日榜替代。</td></tr>')
  out.append('</tbody></table></div>')
 out.append('</div></div>')
 return ''.join(out)

def refresh_panel(page):
 pattern=r"<div id=['\"]capital-flow['\"] class=['\"]card signed-flow section-anchor['\"]>.*?</style></div>"
 if re.search(pattern,page,re.S):page=re.sub(pattern,lambda _:render(),page,count=1,flags=re.S)
 else:
  start=page.find("<div id='capital-flow' class='card signed-flow section-anchor'>")
  if start>=0:
   # New markup has two tables and ends with panels/card closing divs.
   end=page.find('</tbody></table></div></div></div>',start)
   if end>=0:page=page[:start]+render()+page[end+len('</tbody></table></div></div></div>'):]
 return page.replace('主力资金持续流向</a>','主力资金当日流向</a>')

def start_background():
 global _started
 if _started:return
 _started=True
 def work():
  while True:
   try:refresh()
   except Exception as exc:print('capital-daily',type(exc).__name__)
   time.sleep(60)
 threading.Thread(target=work,name='capital-daily',daemon=True).start()
