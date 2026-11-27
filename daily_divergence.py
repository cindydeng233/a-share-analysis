"""Confirmed daily price/DIF divergence alerts, independent of trade execution."""
from datetime import datetime
from strategy_engine import closed_rows,ema,expected_bar_date,quote_fresh
VERSION=3
MAX_CONFIRM_AGE=5

def detect(bars,dif):
    events=[]
    for side,column in [('buy',4),('sell',3)]:
        pivots=[]
        for i in range(2,len(bars)-2):
            value=bars[i][column]
            neighbors=[bars[j][column] for j in (i-2,i-1,i+1,i+2)]
            if (value<min(neighbors) if side=='buy' else value>max(neighbors)):pivots.append(i)
        if len(pivots)<2:continue
        a,b=pivots[-2:];confirmed=b+2
        if not 5<=b-a<=60 or len(bars)-1-confirmed>MAX_CONFIRM_AGE:continue
        first,last=bars[a][column],bars[b][column]
        matched=(last<first*.99 and dif[b]>dif[a]) if side=='buy' else (last>first*1.01 and dif[b]<dif[a])
        if not matched:continue
        if any((r[column]<last if side=='buy' else r[column]>last) for r in bars[b+1:]):continue
        events.append(dict(side=side,first_date=bars[a][0],pivot_date=bars[b][0],confirmed_date=bars[confirmed][0],
                           first_price=first,pivot_price=last,first_dif=dif[a],pivot_dif=dif[b],age=len(bars)-1-confirmed))
    # A newer opposite structure supersedes the older one.
    return sorted(events,key=lambda x:x['confirmed_date'],reverse=True)[:1]

def strengthen(events,bars,dif,dea):
    result=[]
    for event in events:
        item=dict(event,strengthened=False,cross_date='',cross_kind='')
        for i in range(1,len(bars)):
            if bars[i][0]<=event.get('pivot_date',event['confirmed_date']):continue
            golden=dif[i-1]<=dea[i-1] and dif[i]>dea[i]
            death=dif[i-1]>=dea[i-1] and dif[i]<dea[i]
            matching=golden if event['side']=='buy' else death
            opposite=death if event['side']=='buy' else golden
            if matching:item.update(strengthened=True,cross_date=bars[i][0],cross_kind='金叉' if event['side']=='buy' else '死叉')
            elif opposite:item.update(strengthened=False,cross_date='',cross_kind='')
        item['signal_date']=max(event['confirmed_date'],item['cross_date']) if item['strengthened'] else event['confirmed_date']
        result.append(item)
    return result

def calculate(rows,now=None):
    bars=closed_rows(rows,now)
    if len(bars)<60:return dict(version=VERSION,available=False,events=[])
    closes=[b[2] for b in bars]
    dif=[a-b for a,b in zip(ema(closes,12),ema(closes,26))]
    return dict(version=VERSION,available=True,asof=bars[-1][0],events=strengthen(detect(bars,dif),bars,dif,ema(dif,9)))

def evaluate(stock,signal,action,now=None):
    now=now or datetime.now();data=signal.get('daily_divergence') or {}
    if data.get('version')!=VERSION or not data.get('available') or data.get('asof')!=expected_bar_date(now):return {}
    active=now.weekday()<5 and '09:30'<=now.strftime('%H:%M')<'15:05'
    if active and not quote_fresh(stock.updated_at,now):return {}
    for event in data.get('events',[]):
        side=event['side'];price=float(stock.price or 0)
        if active and (price<=0 or (price<event['pivot_price'] if side=='buy' else price>event['pivot_price'])):continue
        kind='底背离' if side=='buy' else '顶背离'
        strengthened=bool(event.get('strengthened'))
        cross=event.get('cross_kind','')
        label=('强买入信号' if side=='buy' else '强卖出信号') if strengthened else ('底背离预警' if side=='buy' else '顶背离预警')
        note=(f"日线MACD{kind}；价格拐点 {event['first_date']} {event['first_price']:.2f} → {event['pivot_date']} {event['pivot_price']:.2f}；"
              f"对应DIF {event['first_dif']:.4f} → {event['pivot_dif']:.4f}；实际确认日 {event['confirmed_date']}；"
              '拐点右侧两根完整日线确认，确认后最多保留5个交易日；强信号为背离形态等级，不等于已满足当日买卖触发条件。')
        note+=f"；{cross}实际日期：{event['cross_date']}；组合可确认日：{event.get('signal_date',max(event['confirmed_date'],event['cross_date']))}" if strengthened else '；第二个拐点后尚无仍有效的同向交叉，先作背离预警'
        return dict(event,label=label,kind='日线'+kind+('＋'+cross+'加强' if strengthened else '已确认'),tone='up' if side=='buy' else 'down',note=note)
    return {}
