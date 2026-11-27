import json,time,urllib.request
from pathlib import Path
report=json.loads(Path('reports/base-platform-20261014.json').read_text(encoding='utf8'))
selected=[x for x in report['items'] if x['week_volume']>=1.3 and x['current_week_volume']>=1.3 and 0<=x['distance']<=8][:6]
checks=[]
for x in selected:
 code=x['code'];sym=('sh' if code.startswith('6') else 'sz')+code
 url=f'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={sym},day,,,320,qfq'
 try:
  req=urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0','Referer':'https://gu.qq.com/'})
  d=json.load(urllib.request.urlopen(req,timeout=12))['data'][sym]
  rows=d.get('qfqday') or d.get('day') or []
  found=next((r for r in rows if r[0].replace('-','')=='20261014'),None)
  checks.append(dict(code=code,source='Tencent qfq',date=found[0] if found else None,close=float(found[2]) if found else None,match=bool(found and abs(float(found[2])-x['close'])<.011)))
 except Exception as e:checks.append(dict(code=code,error=type(e).__name__))
 time.sleep(1)
Path('reports/base-platform-checks.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(checks))
