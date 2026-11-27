import json,math,collections
from pathlib import Path
from datetime import datetime
TARGET='20261014'
u=json.loads(Path('data/main_board_universe_cache.json').read_text(encoding='utf8'))
results=[];counts=collections.Counter();barsout={}
for stock in u:
 code=stock['code'];name=stock['name']
 if not code.startswith(('000','001','002','003','600','601','603','605')) or any(x in name.upper() for x in ['ST','退']):continue
 counts['eligible']+=1
 try:
  rows=json.loads(Path('data/opportunity_bars',code+'.json').read_text(encoding='utf8'))
  rows=[r for r in rows if r[0]<=TARGET]
  if rows[-1][0]!=TARGET:counts['stale']+=1;continue
  if len(rows)<180:counts['short']+=1;continue
  if any(not all(math.isfinite(float(x)) for x in r[1:6]) or min(r[1:5])<=0 for r in rows):counts['invalid']+=1;continue
 except Exception:counts['missing']+=1;continue
 counts['analyzed']+=1
 c=[r[2] for r in rows];v=[r[5] for r in rows];n=len(rows)
 def mean(a):return sum(a)/len(a)
 weeks={}
 for r in rows:
  dt=datetime.strptime(r[0],'%Y%m%d');key=dt.isocalendar()[:2];weeks.setdefault(key,[]).append(r)
 wk=list(weeks.values());last=wk[-2];prior=wk[-6:-2]
 wr=(sum(r[5] for r in last)/len(last))/mean([sum(r[5] for r in w)/len(w) for w in prior])
 curr=(sum(r[5] for r in wk[-1])/len(wk[-1]))/mean([sum(r[5] for r in w)/len(w) for w in wk[-5:-1]])
 best=None
 for i in range(n-15,n):
  base=c[i-60:i];hi=max(base);lo=min(base);width=(hi/lo-1)*100
  drift=(mean(base[-10:])/mean(base[:10])-1)*100
  mas=[mean(c[i-k:i]) for k in [5,10,20,60]];spread=(max(mas)/min(mas)-1)*100
  hist=c[max(0,i-250):i];position=(mean(base)-min(hist))/(max(hist)-min(hist))*100 if max(hist)>min(hist) else 100
  dv=v[i]/mean(v[i-20:i]);gain=(c[i]/c[i-1]-1)*100
  distance=(c[-1]/hi-1)*100
  # True close breakout of a 60-session platform, with a positive-volume attack.
  if not(width<=28 and abs(drift)<=12 and spread<=7 and position<=50 and c[i]>hi and dv>=1.5 and gain>=2 and c[-1]>=hi*.98 and c[-1]>mean(c[-20:])):continue
  score=100-width*.5-spread*2-position*.2+min(dv,4)*3+min(wr,3)*3-max(distance-5,0)*1.5
  item=dict(code=code,name=name,close=c[-1],signal=rows[i][0],box_low=lo,box_high=hi,width=width,drift=drift,spread=spread,position=position,day_volume=dv,week_volume=wr,current_week_volume=curr,week_end=last[-1][0],week_days=len(last),distance=distance,score=score,ma20=mean(c[-20:]),source='local opportunity_bars / platform daily adapter',category='完整周放量确认' if wr>=1.3 else '本周放量待确认' if curr>=1.3 else '周量未配合')
  if best is None or score>best['score']:best=item
 if best:results.append(best);barsout[code]=rows
results.sort(key=lambda r:(r['category']=='完整周放量确认',r['score']),reverse=True)
report=dict(date=TARGET,coverage=dict(counts),rules='60交易日平台收盘振幅<=28%；前后10日均价漂移<=12%；突破前MA5/10/20/60离散<=7%；平台均价位于过去最多250日收盘区间下半部；近15日阳线收盘突破60日最高收盘，涨幅>=2%，量>=前20日1.5倍；现价保留平台98%以上且高于MA20；完整周日均量比>=1.3。',items=results)
Path('reports/base-platform-20261014.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
Path('reports/base-platform-bars.json').write_text(json.dumps(barsout),encoding='utf8')
print(json.dumps(report,ensure_ascii=False,indent=2))
