"""Presentation-only last-good snapshots. Never relax trading/data freshness rules."""
import copy,json,threading,os,tempfile
from pathlib import Path
from datetime import datetime,timedelta
import strategy_engine as engine
FILE=Path(__file__).resolve().parent/'data/display_last_good.json'
_lock=threading.RLock()
_state=None

def closed(now):
    return not engine.is_trading_day(now) or now.strftime('%H:%M')>='15:00' or now.strftime('%H:%M')<'09:25'

def missing(value):
    if not isinstance(value,dict):return False
    text=' '.join(str(value.get(k,'')) for k in ('status','label','stage','title'))
    return any(x in text for x in ('数据待','数据不足','日线待更新','报价待更新','收盘数据同步','非交易时段'))

def preserve(key,value,now=None,valid=None):
    global _state
    now=now or datetime.now()
    value=copy.deepcopy(value)
    good=bool(value) and not missing(value) if valid is None else valid
    with _lock:
        if _state is None:
            try:_state=json.loads(FILE.read_text(encoding='utf8'))
            except (OSError,ValueError):_state={}
        saved=_state.get(key)
        if good:
            if value.get('display_cached'):return value
            if not saved or saved['value']!=value:
                _state[key]={'asof':value.get('checked_at') or now.isoformat(timespec='seconds'),'value':value}
                FILE.parent.mkdir(parents=True,exist_ok=True)
                with tempfile.NamedTemporaryFile('w',dir=FILE.parent,encoding='utf8',delete=False) as f:
                    f.write(json.dumps(_state,ensure_ascii=False));temp=f.name
                try:
                    os.replace(temp,FILE)
                except OSError:
                    # Cache persistence must never abort the dashboard response.
                    try:os.unlink(temp)
                    except OSError:pass
            return value
        if closed(now) and saved:
            result=copy.deepcopy(saved['value'])
            result.update(display_cached=True,display_asof=saved['asof'],display_note='休市保留最近有效结果 · '+saved['asof'],current_data_issue=value.get('reason') or value.get('note') or value.get('status'))
            if 'actionable' in result:result['actionable']=False
            for field in ('note','reason'):
                if field in result:result[field]=str(result[field])+'；'+result['display_note']
            return result
    return value
