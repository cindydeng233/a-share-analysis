import json
from opportunity_service import top_opportunities
from opportunity_capital import refresh,read
s=json.load(open('data/opportunities_v2.json',encoding='utf8'))
p=[x for x in top_opportunities(s['picks']) if x['strategy'] in ('setup','reversal')]
refresh(p)
for x in p:
 r=read().get(x['code']);print(x['code'],r.history_dates if r else None,r.current_at if r else None)
