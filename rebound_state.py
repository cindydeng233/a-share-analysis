"""Current rebound lifecycle overlay; costs never enter the decision."""
import copy,json,threading
from pathlib import Path
from datetime import datetime
from strategy_engine import expected_bar_date
from trial_signals import SLOTS5
from intraday_trading import latest_slot
_LOCK=threading.Lock()
FILE=Path(__file__).resolve().parent/'data/rebound_exits.json'

def evaluate(action,now=None):
 now=now or datetime.now()
 s=copy.deepcopy((action.get('position_trend') or {}).get('stages') or {})
 if not s.get('available') or s.get('version')!=2:return s
 if s.get('asof')!=expected_bar_date(now):
  s.update(stage='波段数据待更新',tone='neutral',operation='等待最新日线',exit_level=0)
  return s
 launch=s.get('launch')
 if not launch:return s
 if action.get('rebound_exit'):
  event=action['rebound_exit']
  day=str(event.get('stamp',''))[:8]
  if s.get('lifecycle_revision',0)>=3 and day and day<now.strftime('%Y%m%d') and s['asof']>=day:
   s.update(last_exit=dict(launch,exit_date=day,reason=event['reason']),launch=None,
            stage=s['observation_stage'],tone=s['observation_tone'],operation='等待新一轮确认',exit_level=0,reason=s.get('observation_reason',''))
   return s
  s.update(stage='反弹结束',tone='down',operation='清仓提醒',exit_level=3,reason=action['rebound_exit']['reason'])
  return s
 price=action.get('reference_current_price') or 0
 fresh=action.get('display_quote_fresh') and not action.get('display_cached')
 if fresh:
  context=action.get('rebound_minutes') or {};bars=context.get('recent_bars') or []
  expected=latest_slot(now,SLOTS5);today=now.strftime('%Y%m%d')
  eligible=[b for b in bars if b[0][:8]==today and b[0][:8]>launch['protect_known']]
  # A missing or delayed bar cannot produce an executable exit confirmation.
  if eligible and eligible[-1][0][:12]==expected:
   last=eligible[-1];stop=launch['protect'];slots=[today+t for t in SLOTS5]
   consecutive=len(eligible)>=2 and expected in slots and slots.index(expected)>0 and eligible[-2][0][:12]==slots[slots.index(expected)-1]
   two=consecutive and eligible[-2][2]<stop and last[2]<=stop*.997
   one=last[2]<=stop*.985
   if two or one:
    s.update(stage='反弹结束',tone='down',operation='清仓提醒',exit_level=3,reason='5分钟有效跌破保护位',exit_stamp=last[0])
    return s
  if s.get('exit_level',0)<2 and price<launch['protect']:
   s.update(stage='保护位受考验',tone='neutral',operation='减仓观察',exit_level=1,reason='盘中跌破保护位，等待有效跌破确认')
  elif s.get('exit_level',0)<2 and price<launch['price']:
   s.update(stage='启动后回落',tone='neutral',operation='减仓观察',exit_level=1,reason='盘中跌回原突破位下方')
 if (action.get('divergence_alert') or {}).get('side')=='sell' and s.get('exit_level',0)<1:
  s.update(stage='反弹动能减弱',tone='neutral',operation='减仓观察',exit_level=1,reason='日线顶背离确认')
 return s

def attach(action,code,now=None):
 """Persist only confirmed exit events, keyed to this exact rebound launch."""
 s=(action.get('position_trend') or {}).get('stages') or {};launch=s.get('launch')
 if not launch:return
 key=code+':'+launch['date']
 with _LOCK:
  try:saved=json.loads(FILE.read_text(encoding='utf8'))
  except (OSError,ValueError):saved={}
  if key in saved:action['rebound_exit']=saved[key]
  state=evaluate(action,now)
  if state.get('exit_level')==3 and key not in saved:
   saved[key]={'reason':state['reason'],'stamp':state.get('exit_stamp',s.get('asof'))}
   tmp=FILE.with_suffix('.tmp');tmp.write_text(json.dumps(saved,ensure_ascii=False),encoding='utf8');tmp.replace(FILE)
   action['rebound_exit']=saved[key]
