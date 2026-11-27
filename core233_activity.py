"""Comparable 5-minute turnover estimates for the same main-board constituents."""
from datetime import datetime,timedelta
from pathlib import Path
import json,math,time
from trial_signals import SLOTS5
from intraday_trading import latest_slot
ROOT=Path(__file__).resolve().parent/'data/core233_activity'
_cache={}
def read(code):
    if code not in _cache:
        try:_cache[code]=json.loads((ROOT/(code+'.json')).read_text(encoding='utf-8'))
        except (OSError,ValueError):_cache[code]=[]
    return _cache[code]
def parse(raw,now):
    result={}
    cutoff=(now-timedelta(minutes=1)).strftime('%Y%m%d%H%M')
    for row in raw:
        try:
            stamp=str(row[0])[:12]
            datetime.strptime(stamp,'%Y%m%d%H%M')
            if stamp[8:] not in SLOTS5 or stamp>cutoff:continue
            o,c,h,l,v=map(float,row[1:6])
            if not all(math.isfinite(x) for x in (o,c,h,l,v)) or min(o,c,h,l)<=0 or v<0 or h<max(o,c,l) or l>min(o,c):continue
            # Tencent volume is lots; both today and history use OHLC4 * shares.
            result[stamp]=(o+c+h+l)/4*v*100
        except (ValueError,TypeError,IndexError):continue
    return result

def refresh(codes,bounded,now):
    from intraday_points import _fetch_bars
    slot=latest_slot(now,SLOTS5)
    if not slot:return {'requested':0,'success':0,'failed':[],'seconds':0}
    # Oldest first prevents failed symbols at the head starving later constituents.
    needs=[c for c in codes if slot not in parse(read(c),now)]
    needs.sort(key=lambda c:max((str(r[0]) for r in read(c)),default=''))
    started=time.monotonic()
    good,failed=bounded(needs,lambda c:_fetch_bars(c,'m5'),seconds=28) if needs else ({},[])
    ROOT.mkdir(parents=True,exist_ok=True)
    valid=0
    for code,rows in good.items():
        if not parse(rows,now):failed.append(code);continue
        _cache[code]=rows
        path=ROOT/(code+'.json');tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(rows),encoding='utf-8');tmp.replace(path);valid+=1
    return dict(requested=len(needs),success=valid,failed=failed,seconds=round(time.monotonic()-started,2))

def prepare(codes,now):return {c:parse(read(c),now) for c in codes}

def estimate(members,bars,now):
    slot=latest_slot(now,SLOTS5)
    result={'available':False,'ratio':None,'slot':slot,'days':[],'covered':0,'total':len(members),'coverage':0,'amount_coverage':0,'method':'5分钟OHLC均价×成交量，同成分同截止时刻估算','reason':'等待首根完整5分钟线'}
    if not slot or not members:return result
    today=slot[:8];end=slot[8:];required=[s for s in SLOTS5 if s<=end]
    codes=list(dict.fromkeys(m['code'] for m in members));result['total']=len(codes)
    day_counts={}
    for code in codes:
        for d in {s[:8] for s in bars.get(code,{}) if s[:8]<today}:day_counts[d]=day_counts.get(d,0)+1
    # Require broadly represented dates; an isolated stale symbol cannot select dates.
    days=sorted(d for d,n in day_counts.items() if n>=max(1,len(codes)*.5))[-3:]
    result['days']=days
    if len(days)<3:return dict(result,reason='历史分钟覆盖不足3个共同交易日，继续回补')
    totals=[0.0]*4;matched=[]
    for code in codes:
        values=bars.get(code,{})
        all_days=days+[today]
        if not all(all(d+s in values for s in required) for d in all_days):continue
        sums=[sum(values[d+s] for s in required) for d in all_days]
        if any(v<=0 for v in sums):continue
        matched.append(code)
        totals=[a+b for a,b in zip(totals,sums)]
    weights={m['code']:max(0,float(m.get('turnoverYuan') or 0)) for m in members}
    coverage=len(matched)/len(codes);weight_total=sum(weights.values())
    weight=sum(weights[c] for c in matched)/weight_total if weight_total else 0
    result.update(covered=len(matched),coverage=round(coverage*100,1),amount_coverage=round(weight*100,1))
    if coverage<.8 or weight<.8:return dict(result,reason='历史与当日同时间完整样本覆盖不足80%，继续回补')
    baseline=sum(totals[:3])/3
    if baseline<=0:return dict(result,reason='历史估算基数不可用')
    return dict(result,available=True,ratio=round(totals[3]/baseline,3),today_estimate=round(totals[3]),baseline_estimate=round(baseline),reason='历史已回补；同一组成分、相同已完成5分钟截止点')
