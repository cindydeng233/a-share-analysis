"""233 limit-up pullback overlay. Verified dated limit pool, no synthetic trades."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.parse import urlencode
import json,time,math
import strategy_engine as engine
from trial_signals import trading,SLOTS15,SLOTS5
from signal_rules import buffer
ROOT=Path(__file__).resolve().parent/'data/core233_limits'
_retry={}

def limit_source(date):
    args=dict(ut='7eea3edcaed734bea9cbfc24409ed989',dpt='wz.ztzt',Pageindex=0,pagesize=10000,sort='fbt:asc',date=date)
    try:
        req=Request('https://push2ex.eastmoney.com/getTopicZTPool?'+urlencode(args),headers={'User-Agent':'Mozilla/5.0','Referer':'https://quote.eastmoney.com/'})
        with urlopen(req,timeout=5) as response:data=json.load(response).get('data')
        if isinstance(data,dict) and str(data.get('qdate','')).replace('-','')==date and isinstance(data.get('pool'),list):
            items={str(r['c']):r for r in data['pool'] if 'c' in r}
            if int(data.get('tc',len(items)))<=len(items):return dict(date=date,verified=True,items=items,source='东财当日涨停池')
    except (OSError,ValueError,TypeError,KeyError):pass
    # Independent event timestamps verify the requested historical trading day.
    args=dict(page=1,limit=200,field='199112,10,9001,330323,330324,330325,9002,330329,133971,133970,1968584,3475914,9003,9004',filter='HS,GEM2STAR',order_field='330324',order_type='0',date=date)
    req=Request('https://data.10jqka.com.cn/dataapi/limit_up/limit_up_pool?'+urlencode(args),headers={'User-Agent':'Mozilla/5.0'})
    with urlopen(req,timeout=5) as response:data=json.load(response).get('data') or {}
    rows=data.get('info');total=int((data.get('page') or {}).get('total',-1))
    if not rows or total!=len(rows):return None
    items={}
    for r in rows:
        stamp=datetime.fromtimestamp(int(r['first_limit_up_time']),timezone(timedelta(hours=8))).strftime('%Y%m%d')
        if stamp!=date:return None
        high=r.get('high_days','')
        streak=1 if high=='首板' else 2 if high=='2天2板' else 0
        items[str(r['code'])]=dict(c=str(r['code']),hs=r.get('turnover_rate'),lbc=streak,zbc=r.get('open_num'),p=float(r['latest'])*1000)
    return dict(date=date,verified=True,items=items,source='同花顺历史涨停池·封板时间核验')

def pools(dates):
    result={};budget=3
    for date in sorted(set(dates),reverse=True):
        path=ROOT/(date+'.json')
        try:
            saved=json.loads(path.read_text(encoding='utf-8'))
            if saved.get('date')==date and saved.get('verified'):result[date]=saved;continue
        except (OSError,ValueError):pass
        if budget<=0 or time.monotonic()-_retry.get(date,-1e9)<900:continue
        budget-=1;_retry[date]=time.monotonic()
        try:
            saved=limit_source(date)
            if not saved:continue
            ROOT.mkdir(parents=True,exist_ok=True);tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(saved,ensure_ascii=False),encoding='utf-8');tmp.replace(path)
            result[date]=saved
        except (OSError,ValueError,TypeError,KeyError,OverflowError):continue
    return result

def setup(code,rows,records):
    out=dict(version=1,matched=False,ready=False,label='233常规突破',reason='近6个交易日未形成合格涨停回踩',checks={})
    if len(rows)<30:return dict(out,label='形态数据待更新')
    # Latest event only: do not cherry-pick an older successful setup after a new event.
    idx=None;record=None
    for i in range(len(rows)-1,max(21,len(rows)-7)-1,-1):
        pool=records.get(rows[i][0]);r=(pool or {}).get('items',{}).get(code)
        if r:idx=i;record=r;break
        if rows[i][2]/rows[i-1][2]>=1.095 and not pool:
            return dict(out,label='涨停形态待核验',reason='涨停记录暂缺，不能用大涨K线代替真实涨停确认',pending=True)
    if idx is None:return out
    anchor=rows[idx];tail=rows[idx+1:];age=len(tail)
    try:
        turn=float(record['hs']);streak=int(record['lbc']);breaks=int(record['zbc']);event_close=float(record['p'])/1000
        if not all(math.isfinite(v) for v in (turn,streak,breaks)):raise ValueError()
    except (KeyError,ValueError,TypeError):return dict(out,pending=True,label='涨停字段待核验',reason='换手率、连板或炸板记录缺失')
    if not math.isfinite(event_close) or abs(anchor[2]-event_close)>.011:
        return dict(out,pending=True,label='复权口径待核验',reason='涨停记录收盘价与日线不一致，暂停形态升级')
    volume=anchor[5]/max(engine.mean([x[5] for x in rows[idx-5:idx]]),1)
    prior=max(x[3] for x in rows[idx-20:idx]);mid=(anchor[1]+anchor[2])/2
    ma10=engine.mean([x[2] for x in rows[-10:]])
    stop=anchor[1];support=ma10 if tail and abs(tail[-1][2]/ma10-1)<=.015 and ma10>stop else mid
    trigger=max((x[3] for x in tail),default=anchor[3])
    checks={'首板或二板':streak in (1,2),'非一字板':anchor[3]>anchor[4],
            '炸板不超过1次':breaks<=1,'换手10%～20%':10<=turn<=20,'涨停放量≥1.5倍':volume>=1.5,
            '突破前20日平台':anchor[2]>prior,'涨停前20日涨幅≤30%':rows[idx-1][2]/rows[idx-21][2]-1<=.3}
    qualified=all(checks.values())
    if not qualified:return dict(out,checks=checks,reason='涨停筛选未通过：'+'、'.join(k for k,v in checks.items() if not v))
    shrink=tail[-1][5]/anchor[5] if tail else None
    compact=bool(tail and tail[-1][5]<=engine.mean([x[5] for x in tail]) and shrink<=.5)
    held=bool(tail and min(x[2] for x in tail)>=support and min(x[4] for x in tail)>stop)
    checks.update({'回踩2～5个交易日':2<=age<=5,'回调末期量≤涨停日50%':compact,'日线守住支撑与失效位':held})
    return dict(out,matched=True,ready=2<=age<=5 and compact and held,failed=bool(tail and (tail[-1][2]<support or min(x[4] for x in tail)<=stop)),
                label='10日线回踩' if support==ma10 else '涨停半位回踩',reason='等待缩量回踩与承接',checks=checks,
                anchor_date=anchor[0],days=age,turnover=turn,limit_days=streak,break_times=breaks,volume_multiple=round(volume,2),shrink_pct=round(shrink*100,1) if shrink is not None else None,
                support=round(support,2),breakout=round(trigger,2),stop=round(stop,2),ma10=round(ma10,2),midpoint=round(mid,2))

def fresh(m,now,slots):
    expected=[now.strftime('%Y%m%d')+s for s in slots if datetime.strptime(now.strftime('%Y%m%d')+s,'%Y%m%d%H%M')+timedelta(minutes=1)<=now]
    return bool(m.get('available') and expected and m.get('stamp')==expected[-1])

def apply(base,p,sector,quote,m15,m5,now):
    shape=p.get('pullback') or {};out=dict(base,pullback=shape,entry_shape=shape.get('label','233常规突破'))
    if shape.get('pending'):
        out.update(action='观察',buy_status='待核验',reason=shape['reason']);out.pop('breakout_status',None);return out
    if not shape.get('matched'):return out
    for key in ('support','breakout','stop'):out[key]=shape[key]
    out.update(action='观察',buy_status='待确认',reason=shape['reason']);out.pop('buy_min',None);out.pop('buy_max',None);out.pop('breakout_status',None)
    if not trading(now) or p['bar_date']!=engine.expected_bar_date(now) or not engine.quote_fresh(quote.get('updated_at'),now):return dict(out,reason='非交易时段或行情待更新，保留回踩计划')
    price=float(quote.get('price') or 0);stop=shape['stop'];support=shape['support'];trigger=shape['breakout'];margin=buffer(trigger,p['atr'])
    if price<=stop or shape.get('failed') or (quote.get('low',0)>0 and quote['low']<=stop):return dict(out,action='回踩失效',buy_status='暂停入场',reason='已触及失效位或日线回踩结构失守')
    if fresh(m15,now,SLOTS15) and m15.get('close',0)<support-buffer(support,p['atr']):return dict(out,action='回踩失效',buy_status='暂停入场',reason='15分钟收线确认跌破支撑')
    if not shape['ready']:return dict(out,reason='回踩条件待满足：'+'、'.join(k for k,v in shape['checks'].items() if not v))
    if not sector.get('confirmed'):return dict(out,reason=sector.get('reason','等待板块确认'))
    if not fresh(m15,now,SLOTS15):return dict(out,reason='等待最新完整15分钟数据')
    if price<=p['ma5'] or quote.get('change_pct',0)<sector.get('change',0)+1 or not m15.get('rising'):return dict(out,reason='等待站上5日线、强于板块且15分钟动能增强')
    out['core_status']='核心条件满足';cap=round(trigger+min(p['atr']*.5,trigger*.03),2)
    if cap<trigger+margin:return dict(out,reason='突破确认缓冲超过入场上限，等待新结构')
    if price>cap:return dict(out,buy_status='不追高',reason='偏离二次启动区间，等待整理')
    if m15.get('volume_ratio',0)>=1.2 and m15['close']>m15['open'] and min(price,m15['close'])>=trigger+margin and m15['close']<=cap:
        out.update(breakout_status='有效突破',signal_at=m15['stamp'])
        if p['pressure']<=cap:return dict(out,action='买入观察',buy_status='二次启动·空间待评估',buy_min=round(trigger+margin,2),buy_max=cap,reason='二次启动量价已确认；原压力已突破，上方目标待评估，不升级正式买入')
        if (p['pressure']-cap)/(cap-stop)<1.5:return dict(out,action='买入观察',buy_status='二次启动·空间偏小',buy_min=round(trigger+margin,2),buy_max=cap,reason='二次启动量价确认，空间偏小，谨慎观察')
        return dict(out,action='买入',buy_status='二次启动确认',buy_min=round(trigger+margin,2),buy_max=cap,reason='233板块核心确认，真实涨停后缩量回踩，15分钟放量二次突破')
    if not fresh(m5,now,SLOTS5):return dict(out,reason='等待最新完整5分钟承接证据')
    lower=round(max(stop+.01,support*.995),2);upper=round(min(trigger,support*1.012),2)
    held=(m5.get('low',0)>=support*.992 and m5.get('low',0)<=support*1.008 and m5['close']>=support and m5['close']>m5['open'] and m5['close']>=m5.get('previous_close',0) and m5.get('volume_ratio',0)>=.8)
    if held and lower<=price<=upper:return dict(out,action='买入观察',buy_status='回踩承接',buy_min=lower,buy_max=upper,signal_at=m5['stamp'],reason='5分钟承接成立，尚未完成15分钟二次突破')
    return dict(out,reason='等待支撑附近承接，或放量突破回踩整理高点')
