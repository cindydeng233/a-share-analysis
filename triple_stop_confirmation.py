"""Confirmed five-minute stop breaches; timestamps are bar end times."""
from datetime import datetime,timedelta
import math

def confirm(rows,stop,now,created_at='',buy_day=''):
    valid={}
    try:created=datetime.fromisoformat(created_at)
    except (TypeError,ValueError):created=None
    for row in rows or []:
        try:
            stamp=''.join(c for c in str(row[0]) if c.isdigit())[:12]
            dt=datetime.strptime(stamp,'%Y%m%d%H%M')
            o,c,h,l,v=map(float,row[1:6])
            if not all(math.isfinite(x) for x in (o,c,h,l,v)) or min(o,c,h,l)<=0 or v<0 or h<max(o,c,l) or l>min(o,c,h):continue
            if dt.date()!=now.date() or dt>now-timedelta(minutes=1):continue
            if not ('09:35'<=dt.strftime('%H:%M')<='11:30' or '13:05'<=dt.strftime('%H:%M')<='15:00') or dt.minute%5:continue
            # A same-day recording cannot use bars from before the actual recording.
            if buy_day==now.strftime('%Y%m%d') and (not created or dt-timedelta(minutes=5)<created):continue
            valid[dt]=c
        except (ValueError,TypeError,IndexError):continue
    series=sorted(valid.items())
    if not series:return {'available':False}
    # Do not issue new confirmations from a stale intraday feed.
    expected=now
    if now.strftime('%H:%M')>'15:00':expected=now.replace(hour=15,minute=0,second=0)
    elif '11:30'<now.strftime('%H:%M')<'13:05':expected=now.replace(hour=11,minute=30,second=0)
    if (expected-series[-1][0]).total_seconds()>660:return {'available':False}
    for i,(dt,c) in enumerate(series):
        fast=c<=stop*.985+1e-9
        pair=i>0 and (dt-series[i-1][0]).total_seconds()==300 and series[i-1][1]<stop and c<=stop*.997+1e-9
        if fast or pair:
            return dict(available=True,confirmed=True,closed_series=[(t.isoformat(),v) for t,v in series],exit_date=dt.strftime('%Y%m%d'),exit_time=dt.strftime('%Y-%m-%d %H:%M'),exit_price=c,exit_stop=stop,exit_kind='快速破位' if fast else '有效跌破止损价',reason=('单根5分钟收盘跌破至少1.5%' if fast else '连续两根5分钟收盘跌破，第二根至少低于0.3%'))
    return dict(available=True,confirmed=False,closed_series=[(t.isoformat(),v) for t,v in series],recovered=series[-1][1]>=stop and any(c<stop for _,c in series),last_time=series[-1][0].strftime('%H:%M'))


def repair(evidence,stop,price,fresh,exit_time):
    """Current repair is separate from the durable historical stop event."""
    if not fresh or not evidence.get('available'):return '修复数据待更新'
    if price<stop:return '保护位仍失守｜退出风险延续'
    try:cutoff=datetime.fromisoformat(exit_time)
    except (TypeError,ValueError):return '保护位已收回｜修复待确认'
    rows=[(datetime.fromisoformat(t),c) for t,c in evidence.get('closed_series',[]) if datetime.fromisoformat(t)>cutoff]
    # Three subsequent consecutive closes: reclaimed, held, then exceeded the
    # first reclaim bar's high (supplied independently by the caller).
    if len(rows)>=3:
        tail=rows[-3:]
        high=evidence.get('reclaim_high',0)
        if all(c>=stop for _,c in tail) and all((tail[i][0]-tail[i-1][0]).total_seconds()==300 for i in (1,2)) and high>0 and tail[-1][1]>high and price>high:
            return '破位后修复确认｜重新评估持有'
    return '保护位已收回｜修复待确认'
