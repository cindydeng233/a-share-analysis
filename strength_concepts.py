"""Full topic lists for the strength watchlist; independent of compact two-tag UI."""
import json,time,threading,os
from pathlib import Path
import concept_tags

FILE=Path(__file__).resolve().parent/'data/strength_concepts.json'
EXCLUDE=('融资','股通','指数','成份','成分','沪深300','上证','深证','中证','MSCI','富时','标普','标准普尔','罗素','QFII','重仓','增持','持股','新进','昨日','连板','涨停','跌停','新高','新低','换手','高振幅','高贝塔','低贝塔','百元股','低价股','破净','破发','IPO','注册制','次新','新股','AB股','AH股','B股','H股','证金','转债','可转债','预增','预减','预亏','扭亏','中报','年报','季报','分红','回购','央企','国企','国资','参股','股权','送转')
REGIONS=set('北京 天津 河北 山西 内蒙古 辽宁 吉林 黑龙江 上海 江苏 浙江 安徽 福建 江西 山东 河南 湖北 湖南 广东 广西 海南 重庆 四川 贵州 云南 西藏 陕西 甘肃 青海 宁夏 新疆 深圳'.split())
EXCLUDE += ('高市盈率','题材股','反转股','最近多板','东方财富热股')
EXCLUDE += ('大盘','中盘','小盘','微盘','市盈率','市净率','基金增仓','基金减仓',
            '外资背景','行业龙头','央视','价值股','成长股','高成长股','周期股',
            '权重股','红利股','微利股','超跌股','连续亏损','破增发价','GDR','超级品牌')

def topics(raw):
    # This source places three industry levels before thematic memberships.
    return list(dict.fromkeys(n.strip() for n in raw[3:] if n.strip() and n.strip() not in REGIONS and not any(x in n for x in EXCLUDE+concept_tags.GENERIC_PARTS)))

def read():
    try:return json.loads(FILE.read_text(encoding='utf8'))
    except (OSError,ValueError):return {}

def enrich(items):
    saved=read();fallback=concept_tags._read_cache();out=[]
    for p in items:
        p=dict(p);entry=saved.get(p['code'],{})
        if not entry.get('all_tags'):entry=fallback.get(p['code'],{})
        raw=entry.get('all_tags') or []
        p['concepts']=topics(raw)
        p['concept_count']=len(p['concepts']) if raw else None
        p['concept_date']=entry.get('updated_at','')
        p['concept_stale']=time.time()-float(entry.get('fetched_ts',0) or 0)>=86400
        out.append(p)
    # Preserve the scanner's technical ordering, including missing concept data.
    return out

def refresh(budget=50):
    from sustained_strength import read as pool
    saved=read();deadline=time.monotonic()+budget
    codes=[p['code'] for p in pool().get('items',[])]
    codes.sort(key=lambda c:float(saved.get(c,{}).get('attempted',0)))
    for code in codes:
        if time.monotonic()>deadline:break
        entry=saved.get(code,{})
        if time.time()-float(entry.get('fetched_ts',0))<86400:continue
        if time.time()-float(entry.get('attempted',0))<900:continue
        try:
            item=concept_tags._fetch_one(code)
            if item.get('all_tags'):entry=item
        except Exception:pass
        entry['attempted']=time.time();saved[code]=entry
        tmp=FILE.with_suffix('.tmp');tmp.write_text(json.dumps(saved,ensure_ascii=False),encoding='utf8');os.replace(tmp,FILE)
        time.sleep(1.1)

def start():
    def work():
        while True:
            try:refresh()
            except Exception as exc:print('strength concepts',str(exc))
            time.sleep(15)
    threading.Thread(target=work,name='strength-concepts',daemon=True).start()
