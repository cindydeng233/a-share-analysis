"""Three completed trading closes versus their own MA5; display-only trend."""
from datetime import datetime
from strategy_engine import closed_rows, expected_bar_date, quote_fresh

VERSION=1

def calculate(rows,now=None):
    bars=closed_rows(rows,now)
    if len(bars)<7:return {'version':VERSION,'available':False}
    closes=[b[2] for b in bars]
    sides=[]
    for i in range(4,len(closes)):
        delta=closes[i]-sum(closes[i-4:i+1])/5
        sides.append(1 if delta>1e-9 else -1 if delta<-1e-9 else 0)
    side=sides[-1];count=0
    for value in reversed(sides):
        if value!=side or side==0:break
        count+=1
    if side==1 and count>=3:
        label='短线转强' if count==3 else '趋势仍在';tone='up';detail=f'连续收盘在线上{count}天'
    elif side==-1 and count>=3:
        label='短线转弱预警';tone='down';detail=f'连续{count}天未收回5日线'
    elif side==1:
        label='修复观察';tone='neutral';detail=f'重新站上{count}/3天'
    elif side==-1:
        label='趋势待确认';tone='neutral';detail=f'5日线下方{count}/3天'
    else:
        label='贴线待确认';tone='neutral';detail='收盘贴线，连续计数重置'
    return dict(version=VERSION,available=True,asof=bars[-1][0],label=label,tone=tone,detail=detail,side=side,count=count,ma5=sum(closes[-5:])/5,last_four=closes[-4:])

def display(stock,signal,now=None):
    now=now or datetime.now();r=dict(signal.get('ma5_trend') or {})
    if not r.get('available') or r.get('version')!=VERSION or r.get('asof')!=expected_bar_date(now):
        return dict(label='数据待确认',tone='neutral',detail='等待最新完整日线',ma5=0,intraday='')
    r['intraday']=''
    if (now.weekday()<5 and '09:30'<=now.strftime('%H:%M')<'15:05' and quote_fresh(stock.updated_at,now)
            and float(stock.price or 0)>0 and len(r.get('last_four',[]))==4):
        provisional=(sum(r['last_four'])+float(stock.price))/5
        r['live_ma5']=provisional
        if float(stock.price)<provisional-1e-9:
            r['intraday']='盘中在线下，等待收盘'
            if r['side']>=0:
                r['display_label']='盘中转弱，待收盘'
                r['display_tone']='neutral'
        elif r['side']<=0 and float(stock.price)>provisional+1e-9:
            r['intraday']='盘中收回，等待收盘'
            r['display_label']='盘中修复，待收盘'
            r['display_tone']='neutral'
        elif abs(float(stock.price)-provisional)<=1e-9:r['intraday']='盘中贴线，等待收盘'
    return r
