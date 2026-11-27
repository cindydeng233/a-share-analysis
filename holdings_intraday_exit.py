"""Independent, causal intraday trim warnings; never changes the swing stop."""
from datetime import datetime, timedelta
from functools import wraps
from html import escape
import math

RULES = '5分钟完整K线：冲高放量长上影或跌破近期支撑先观察；跌破后反抽未收回、继续走低且量能放大，提示部分减仓。连续两根收回触发位且现价保持其上，撤销本轮减仓提醒。不改变波段止损，不自动买回。'


def evaluate(lot, rows, quote, now):
    out = dict(status='日内数据待更新', tone='neutral', level=0, time='', reason=RULES)
    valid = {}
    for row in rows or []:
        try:
            t = datetime.strptime(''.join(c for c in str(row[0]) if c.isdigit())[:12], '%Y%m%d%H%M')
            o, c, h, l, v = map(float, row[1:6])
            if not all(math.isfinite(x) for x in (o,c,h,l,v)) or min(o,c,h,l)<=0 or v<0 or h<max(o,c,l) or l>min(o,c,h): continue
            if t.date()!=now.date() or t>now-timedelta(minutes=1) or t.minute%5: continue
            if not ('09:35'<=t.strftime('%H:%M')<='11:30' or '13:05'<=t.strftime('%H:%M')<='15:00'): continue
            if lot.get('date')==now.strftime('%Y%m%d'):
                created=datetime.fromisoformat(lot.get('created_at',''))
                if t-timedelta(minutes=5)<created: continue
            valid[t]=(t,o,c,h,l,v)
        except (ValueError,TypeError,IndexError): continue
    bars=sorted(valid.values())
    if len(bars)<6: return out
    expected=now
    hm=now.strftime('%H:%M')
    if hm>'15:00': expected=now.replace(hour=15,minute=0,second=0)
    elif '11:30'<hm<'13:05': expected=now.replace(hour=11,minute=30,second=0)
    if (expected-bars[-1][0]).total_seconds()>660: return out
    try:
        stamp=str(quote['updated_at'])
        qt=datetime.strptime(stamp,'%Y%m%d%H%M%S') if stamp.isdigit() and len(stamp)==14 else datetime.fromisoformat(stamp)
        price=float(quote['price'])
        if not math.isfinite(price) or price<=0 or qt.date()!=now.date() or not -60 <= (expected-qt).total_seconds() <= 180: return out
    except (KeyError,TypeError,ValueError): return out
    event=None
    repaired=False
    history=[]
    for i in range(5,len(bars)):
        window=bars[i-5:i+1]
        if any((window[j][0]-window[j-1][0]).total_seconds()!=300 for j in range(1,6)): continue
        b,p=bars[i],bars[i-1]
        base=bars[i-5:i-1]
        support=min(x[4] for x in base)
        avg=sum(x[5] for x in base)/len(base)
        vwap=sum((x[3]+x[4]+x[2])/3*x[5] for x in bars[:i+1])/max(sum(x[5] for x in bars[:i+1]),1)
        margin=max(b[2]*.001,sum(x[3]-x[4] for x in base)/len(base)*.15)
        if event and p[2]>event['reference']+margin and b[2]>event['reference']+margin and (i<len(bars)-1 or price>event['reference']):
            event=None
            repaired=True
        failed=p[2]<support-margin and support-margin<=b[3]<=support+margin and b[2]<p[2] and b[2]<vwap and avg>0 and b[5]>=avg*1.2
        stall=b[3]>=max(x[3] for x in bars[:i]) and b[3]>=bars[0][1]*1.008 and b[3]-max(b[1],b[2])>=(b[3]-b[4])*.45 and b[2]<p[2] and avg>0 and b[5]>=avg*1.5
        broken=b[2]<min(x[4] for x in bars[i-4:i])-margin and b[2]<vwap
        if failed or (not event and (stall or broken)):
            level=2 if failed else 1
            event=dict(level=level,pattern='冲高转弱' if stall else '支撑转弱',reference=support if failed else max(b[1],b[2]) if stall else min(x[4] for x in bars[i-4:i]),
                       time=b[0].strftime('%H:%M'),reason='跌破近期支撑，反抽未收回，继续走低且成交量达到此前均量1.2倍' if failed else '冲高放量长上影且收盘走低' if stall else '5分钟收盘跌破近期支撑且低于当日成交均价')
            repaired=False
            history.append(dict(event))
    out.update(status='日内暂无减仓信号',time=bars[-1][0].strftime('%H:%M'),history=history)
    if event:
        out.update(event,tone='down' if event['level']==2 else 'neutral',status='日内转弱｜减仓提醒' if event['level']==2 else event['pattern']+'｜减仓观察')
        if price>event['reference']:
            out.update(status='触发位已收回｜等待企稳',tone='neutral',level=0)
        if lot.get('date')==now.strftime('%Y%m%d'):
            out.update(status='日内走弱｜当日买入不可卖',tone='neutral',level=0)
        elif lot.get('qty',0)<=100:
            out['status']=out['status'].replace('减仓提醒','风险提醒（仅一手）')
        out['reason']+=f"；触发时间 {event['time']}，触发位 {event['reference']:.2f}（非挂单卖价）；仅提示部分减仓，可卖数量以券商为准"
    elif repaired:
        out.update(status='日内已修复｜撤销减仓提醒',reason='连续两根5分钟收盘收回触发位；不自动提示买回')
    if event: out['signal_time']=event['time']
    out['time']=bars[-1][0].strftime('%H:%M')
    if hm>'15:00' or '11:30'<hm<'13:00': out['status']+='（收盘参考）'
    return out


def attach(fn):
    @wraps(fn)
    def wrapped(lot,bars,quote=None,now=None,minute_rows=None):
        from triple_volume_holdings import now_local
        now=now or now_local()
        result=fn(lot,bars,quote,now,minute_rows)
        result['intraday_exit']=evaluate(lot,minute_rows,quote,now)
        return result
    return wrapped


def html(analysis):
    a=analysis.get('intraday_exit')
    if not a: return ''
    stale=analysis.get('stale') or analysis.get('display_cached')
    label=('上次日内：' if stale else '')+a['status']
    history='；'.join(x['time']+' '+x['reason'] for x in a.get('history',[]))
    return "<small tabindex='0' class='status-"+('neutral' if stale else a['tone'])+"' title='"+escape(a['reason']+'；5分钟数据 '+a.get('time','')+('；本日触发历史：'+history if history else ''),quote=True)+"'>"+escape(label)+"</small>"
