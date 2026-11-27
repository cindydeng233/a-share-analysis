"""Nonblocking per-candidate capital snapshots; shared board semantics."""
import copy,json,threading,time
from dataclasses import asdict
from datetime import datetime,timedelta
from html import escape
import capital_flow_board as board
from capital_rank import CapitalFlow,read_sustained_capital_cache
from capital_flow_view import state
FILE=board.ROOT/'opportunity_capital.json'
_lock=threading.Lock()
_busy=False
_last=0

def read():
    try:return {k:CapitalFlow(**v) for k,v in json.loads(FILE.read_text(encoding='utf8')).items()}
    except (OSError,ValueError,TypeError):return {}

def refresh(picks):
    saved=read();expected=board.days(datetime.now())
    for flow in ('inflow','outflow'):
        for row in read_sustained_capital_cache(flow):
            if row.flow_version==2 and row.code not in saved:saved[row.code]=copy.deepcopy(row)
    shared={p.code:p for flow in ('inflow','outflow') for p in read_sustained_capital_cache(flow) if p.flow_version==2 and p.history_dates==','.join(expected) and not p.history_note}
    for p in picks:
        code=p['code'];existing=shared.get(code)
        if existing and existing.flow_version==2 and existing.history_dates==','.join(expected):
            saved[code]=copy.deepcopy(existing);continue
        old=saved.get(code)
        if old and old.history_dates==','.join(expected) and not old.history_note:continue
        result,source=board.history(code,expected,'all')
        dates=expected
        if result is None:
            if old:
                old.history_note='历史数据未齐，保留旧快照'
                continue
            dates=board.days(datetime.now().replace(hour=9,minute=0))
            if dates!=expected:result,source=board.history(code,dates,'all')
            if result is None:
                saved[code]=CapitalFlow(0,code,p.get('name',''),0,0,0,0,0,'')
                continue
        saved[code]=CapitalFlow(0,code,p.get('name',''),0,0,result['net'],0,0,'',result['days'],history_dates=','.join(dates),history_source=source,flow_version=2)
        if old:
            saved[code].current_net=old.current_net;saved[code].current_ratio=old.current_ratio;saved[code].current_at=old.current_at
    # Board members retain exactly the same overlay as the main board.
    targets=[saved[p['code']] for p in picks if p['code'] in saved and p['code'] not in shared]
    board.overlay(targets)
    temp=FILE.with_suffix('.tmp');temp.write_text(json.dumps({k:asdict(v) for k,v in saved.items()},ensure_ascii=False),encoding='utf8');temp.replace(FILE)

def snapshots(picks):
    global _busy,_last
    with _lock:
        saved=read()
        due=time.time()-_last>=900 or any(p['code'] not in saved for p in picks)
        if not _busy and due and time.time()-_last>=60:
            _busy=True;_last=time.time()
            def work():
                global _busy
                try:refresh(picks)
                except Exception as exc:print('opportunity-capital',type(exc).__name__)
                finally:
                    with _lock:_busy=False
            threading.Thread(target=work,daemon=True,name='opportunity-capital').start()
    for flow in ('inflow','outflow'):
        for p in read_sustained_capital_cache(flow):
            if p.flow_version==2 and (p.code not in saved or (not p.history_note and p.history_dates>=saved[p.code].history_dates)):saved[p.code]=p
    return saved

def cell(p):
    if not p:return "<td class='pick-capital'><b class='status-neutral'>资金待更新</b></td>"
    label,tone=state(p)
    if label=='流入延续':label='持续流入' if p.sustained_days>=2 else '当日流入'
    if label=='流出延续' and p.sustained_days<2:label='当日流出'
    def amount(v):return f'{v/1e8:+.2f}亿' if abs(v)>=1e8 else f'{v/1e4:+.0f}万'
    net=amount(p.main_net_inflow) if p.flow_version==2 else '待更新'
    direction='流入' if p.main_net_inflow>=0 else '流出'
    current=amount(p.current_net) if p.current_net is not None else '待更新'
    current_tone='up' if (p.current_net or 0)>0 else 'down' if (p.current_net or 0)<0 else 'status-neutral'
    tip=escape(f'历史日期：{p.history_dates}；来源：{p.history_source}；{p.history_note}。资金仅作辅助，不改变原有买卖条件。')
    ratio=f' · {p.current_ratio:+.2f}%' if p.current_ratio is not None else ''
    stamp=p.current_at or '暂无当日快照'
    count=f'{direction} {p.sustained_days}/3日' if p.flow_version==2 else '历史待核验'
    end=p.history_dates.split(',')[-1]
    end=f'截至{end[4:6]}-{end[6:8]}' if len(end)==8 else ''
    return f"<td class='pick-capital' title='{tip}'><b class='{tone}'>{label}</b><small>近3日 {net}</small><small>{count} {end}</small><small class='{current_tone}'>快照 {current}{ratio}</small><small>{escape(stamp)}</small></td>"
