"""Daily trend watchlist. Membership is independent of entry suitability."""
import json
import threading
import time
from pathlib import Path
from datetime import datetime
from statistics import mean
from html import escape
from concurrent.futures import ThreadPoolExecutor
import strategy_engine as engine

ROOT = Path(__file__).resolve().parent
FILE = ROOT / 'data/sustained_strength.json'

SORT_CLICK = """const th=this.closest('th'),table=th.closest('table'),body=table.tBodies[0],key=this.dataset.key;
const asc=th.getAttribute('aria-sort')!=='ascending';
const rows=Array.from(body.rows).filter(r=>r.hasAttribute('data-close'));
rows.sort((a,b)=>{const x=a.dataset[key],y=b.dataset[key];
const xv=x===''?NaN:Number(x),yv=y===''?NaN:Number(y);
if(!Number.isFinite(xv))return Number.isFinite(yv)?1:0;
if(!Number.isFinite(yv))return -1;
return asc?xv-yv:yv-xv;});
rows.forEach(r=>body.appendChild(r));
table.querySelectorAll('th[aria-sort]').forEach(h=>{h.setAttribute('aria-sort','none');h.querySelector('[data-arrow]').textContent='↕';});
th.setAttribute('aria-sort',asc?'ascending':'descending');
this.querySelector('[data-arrow]').textContent=asc?'↑':'↓';"""

def sort_header(label,key):
    return (f"<th aria-sort='none'><button type='button' data-key='{key}' "
            "style='border:0;background:transparent;color:inherit;font:inherit;font-weight:700;padding:4px 6px;cursor:pointer;white-space:nowrap' "
            f"title='点击切换升序／降序' onclick=\"{escape(SORT_CLICK,quote=True)}\">"
            f"{label} <span data-arrow aria-hidden='true'>↕</span></button></th>")

def analyze(rows, benchmark, previous=None):
    a=engine.normalize(rows)
    if len(a)<80:return None
    c=[r[2] for r in a];v=[r[5] for r in a]
    start=None
    last_start=None
    # Preserve a live cycle's original signal; a broken cycle may start afresh.
    if previous and previous.get('state')!='趋势转弱':
        start=next((i for i,r in enumerate(a) if r[0]==previous['signal_date']),None)
    for i in range(60,len(a)):
        if start is not None:
            if i>start and c[i]<mean(c[i-19:i+1]) and c[i-1]<mean(c[i-20:i]):last_start=start;start=None
            else:continue
        pre=c[max(0,i-250):i]
        pct=sum(x<pre[-1] for x in pre)/len(pre)*100
        if (c[i]>max(r[3] for r in a[i-20:i]) and c[i]/c[i-1]>=1.03
                and v[i]>=2*mean(v[i-5:i])>0 and pct<=60):start=i
    cycle_broken=start is None
    if start is None:
        if previous and last_start is not None:start=last_start
        else:return None
    ma5=mean(c[-5:]);ma10=mean(c[-10:]);ma20=mean(c[-20:])
    rising=ma20>mean(c[-25:-5])
    dd=(c[-1]/max(c[-20:])-1)*100
    bm={r[0]:r[2] for r in engine.normalize(benchmark)}
    relative=((c[-1]/c[-11]-1)-(bm[a[-1][0]]/bm[a[-11][0]]-1))*100 if a[-1][0] in bm and a[-11][0] in bm else None
    atr=mean(max(a[j][3]-a[j][4],abs(a[j][3]-c[j-1]),abs(a[j][4]-c[j-1])) for j in range(len(a)-14,len(a)))
    broken=cycle_broken or (c[-1]<ma20 and c[-2]<mean(c[-21:-1]))
    strong=c[-1]>ma10>ma20 and rising and dd>=-10 and relative is not None and relative>=5
    state='趋势转弱' if broken else '加速偏离' if strong and c[-1]-ma10>2*atr else '持续走强' if strong else '回踩观察' if c[-1]<ma10 and c[-1]>=ma20 and rising else '启动待确认'
    return dict(signal_date=a[start][0],signal_price=c[start],volume_ratio=v[start]/mean(v[start-5:start]),date=a[-1][0],close=c[-1],ma5=ma5,ma10=ma10,ma20=ma20,atr=atr,relative=relative,drawdown=dd,state=state,age=len(a)-1-start,gain=(c[-1]/c[start]-1)*100)

def read():
    try:return json.loads(FILE.read_text(encoding='utf8'))
    except (OSError,ValueError):return {}

def refresh():
    from live_quotes import _history
    from opportunity_service import universe
    day=engine.expected_bar_date()
    old=read();prior={p['code']:p for p in old.get('items',[])}
    from indices import _fetch_history
    benchmark=_fetch_history('sh000300')
    benchmark=[r for r in benchmark if str(r[0]).replace('-','')<=day]
    names={p['code']:p['name'] for p in universe()};seeds={};scanned=0
    for f in (ROOT/'data/opportunity_bars').glob('*.json'):
        if f.stem not in names:continue
        try:
            rows=json.loads(f.read_text(encoding='utf8'));rows=[r for r in rows if r[0]<=day]
            p=analyze(rows,benchmark,prior.get(f.stem));scanned+=1
            if p and p['state']!='趋势转弱':seeds[f.stem]=p
        except (ValueError,IndexError,TypeError):continue
    for code,p in prior.items():
        if code in names and p['state']!='趋势转弱':seeds.setdefault(code,p)
    # Bounded verification per refresh; disclose scope and leave unverified rows out.
    codes=sorted(seeds,key=lambda code:(code not in prior,-seeds[code]['gain']))[:100]
    def one(code):
        try:
            try:rows=json.loads((ROOT/'data/opportunity_bars'/f'{code}.json').read_text(encoding='utf8'))
            except (OSError,ValueError):rows=[]
            rows=[r for r in rows if str(r[0]).replace('-','')<=day]
            normalized=engine.normalize(rows)
            if not normalized or normalized[-1][0]!=day:
                rows=[r for r in _history(code) if str(r[0]).replace('-','')<=day]
            p=analyze(rows,benchmark,prior.get(code))
            if p and p['date']==day:return dict(p,code=code,name=names[code])
        except Exception:pass
        return None
    with ThreadPoolExecutor(max_workers=10) as pool:results=list(pool.map(one,codes))
    items=[p for p in results if p]
    order={'持续走强':0,'加速偏离':1,'回踩观察':2,'启动待确认':3,'趋势转弱':4}
    items.sort(key=lambda p:(order[p['state']],-(p['relative'] if p['relative'] is not None else -999)))
    state=dict(day=day,updated_at=datetime.now().isoformat(timespec='seconds'),scanned=scanned,seeds=len(seeds),requested=len(codes),verified=len(items),unverified=len(codes)-len(items),items=items)
    import tempfile,os
    with tempfile.NamedTemporaryFile('w',encoding='utf8',dir=FILE.parent,delete=False) as f:
        json.dump(state,f,ensure_ascii=False);temporary=f.name
    os.replace(temporary,FILE)
    return state

def render():
    from strength_concepts import enrich
    s=read();items=enrich(s.get('items',[]));day=engine.expected_bar_date()
    import regulatory_filter as regulation
    regulatory_state=regulation.read();blocked=regulation.active(regulatory_state)
    removed=[p for p in items if p['code'] in blocked]
    items=regulation.eligible(items)
    esc=lambda x:escape(str(x))
    out=["<section id='sustained-strength' class='opportunity-group'><h3>放量启动 · 持续走强观察池</h3>",
         "<style>#sustained-strength .opportunity-scroll{overflow-x:auto;max-width:100%}#sustained-strength .opportunity-scroll>table{table-layout:auto;width:100%;min-width:1400px}#sustained-strength .opportunity-scroll>table>thead>tr>th,#sustained-strength .opportunity-scroll>table>tbody>tr>td{white-space:nowrap;word-break:normal;overflow-wrap:normal}#sustained-strength .opportunity-scroll>table>tbody>tr>td>button{white-space:nowrap;min-width:108px}#sustained-strength .strength-theme-details{width:260px;max-width:260px;white-space:normal;overflow-wrap:anywhere;word-break:normal;line-height:1.6}#sustained-strength dialog{white-space:normal}</style>",
         '<p>保留有效启动日；上涨进入历史高位不自动删除。观察名单不等于买入建议，追高与回踩单独标记。</p>',
         f"<p>日线 {esc(s.get('day','待更新'))} · 扫描本地历史 {s.get('scanned',0)}只 · 候选 {s.get('seeds',0)}只 · 本轮复核 {s.get('verified',0)}/{s.get('requested',0)}只 · 未确认 {s.get('unverified',0)}只 · 主表最多20只</p>"]
    known=sum(p['concept_count'] is not None for p in items)
    out.append('<p>重点监控过滤：'+('已剔除 '+str(len(removed))+' 只处于监控期的候选。' if regulation.fresh(regulatory_state) else '今日名单尚未核验，推荐暂缓展示。')+'名单来源：东方财富重点监控池（第三方汇总，非交易所完整名单）；更新 '+esc(regulatory_state.get('updated_at','待同步'))+'。监控起止日均计入。</p>')
    if removed:
        out.append('<details><summary>监管过滤记录</summary>'+''.join('<p>'+esc(p['name'])+' '+p['code']+'：'+blocked[p['code']]['start']+' 至 '+blocked[p['code']]['end']+'</p>' for p in removed)+'</details>')
    out.append(f'<p>默认按技术面排序：趋势状态优先，同状态按10日领先指数从高到低排列。题材仅作展示，不参与默认排名；已获取 {known}/{len(items)} 只，历史缓存标明日期。排除市值风格、估值、基金增减仓、股东背景、指数及行情统计标签；保留产业、技术、政策事件类题材。</p>')
    if s.get('day')!=day:out.append('<p>当前为历史快照，等待最新收盘日核验，不作为当期确认。</p>')
    out.append('<details><summary>筛选规则与数据口径</summary><p>启动：突破前20日最高价、涨幅≥3%、量≥前5日均量2倍、启动前历史分位≤60%。持续强势：收盘&gt;MA10&gt;MA20、MA20较5日前上升、距20日最高收盘回撤≤10%、10日涨幅领先沪深300至少5个百分点。高出MA10超过2倍ATR14标记加速。连续两日收盘低于MA20标记转弱。资金不作硬门槛，本表资金未核验。仅覆盖本地历史有记录的主板股票，每轮最多复核100只；初次启动日期从可用历史重建，后续保留同一有效周期。概念来源为东方财富板块归属，按现有接口约定排除前三个行业层级，再过滤指数成分、融资融券、持仓统计、地区及交易风格标签，名称去重后计数。非当日热门概念统计。趋势状态不是持仓止损指令。</p></details>')
    from strength_paper import add_form
    def table(rows):
        headers=''.join(sort_header(label,key) for label,key in [('收盘','close'),('启动后涨幅','gain'),('10日领先指数','relative'),('距20日高点','drawdown')])
        h=['<div class="opportunity-scroll"><table><thead><tr><th>股票</th><th>启动日 / 量倍数</th><th>状态</th>'+sort_header('题材叠加','concepts')+headers+'<th>MA10 / MA20</th><th>操作</th></tr></thead><tbody>']
        for p in rows:
            rel='待核验' if p['relative'] is None else f"{p['relative']:+.1f}个百分点"
            attrs=' '.join(f"data-{k}='{esc(p[k]) if p[k] is not None else ''}'" for k in ('close','gain','relative','drawdown'))
            attrs+=f" data-concepts='{p['concept_count'] if p['concept_count'] is not None else ''}'"
            names='、'.join(p['concepts']) or '暂无明确题材标签'
            concept=('<b>'+str(p['concept_count'])+'个</b><details><summary>查看题材</summary><div class="strength-theme-details">'+esc(names)+'</div></details><small>'+esc(p['concept_date'])+(' · 缓存待更新' if p['concept_stale'] else '')+'</small>') if p['concept_count'] is not None else '待同步'
            h.append(f"<tr {attrs}><td>{esc(p['name'])}<br>{p['code']}</td><td>{p['signal_date']}<br>{p['volume_ratio']:.2f}倍</td><td>{p['state']}</td><td>{concept}</td><td>{p['close']:.2f}</td><td>{p['gain']:+.1f}%</td><td>{rel}</td><td>{p['drawdown']:.1f}%</td><td>{p['ma10']:.2f} / {p['ma20']:.2f}</td><td>{add_form(p)}</td></tr>")
        if not rows:h.append('<tr><td colspan="10">暂无符合此状态的股票；扫描结果以页面标注日期和覆盖范围为准。</td></tr>')
        return ''.join(h)+'</tbody></table></div>'
    out.append(table([p for p in items if p['state'] in ('持续走强','加速偏离')][:20]))
    remaining=[p for p in items if p['state'] in ('持续走强','加速偏离')][20:]
    out.append(f'<details><summary>其余强势候选（{len(remaining)}只）</summary>'+table(remaining)+'</details>')
    other=[p for p in items if p['state'] not in ('持续走强','加速偏离')]
    out.append(f'<details><summary>启动待确认 / 回踩 / 转弱（{len(other)}只）</summary>'+table(other)+'</details></section>')
    import strength_paper
    return ''.join(out)+strength_paper.render()

def start():
    def work():
        while True:
            try:refresh()
            except Exception as exc:print('sustained-strength',type(exc).__name__,str(exc))
            time.sleep(900)
    threading.Thread(target=work,daemon=True,name='sustained-strength').start()
