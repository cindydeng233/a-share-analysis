"""233 observation service: independent pool, bounded fetches and dated checkpoints.
No order execution. Rules and proxy limitations are documented in docs/233.md.
"""
from __future__ import annotations
import copy
import json
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import strategy_engine as engine
import core233_activity
import core233_pullback
from trial_signals import minute_evidence, trading

ROOT = Path(__file__).resolve().parent
STATE = ROOT / 'data/core233_state.json'
HISTORY = ROOT / 'data/core233_mainboard_observations.json'
SCOPE_ID = 'sh_sz_mainboard_v1'
BARS = ROOT / 'data/core233_bars'
TZ = timezone(timedelta(hours=8))
# Explicit provider definitions; no substring classification or invented constituents.
SECTORS = [
 ('半导体','ths_industry','I:半导体',''),
 ('光模块','ths_concept','N:共封装光学(CPO)','CPO概念口径，含相关产业链，并非纯光模块公司'),
 ('服务器',None,None,'数据源尚无匹配分类，待接入'),
 ('PCB','ths_industry','I:印制电路板',''),
 ('液冷','ths_concept','N:液冷服务器','液冷服务器概念口径'),
 ('AI应用','ths_concept','N:AI应用',''),
 ('机器人','ths_concept','N:机器人概念',''),
 ('汽车零部件','ths_industry','I:汽车零部件',''),
 ('锂电池','ths_industry','I:锂电池',''),
 ('光伏','ths_industry','I:光伏设备','光伏设备行业口径'),
 ('储能','ths_concept','N:储能',''),
 ('电网设备','ths_industry','I:电网设备',''),
 ('电力','ths_industry','I:电力',''),
 ('创新药','ths_concept','N:创新药',''),
 ('CXO','ths_concept','N:CRO概念','CRO概念口径，非全部CXO业务'),
 ('白酒','ths_industry','I:白酒',''),
 ('券商','ths_industry','I:证券',''),
 ('黄金','industry','黄金',''),
 ('稀土','ths_industry','I:稀土',''),
 ('军工','ths_concept','N:军工','')]
CHECKS = [('09:25','09:25:30','竞价观察'),('10:30','10:30:05','分歧检验'),
          ('13:00','13:01:00','午后观察'),('14:30','14:30:05','尾盘确认')]
_lock = threading.RLock()
_started = False
_state = {}
_observations = {}
_daily_refresh_at = 0
_daily_cursor = 0
_bar_memo = {}

def mainboard(code):
    return bool(re.fullmatch(r'(?:60[0135]|00[0123])\d{3}', str(code)))

def read(path, default):
    try: return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError): return default

def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temp.replace(path)

def bounded(items, fn, seconds=28):
    """One batch has a hard wait deadline; late workers never mutate service state."""
    pool = ThreadPoolExecutor(max_workers=10)
    tasks = {pool.submit(fn, item): item for item in items}
    done, pending = wait(tasks, timeout=seconds)
    good, failed = {}, []
    for future in done:
        key = tasks[future]
        try: good[key] = future.result()
        except Exception: failed.append(key)
    for future in pending:
        failed.append(tasks[future]); future.cancel()
    pool.shutdown(wait=False, cancel_futures=True)
    return good, failed

def fetch_json(url):
    request = Request(url, headers={'User-Agent':'Mozilla/5.0'})
    with urlopen(request, timeout=6) as response:
        return json.loads(response.read().decode('utf-8'))

def board_data(spec):
    name, mode, key, note = spec
    if not mode: return {'name':name,'note':note,'members':[], 'error':'分类待接入'}
    base = 'https://dang-invest.com/api/market/boards/detail?'
    args = {'mode':mode,'groupKey':key,'sort':'turnover_desc','items_limit':600,'items_offset':0}
    payload = fetch_json(base + urlencode(args))
    data = payload.get('data') or {}
    if not isinstance(data,dict) or 'items' not in data: raise ValueError('invalid board')
    rows = list(data['items'])
    meta = data.get('itemsMeta') or {}
    page_consistent = True
    pages = 1
    while meta.get('hasMore') and pages < 3:
        pages += 1
        args['items_offset'] = int(meta.get('nextOffset') or len(rows))
        more = fetch_json(base + urlencode(args))
        page_consistent = page_consistent and more.get('snapshotTsMs') == payload.get('snapshotTsMs')
        rows.extend((more.get('data') or {}).get('items', []))
        meta = (more.get('data') or {}).get('itemsMeta') or meta
    # Partial membership must never masquerade as complete breadth.
    total = int(meta.get('total', len(rows)))
    members = {}
    for row in rows:
        code = str(row.get('code','')).split('.')[0]
        if not mainboard(code): continue
        if any(word in str(row.get('name','')).upper() for word in ('ST','退','停')): continue
        if float(row.get('price') or 0) <= 0: continue
        members[code] = dict(row,code=code)
    stamp = datetime.fromtimestamp(float(payload.get('snapshotTsMs') or 0)/1000,TZ).replace(tzinfo=None)
    return {'name':name,'note':note,'source':key,'members':list(members.values()),
            'change':float((data.get('summary') or {}).get('changePct') or 0),
            'quote_at':stamp.isoformat(timespec='seconds'), 'source_stale':bool(payload.get('stale',True)),
            'complete':page_consistent and not meta.get('hasMore',False) and len(rows)>=total,
            'total':total,'error':''}

def cached_bars(code, now):
    folders=('core233_bars','opportunity_bars','research_kline_cache')
    paths=[ROOT/'data'/folder/(code+'.json') for folder in folders]
    signature=(engine.expected_bar_date(now),tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in paths))
    old=_bar_memo.get(code)
    if old and old[0]==signature:return old[1]
    choices=[]
    for folder in folders:
        rows=read(ROOT/'data'/folder/(code+'.json'),[])
        if folder=='research_kline_cache':
            rows=[list(r[:5])+[float(r[5])/100] for r in rows if len(r)>=6]
        rows=engine.closed_rows(rows,now)
        if rows: choices.append(rows)
    result=max(choices,key=lambda r:(r[-1][0],len(r)),default=[])[-320:]
    _bar_memo[code]=(signature,result)
    return result

def fetch_daily(code):
    symbol=('sh' if code.startswith('6') else 'sz')+code
    p=fetch_json('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?'+urlencode({'param':symbol+',day,,,320,qfq'}))
    node=p.get('data',{}).get(symbol,{})
    raw=node.get('qfqday') or node.get('day') or []
    rows=engine.normalize(raw)
    if len(rows)<120: raise ValueError('insufficient daily history')
    return rows

def candidate(member, rows, now):
    if not mainboard(member.get("code")) or len(rows)<120: return None
    f=engine.features(engine.prepare(rows))
    if not f or f['amount20']<50000000: return None
    last=rows[-61:]
    moves=[(b[2]/a[2]-1)*100 for a,b in zip(last,last[1:])]
    # Adjusted candles cannot prove a historical exchange limit-up event.
    strong=sum(v>=7 for v in moves)
    up=[(r[2]-r[1])/r[1] for r in rows[-20:] if r[2]>r[1]]
    down=[(r[1]-r[2])/r[1] for r in rows[-20:] if r[2]<r[1]]
    ratio=engine.mean(up)/max(engine.mean(down),0.001)
    if strong<2 or len(up)<5 or len(down)<2 or ratio<1.2 or f['return20']<=0: return None
    score=round(min(strong,10)*3+min(ratio,3)*10+min(math.log10(max(f['amount20']/1e7,1)),3)*10,1)
    return {'code':member['code'],'name':member['name'],'bar_date':f['bar_date'],
            'score':score,'strong_days':strong,'body_ratio':round(ratio,2),'amount20':f['amount20'],
            'ma5':engine.mean([r[2] for r in rows[-5:]]),'support':f['support'],
            'pressure':f['pressure'],'breakout':f['trigger'],'stop':f['stop'],'atr':f['atr'],
            'close':f['close'],'price':member['price'],'change':member.get('changePct',0),
            'evidence':f'近60日涨幅≥7%共{strong}日（股性代理，非涨停次数）；阳阴实体比{ratio:.2f}；20日日均成交额{f["amount20"]/1e8:.2f}亿；辨识度采用成交活跃度代理，非人气榜认证'}

def sector_decision(board, history, now):
    members=board.get('members',[])
    base={'confirmed':False,'status':'待确认','reason':board.get('error') or '数据待更新','breadth':0,'volume_ratio':None}
    if not members:return base
    base['breadth']=round(100*sum(float(x.get('changePct') or 0)>0 for x in members)/len(members),1)
    activity=board.get('activity') or {}
    base['volume_ratio']=activity.get('ratio') if activity.get('available') else None
    base['checks']={'涨幅':board.get('change',0)>=.8,'上涨广度':base['breadth']>=60,
                    '成交活跃度':bool(activity.get('available') and activity.get('ratio',0)>=1.1),
                    '数据有效':bool(not board.get('source_stale',True) and board.get('complete') and engine.quote_fresh(board.get('quote_at'),now)),
                    '持续性':False}
    today=now.strftime('%Y-%m-%d')
    recent=[v for k,v in sorted(history.items()) if k[:10]==today and 0<=(now-datetime.fromisoformat(k)).total_seconds()<=600]
    recent=list({v.get('stamp'):v for v in recent}.values())
    persistent=len(recent)>=6 and all(v['change']>=0.8 and v['breadth']>=60 for v in recent[-6:])
    base['checks']['持续性']=persistent
    if not trading(now):return dict(base,reason='非连续竞价时段，仅供观察')
    if not base['checks']['数据有效']:return dict(base,reason='板块行情延迟、源标记过期或成分不完整；历史活跃度单独展示')
    if board['change']<0 or base['breadth']<40:return dict(base,status='转弱',reason='板块下跌或上涨家数不足40%，暂停新买入')
    if not activity.get('available'):return dict(base,reason=activity.get('reason','历史分钟正在回补'))
    if all(base['checks'].values()):
        return dict(base,confirmed=True,status='方向确认',reason='涨幅、上涨广度、同时间估算成交活跃度与持续性均达标')
    pending=[k for k,v in base['checks'].items() if not v]
    return dict(base,reason='尚待满足：'+'、'.join(pending))


def decide(p, sector, quote, minute, now):
    out=dict(p,action='观察',core_status='待确认',buy_status='待确认',reason='等待板块确认',price=quote.get('price',p.get('price',0)),change=quote.get('change_pct',p.get('change',0)),quote_at=quote.get('updated_at',''),signal_at='')
    if not trading(now):return dict(out,reason='非连续竞价时段，仅显示候选及参考价')
    if p['bar_date']!=engine.expected_bar_date(now) or not engine.quote_fresh(quote.get('updated_at'),now):return dict(out,reason='日线或实时行情待更新')
    if not sector.get('confirmed'):return dict(out,reason=sector.get('reason','等待板块确认'))
    if not minute.get('available'):return dict(out,reason=minute.get('reason','等待已完成15分钟K线'))
    # Defense in depth: a saved minute result cannot upgrade a later slot.
    stamp=str(minute.get('stamp',''))
    from trial_signals import SLOTS15
    expected=[now.strftime('%Y%m%d')+s for s in SLOTS15 if datetime.strptime(now.strftime('%Y%m%d')+s,'%Y%m%d%H%M')+timedelta(minutes=1)<=now]
    if not expected or stamp!=expected[-1]:return dict(out,reason='15分钟确认数据过期')
    price=out['price']; threshold=p['breakout']+max(.01,p['atr']*.15,p['breakout']*.001)
    cap=p['breakout']+min(p['atr']*.5,p['breakout']*.03)
    if price<=p['ma5'] or quote.get('change_pct',0)<sector.get('change',0)+1 or not minute.get('rising'):
        return dict(out,reason='等待站上5日线、强于板块且分钟动能增强')
    out.update(core_status='核心条件满足',signal_at=stamp)
    if minute.get('volume_ratio',0)<1.2 or minute['close']<threshold or price<threshold or minute['close']<=minute['open']:
        return dict(out,reason='等待已收15分钟阳线放量有效突破')
    out['breakout_status']='有效突破'
    if price>cap:return dict(out,buy_status='不追高',reason='已超买入参考上沿，保持观察')
    if p['stop']>=price or p['pressure']<=price or (p['pressure']-price)/(price-p['stop'])<1.5:
        return dict(out,reason='上方空间不足，保持观察')
    return dict(out,action='买入',buy_status='买点确认',buy_min=round(threshold,2),buy_max=round(cap,2),reason='板块、核心条件与放量突破共振；参考空间至少为失效距离的1.5倍')

def checkpoint_plan(now, existing):
    day=now.strftime('%Y-%m-%d'); result={}; due=[]
    for label,tm,title in CHECKS:
        target=datetime.fromisoformat(day+'T'+tm); key=day+' '+label
        if key in existing: result[key]=existing[key];continue
        if now.weekday()>=5: result[key]={'label':label,'title':title,'status':'周末休市'}
        elif now<target: result[key]={'label':label,'title':title,'status':'等待检查'}
        elif (now-target).total_seconds()<=180: due.append(key)
        else: result[key]={'label':label,'title':title,'status':'错过该时点','reason':'服务未在检查窗口内取得记录，不追补历史结论'}
    return result,due

def phase(now):
    hm=now.strftime('%H:%M')
    if now.weekday()>=5:return '周末复盘'
    if hm<'09:25':return '盘前准备'
    if hm<'09:30':return '竞价观察'
    if hm<'10:30':return '开盘分歧观察'
    if hm<'11:30':return '上午持续观察'
    if hm<'13:00':return '午间休市'
    if hm<'14:30':return '午后回流观察'
    if hm<'15:00':return '尾盘确认'
    return '收盘复盘 · 准备下一交易日'

def refresh():
    global _state,_daily_refresh_at,_daily_cursor
    started=time.monotonic(); now=datetime.now()
    raw,failed=bounded(SECTORS,board_data)
    boards=[]
    for spec in SECTORS:
        boards.append(raw.get(spec,{'name':spec[0],'note':spec[3],'members':[],'error':'板块源暂不可用'}))
    members={r['code']:r for b in boards for r in b['members']}
    daily={c:cached_bars(c,now) for c in members}
    missing=sorted([c for c,r in daily.items() if not r or r[-1][0]!=engine.expected_bar_date(now)],key=lambda c:-float(members[c].get('turnoverYuan') or 0))
    daily_failed=[]
    # Bounded incremental hydration avoids a multi-thousand-request startup.
    if time.monotonic()-_daily_refresh_at>900 and missing:
        chosen=(missing+missing)[_daily_cursor%len(missing):_daily_cursor%len(missing)+min(60,len(missing))]
        fresh,daily_failed=bounded(chosen,fetch_daily)
        for code,rows in fresh.items():
            save(BARS/(code+'.json'),rows);daily[code]=engine.closed_rows(rows,now)
        _daily_cursor+=len(chosen);_daily_refresh_at=time.monotonic()
    limit_pools=core233_pullback.pools([r[0] for rows in daily.values() for r in rows[-7:]])
    candidates={}
    for code,m in members.items():
        rows=daily.get(code,[])
        if len(rows)<120 or rows[-1][0]!=engine.expected_bar_date(now):continue
        try:candidates[code]=candidate(m,rows,now)
        except (ValueError,ZeroDivisionError,KeyError):pass
        if candidates.get(code):candidates[code]['pullback']=core233_pullback.setup(code,rows,limit_pools)
    selected={}
    for b in boards:
        picks=[];covered=0
        for m in b['members']:
            rows=daily.get(m['code'],[])
            if len(rows)<120 or rows[-1][0]!=engine.expected_bar_date(now):continue
            covered+=1
            p=candidates.get(m['code'])
            if p:picks.append(p)
        picks.sort(key=lambda p:(not (p.get('pullback') or {}).get('ready'),not (p.get('pullback') or {}).get('matched'),-p['score'],p['code']))
        b.update(covered=covered,eligible=len(b['members']),pool_count=len(picks))
        selected[b['name']]=picks[:3]
    codes=list(dict.fromkeys(p['code'] for picks in selected.values() for p in picks))
    from live_quotes import fetch_realtime_quotes
    quotes={}
    batches=[tuple(codes[i:i+80]) for i in range(0,len(codes),80)]
    quoted,quote_failed=bounded(batches,lambda c:fetch_realtime_quotes(list(c)))
    for q in quoted.values():quotes.update(q)
    minutes={};minutes5={};minute_failed=[]
    if trading(now):
        from intraday_points import _fetch_bars
        minutes,minute_failed=bounded(codes,lambda c:minute_evidence(_fetch_bars(c,'m15'),datetime.now(),15))
        pull_codes=[c for c in codes if (candidates[c].get('pullback') or {}).get('matched')]
        minutes5,_=bounded(pull_codes,lambda c:minute_evidence(_fetch_bars(c,'m5'),datetime.now(),5))
    activity_fetch=core233_activity.refresh(list(members),bounded,datetime.now())
    now=datetime.now()
    activity_bars=core233_activity.prepare(list(members),now)
    for b in boards:
        b['activity']=core233_activity.estimate(b['members'],activity_bars,now)
        hist=_observations.setdefault(b['name'],{})
        judgment=sector_decision(b,hist,now)
        b.update(judgment)
        if not b.get('source_stale',True) and b.get('complete') and engine.quote_fresh(b.get('quote_at'),now) and (trading(now) or '09:25'<=now.strftime('%H:%M')<'09:30'):
            hist[now.strftime('%Y-%m-%dT%H:%M')]=dict(amount=sum(float(x.get('turnoverYuan') or 0) for x in b['members']),change=b['change'],breadth=b['breadth'],stamp=b['quote_at'])
        cutoff=(now-timedelta(days=35)).strftime('%Y-%m-%d')
        _observations[b['name']]={k:v for k,v in hist.items() if k[:10]>=cutoff}
        b['picks']=[core233_pullback.apply(decide(p,b,quotes.get(p['code'],{}),minutes.get(p['code'],{}),now),p,b,quotes.get(p['code'],{}),minutes.get(p['code'],{}),minutes5.get(p['code'],{}),now) for p in selected[b['name']]]
        b['picks'].sort(key=lambda p:({'买入':0,'买入观察':1,'回踩失效':2}.get(p['action'],3),-p['score']))
        del b['members']
    with _lock:old_checks=copy.deepcopy(_state.get('checkpoints',{}))
    # Pending placeholders are not historical records.
    saved_checks={k:v for k,v in old_checks.items() if v.get('status') not in ('等待检查',)}
    checks,due=checkpoint_plan(now,saved_checks)
    for key in due:
        spec=next(s for s in CHECKS if key.endswith(s[0]))
        fresh=[b for b in boards if not b.get('source_stale',True) and b.get('complete') and engine.quote_fresh(b.get('quote_at'),now) and b.get('quote_at','')>=key[:10]+'T'+spec[0]+':00']
        checks[key]={'label':spec[0],'title':spec[2],'status':'已检查' if fresh else '数据不足',
                     'checked_at':now.isoformat(timespec='seconds'),
                     'directions':[{'name':b['name'],'status':b['status'],'quote_at':b.get('quote_at','')} for b in fresh]}
    result={'version':2,'scope_id':SCOPE_ID,'updated_at':now.isoformat(timespec='seconds'),'sectors':boards,'checkpoints':checks,
            'limit_pool_dates':sorted(limit_pools),
            'source':'东财/同花顺历史涨停池（日期核验）；DangInvest板块成分与行情；腾讯5分钟历史重建成交活跃度（估算）；腾讯行情/分钟线；已完成日线缓存',
            'scope':'仅沪深主板A股，排除创业板、科创板、北交所及ST/退市标记；只筛选已有120根且日期有效的日线',
            'activity_fetch':activity_fetch,
            'coverage':{'members':len(members),'fresh_daily':sum(bool(r) and r[-1][0]==engine.expected_bar_date(now) for r in daily.values()),'board_failed':[s[0] for s in failed], 'daily_failed':daily_failed,'quote_missing':[c for c in codes if c not in quotes],'minute_failed':minute_failed,'elapsed':round(time.monotonic()-started,1)},
            'error':''}
    save(STATE,result);save(HISTORY,_observations)
    with _lock:_state=result

def snapshot(now=None):
    now=now or datetime.now()
    with _lock:out=copy.deepcopy(_state)
    out.setdefault('sectors',[{'name':s[0],'note':s[3],'status':'待确认','reason':'首次加载中','picks':[]} for s in SECTORS])
    out['phase']=phase(now)
    checks,due=checkpoint_plan(now,{k:v for k,v in out.get('checkpoints',{}).items() if v.get('status')!='等待检查'})
    for key in due:
        spec=next(s for s in CHECKS if key.endswith(s[0]))
        checks[key]={'label':spec[0],'title':spec[2],'status':'正在检查'}
    out['checkpoints']=checks
    nexts=[s[0] for s in CHECKS if datetime.fromisoformat(now.strftime('%Y-%m-%d')+'T'+s[1])>now]
    out['next_check']=nexts[0] if nexts and now.weekday()<5 else '下一交易日 09:25'
    stale=bool(out.get('error')) or not engine.quote_fresh(out.get('updated_at'),now,180)
    out['stale']=stale
    import display_last_good
    if display_last_good.closed(now):
        retained=display_last_good.preserve('core233',out,now,valid=False)
        if retained.get('display_cached'):
            retained['phase']=retained['display_note']
            return retained
        # The persisted state is itself the last computed result; do not blank it at close.
        if out.get('updated_at') and not out.get('error'):
            out['phase']='休市展示 · 最近结果 '+str(out['updated_at'])
            out['display_note']=out['phase']
            out['display_cached']=True
            return out
    for b in out['sectors']:
        b['picks']=[p for p in b.get('picks',[]) if mainboard(p.get('code'))]
        if stale or not trading(now):
            b['confirmed']=False
            if b.get('status')=='方向确认':b['status']='待确认'
        for p in b.get('picks',[]):
            if stale or not trading(now) or not engine.quote_fresh(p.get('quote_at'),now):
                p.update(action='观察',core_status='待确认',buy_status='待确认',reason='非交易时段或数据待更新，暂停升级')
                p.pop('breakout_status',None)
                p.pop('buy_min',None);p.pop('buy_max',None)
    import display_last_good
    out = display_last_good.preserve('core233',out,now,valid=not stale)
    return out

def start_background():
    global _started,_state,_observations
    with _lock:
        if _started:return
        _started=True;_state=read(STATE,{});_observations=read(HISTORY,{})
        if _state.get('scope_id')!=SCOPE_ID or _state.get('version')!=2:_state={}
    def work():
        last=0;last_day='';done_slots=set()
        while True:
            now=datetime.now();hm=now.strftime('%H:%M')
            day=now.strftime('%Y-%m-%d')
            if day!=last_day:done_slots.clear();last_day=day
            due=[label for label,tm,_ in CHECKS if 0<=(now-datetime.fromisoformat(day+'T'+tm)).total_seconds()<=180 and label not in done_slots]
            active=now.weekday()<5 and ('09:20'<=hm<='11:31' or '13:00'<=hm<='15:06')
            interval=60 if active else 900
            if not last or time.monotonic()-last>=interval or (due and now.weekday()<5):
                last=time.monotonic()
                try:refresh()
                except Exception as exc:
                    with _lock:_state['error']='本轮更新未完成：'+type(exc).__name__
                done_slots.update(due)
            time.sleep(2)
    threading.Thread(target=work,name='core233',daemon=True).start()
