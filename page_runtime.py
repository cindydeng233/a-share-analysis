"""Single-flight background HTML rendering; HTTP requests never await data providers."""
import threading,time,re,json,sys,traceback
from pathlib import Path
from datetime import datetime
from html import escape
_lock=threading.Lock()
_page=''
_stamp=''
_error=''
_running=False
_checked=0
FILE=Path(__file__).resolve().parent/'data/page_snapshot.json'

def session_safe(page,stamp,now=None):
 from trial_signals import trading
 now=now or datetime.now()
 if not trading(now):return page
 try:previous=datetime.strptime(stamp,'%Y-%m-%d %H:%M:%S')
 except ValueError:previous=datetime.min
 stale=(now-previous).total_seconds()>180
 pattern=r"(<div class=['\"]operation-compact['\"][^>]*>).*?</div>"
 def replace(m):
  if not stale and '休市参考' not in m.group(0):return m.group(0)
  return ("<div class='operation-compact' title='当前处于交易时段，旧页面信号暂停展示'>"
          "<p class='explanation-head status-neutral'>盘中数据同步中</p>"
          "<p class='explanation-head operation-price status-neutral'>等待本轮更新，非休市</p></div>")
 return re.sub(pattern,replace,page,flags=re.S)

def get(render):
 global _page,_stamp,_running,_checked
 with _lock:
  if not _page:
   try:
    saved=json.loads(FILE.read_text(encoding='utf8'));_page=saved['html'];_stamp=saved['stamp']
   except (OSError,ValueError,KeyError):pass
  if not _running and time.monotonic()-_checked>30:
   _running=True
   threading.Thread(target=_build,args=(render,),daemon=True,name='page-render').start()
  page,stamp,error=_page,_stamp,_error
 if not page:
  return '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta http-equiv="refresh" content="10"><title>量化平台正在同步</title><body style="font:16px Microsoft YaHei;padding:40px"><h2>量化服务已连接</h2><p>后台正在生成首次完整页面，每10秒自动检查。无需重复点击刷新。</p><p>'+escape(error)+'</p></body></html>'
 page=re.sub(r'<meta http-equiv=[\'\"]refresh[\'\"][^>]*>','',page,flags=re.I)
 page=session_safe(page,stamp)
 from bottom_volume_daily_view import refresh_panel
 page=refresh_panel(page)
 import capital_daily_board
 page=capital_daily_board.refresh_panel(page)
 import market_warning,market_warning_view
 market_script=market_warning_view.SCRIPT.replace('__STATE__',json.dumps(market_warning.snapshot(),ensure_ascii=False).replace('<','\\u003c'))
 page=re.sub(r"<script>\s*\(\(\)=>\{const root=document.getElementById\('market-warning'\);.*?</script>",lambda _:market_script,page,count=1,flags=re.S)
 page=re.sub(r'<details><summary>预警依据与数据说明</summary>.*?</details>',lambda _:re.search(r'<details><summary>预警依据与数据说明</summary>.*?</details>',market_warning_view.SHELL,re.S).group(0),page,count=1,flags=re.S)
 # Upgrade saved trend markup using its own source date, never the page save time.
 from swing_watch_view import daily_basis_note
 def update_trend(m):
  block=m.group(0).replace('（收盘快照）','')
  date=re.search(r'日线日期 (\d{8}|\d{4}-\d{2}-\d{2})',block)
  note=escape(daily_basis_note(date.group(1) if date else None),quote=True)
  if '依据' not in block.split('20日线')[0]:
   block=block.replace("title='", "title='"+note+'\n',1)
  return block
 page=re.sub(r"<div class='stage-summary'[^>]*>.*?</div>",update_trend,page,flags=re.S)
 # Attach the live pipeline even to pages persisted before this release.
 def attach_row(m):
  row=m.group(0)
  code=re.search(r"class=['\"]select-stock['\"][^>]*value=['\"](\d{6})",row)
  if code and 'data-live-operation=' not in row:
   row=re.sub(r'<td>(\s*(?:<div class=[\'\"]stock-explanation[\'\"]>\s*)?<div class=[\'\"]operation-compact)',
      lambda x:"<td data-live-operation='"+code.group(1)+"'>"+x.group(1),row,count=1)
  return row
 page=re.sub(r'<tr\b[^>]*>.*?</tr>',attach_row,page,flags=re.S)
 # Add the conditional plan to saved pages too; it must not require an open market.
 try:
  from swing_operation_plan import render as render_operation_plan
  saved_actions=json.loads((FILE.parent/'display_last_good.json').read_text(encoding='utf8'))
  def attach_plan(m):
   block=m.group(0)
   block=re.sub(r"<div class='swing-operation-plan'[^>]*>(?:<div\b[^>]*>.*?</div>)*</div>",'',block,flags=re.S)
   code=m.group(1)
   saved=saved_actions.get('watch:'+code+':True') or saved_actions.get('watch:'+code+':False') or {}
   a=dict(saved.get('value') or {},display_cached=True,display_quote_fresh=False)
   plan=render_operation_plan(a, bool(saved_actions.get('watch:'+code+':True')))
   return block[:-5]+plan+'</td>'
  page=re.sub(r"<td data-live-operation=['\"](\d{6})['\"][^>]*>.*?</td>",attach_plan,page,flags=re.S)
 except (OSError,ValueError):pass
 import watch_live
 from swing_operation_plan import STYLE as operation_plan_style
 page+=operation_plan_style
 page+=watch_live.SCRIPT
 import trade_form_defaults
 page+=trade_form_defaults.SCRIPT
 import wave_focus
 if "id='wave-focus-panel'" not in page:
  page=page.replace("<div id='holdings'",wave_focus.SHELL+"<div id='holdings'",1)
 page+=wave_focus.STYLE+wave_focus.SCRIPT
 banner='<div style="position:sticky;top:0;z-index:20;background:#fff7db;color:#875800;padding:7px 15px;font:13px Microsoft YaHei">页面快照 '+escape(stamp)+' · 后台更新中；操作前核对行情时间'+(' · 更新失败，保留上次页面' if error else '')+'</div>'
 if re.search(r'<body\b',page,re.I):
  page=re.sub(r'(<body\b[^>]*>)',lambda m:m.group(1)+banner,page,count=1,flags=re.I)
 else:
  page=page.replace('</head>','</head>'+banner,1)
 return page.replace('</head>','<meta http-equiv="refresh" content="30"></head>',1)

def _build(render):
 global _page,_stamp,_error,_running,_checked
 ident=threading.get_ident()
 def diagnose():
  frame=sys._current_frames().get(ident)
  if frame:FILE.with_suffix('.trace.txt').write_text(''.join(traceback.format_stack(frame)),encoding='utf8')
 timer=threading.Timer(30,diagnose);timer.daemon=True;timer.start()
 try:
  page=render();stamp=datetime.now().strftime('%Y-%m-%d %H:%M:%S')
  with _lock:_page=page;_stamp=stamp;_error=''
  tmp=FILE.with_suffix('.tmp');tmp.write_text(json.dumps(dict(html=page,stamp=stamp),ensure_ascii=False),encoding='utf8');tmp.replace(FILE)
 except Exception as exc:
  with _lock:_error='页面更新失败：'+type(exc).__name__
 finally:
  timer.cancel()
  with _lock:_running=False;_checked=time.monotonic()
