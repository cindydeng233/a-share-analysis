"""Daily rebound lifecycle for the focus board; no order execution."""
from strategy_engine import closed_rows, ema, expected_bar_date

def calculate(raw, now=None):
    b=closed_rows(raw,now)
    if len(b)<60 or b[-1][0]!=expected_bar_date(now):return {'state':'数据待确认'}
    c=[r[2] for r in b]; dif=[a-z for a,z in zip(ema(c,12),ema(c,26))]; dea=ema(dif,9)
    cycle=None; ended=[]; latest={}; weak_since=None
    for i in range(25,len(b)):
        r=b[i];atr=sum(max(b[j][3]-b[j][4],abs(b[j][3]-c[j-1]),abs(b[j][4]-c[j-1])) for j in range(i-13,i+1))/14
        margin=max(.01,.2*atr);top=max(x[3] for x in b[i-5:i]);avg=sum(x[5] for x in b[i-5:i])/5
        start=c[i]>top+margin and avg>0 and r[5]>=avg*1.3 and dif[i]>dif[i-1] and dif[i]-dea[i]>dif[i-1]-dea[i-1]
        pivots=[j for j in range(max(2,i-20),i-1) if b[j][4]<min(b[j-1][4],b[j-2][4]) and b[j][4]<=min(b[j+1][4],b[j+2][4])]
        exited=False
        if cycle:
            p=cycle['protect'];known=cycle['known']
            pair=i-1>known and c[i]<p and c[i-1]<p
            buffered=i>known and c[i]<p-cycle['margin']
            if pair or buffered:
                ended.append(dict(cycle,end=r[0],end_index=i,reason='连续两日收盘跌破保护位' if pair else '收盘跌破保护位且超过固定0.2ATR缓冲'))
                cycle=None;exited=True;weak_since=None
        if cycle is None and start and not exited:
            candidates=[j for j in pivots if b[j][4]<c[i]]
            j=candidates[-1] if candidates else i
            cycle=dict(start=r[0],index=i,trigger=top,protect=b[j][4],protect_date=b[j][0],known=i,margin=margin)
        if cycle:
            # Raise only after an already confirmed higher pullback supports a fresh high.
            eligible=[j for j in pivots if j>cycle['index'] and b[j][4]>cycle['protect'] and c[i]>max(x[3] for x in b[max(cycle['index'],j-10):j+1])+margin]
            if eligible:
                j=eligible[-1];cycle.update(protect=b[j][4],protect_date=b[j][0],known=i,margin=margin)
            m10=sum(c[i-9:i+1])/10;p10=sum(c[i-10:i])/10
            weak=c[i]<cycle['trigger'] or (c[i]<m10 and c[i-1]<p10 and m10<p10)
            weak_since=(weak_since or i) if weak else None
            state='反弹转弱' if weak else '反弹启动' if cycle['index']==i else '反弹延续'
            latest=dict(state=state,cycle=dict(cycle),weak_date=b[weak_since][0] if weak_since is not None else '',weak_age=i-weak_since if weak_since is not None else None,reason='跌回启动突破位' if c[i]<cycle['trigger'] else '连续失守10日线且均线向下' if weak else '尚未触发本轮转弱或结束条件')
        else:latest=dict(state='等待新一轮',cycle=None)
    recent=[e for e in ended if len(b)-1-e['end_index']<3]
    if not cycle and recent:latest=dict(state='近期反弹结束',cycle=recent[-1],reason=recent[-1]['reason'])
    latest.update(available=True,version=1,last_exit=ended[-1] if ended else None,bar_dates=[r[0] for r in b[-6:]],asof=b[-1][0],close=c[-1],recent_exit=recent,old_exit_count=len(ended)-len(recent))
    return latest
