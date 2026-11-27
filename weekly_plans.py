"""Persistent weekly opportunities; acknowledgements never place orders."""
import json
import math
import uuid
from datetime import datetime, timedelta
import strategy_store as store


def proposal(signal, now):
    f=signal.get('strategy_features') or {}
    structure=f.get('pullback_structure') or {}
    from strategy_engine import expected_bar_date
    if f.get('bar_date') != expected_bar_date(now) or structure.get('version') != 4:
        return None
    price=float(structure.get('price',0) or 0)
    stop=float(f.get('stop',0) or 0)
    source=structure.get('source')
    asof=str(structure.get('anchor_date','')).replace('-','')
    try:
        stamp=datetime.strptime(asof,'%Y%m%d')
    except ValueError:
        return None
    if source not in ('前平台','抬高低点','确认前低') or not math.isfinite(price) or price<=stop or stamp>now:
        return None
    week=(now-timedelta(days=now.weekday())).strftime('%Y-%m-%d')
    return dict(id=uuid.uuid4().hex,week=week,asof=asof,source=source,add=round(price,2),
                stop=stop,state='active',notified=False,formula_version=3)


def table(db):
    db.execute('CREATE TABLE IF NOT EXISTS weekly_opportunities (code TEXT PRIMARY KEY, payload TEXT)')


def get_plan(code, signal, now, holding=False):
    proposed=proposal(signal,now)
    with store.connect() as db:
        table(db)
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT payload FROM weekly_opportunities WHERE code=?',(code,)).fetchone()
        old=json.loads(row[0]) if row else None
        if not proposed:
            # Do not expose the obsolete weekly close as a structural support.
            if old and old.get('formula_version') == 3:
                return dict(old, unavailable=True)
            return None
        if old:
            if old.get('formula_version') != 3:
                proposed.update(state=old['state'],notified=old.get('notified',False),
                                stop=max(proposed['stop'],old.get('stop',0)))
            else:
                if proposed['asof']<=old['asof']:
                    return old
                # A new calendar week cannot renew a signal or lower its reference.
                if proposed['add'] < old['add']:
                    return dict(old, unavailable=True)
                f=signal.get('strategy_features') or {}
                if f.get('trend') not in ('上升','整理','修复') or (old['state']!='active' and not f.get('rising')):
                    return old
                if holding:
                    proposed['stop']=max(proposed['stop'],old.get('stop',0))
        db.execute('INSERT OR REPLACE INTO weekly_opportunities VALUES (?,?)',(code,json.dumps(proposed,ensure_ascii=False)))
        return proposed


def transition(code, plan_id, event):
    if event not in ('cancelled','notified'):
        raise ValueError('未知计划操作')
    with store.connect() as db:
        table(db)
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT payload FROM weekly_opportunities WHERE code=?',(code,)).fetchone()
        p=json.loads(row[0]) if row else None
        if not p or p['id']!=plan_id:
            raise ValueError('计划已更新，请刷新页面')
        before=dict(p)
        if event=='notified':
            p['notified']=True
        elif event=='cancelled':
            if p['state']=='active': p['state']='cancelled'
        if before!=p:
            db.execute('UPDATE weekly_opportunities SET payload=? WHERE code=?',(json.dumps(p,ensure_ascii=False),code))
            db.execute('INSERT INTO events(time,code,category,state,payload) VALUES (?,?,?,?,?)',
                       (datetime.now().isoformat(timespec='seconds'),code,'周线回踩计划',event,json.dumps(p,ensure_ascii=False)))
        return p
