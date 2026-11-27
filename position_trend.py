"""Monthly-horizon position trend from completed daily MA20, not weekly stages."""
from datetime import datetime
from strategy_engine import closed_rows,expected_bar_date
VERSION=1

def calculate(rows,now=None):
    bars=closed_rows(rows,now)
    if len(bars)<25:return dict(version=VERSION,available=False)
    c=[b[2] for b in bars];ma=sum(c[-20:])/20;prior=sum(c[-25:-5])/20
    slope=1 if ma>prior+1e-9 else -1 if ma<prior-1e-9 else 0
    below=0
    for i in range(len(c)-1,18,-1):
        if c[i]<sum(c[i-19:i+1])/20-1e-9:below+=1
        else:break
    if c[-1]>ma+1e-9 and slope>0:key,label,tone='holding','趋势仍在','up'
    elif below>=3 and slope<0:key,label,tone='weak','转弱预警','down'
    elif below in (1,2) and slope>0:key,label,tone='pullback','回踩观察','neutral'
    elif c[-1]>ma+1e-9 and slope<0:key,label,tone='repair','修复观察','neutral'
    else:key,label,tone='uncertain','方向待确认','neutral'
    from swing_stages import calculate as stages
    return dict(version=VERSION,available=True,asof=bars[-1][0],state=key,label=label,tone=tone,ma20=ma,ma20_prior=prior,slope=slope,below_days=below,close=c[-1],ma60=sum(c[-60:])/60 if len(c)>=60 else 0,stages=stages(bars,now))

def current(signal,now=None):
    r=dict(signal.get('position_trend') or {})
    if r.get('version')!=VERSION or not r.get('available') or r.get('asof')!=expected_bar_date(now):
        return dict(available=False,state='unavailable',label='数据待确认',tone='neutral',ma20=0)
    return r

def entry_allowed(signal,now=None):
    return current(signal,now).get('state')=='holding'
