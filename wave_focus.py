"""High-threshold wave watchlist. No orders and no additional market requests."""
import json
import os
from datetime import datetime
from pathlib import Path
from html import escape
from strategy_engine import closed_rows, expected_bar_date, quote_fresh, is_trading_day
from datetime import timedelta

VERSION = 2
_UPGRADE_CACHE = {}


def intraday_start(stock, signal, live, now):
    """A current completed-minute warning, never a daily confirmation."""
    from trial_signals import trading, SLOTS5
    from intraday_trading import latest_slot
    if not trading(now) or not quote_fresh(stock.updated_at,now) or live.get('error'):return None
    stages=(signal.get('position_trend') or {}).get('stages') or {}
    if stages.get('asof')!=expected_bar_date(now) or stages.get('exit_level',0)>=2:return None
    cycle=(signal.get('wave_focus') or {}).get('cycle') or {}
    if stages.get('launch') or cycle.get('state') in ('反弹启动','反弹延续','反弹转弱'):return None
    trigger=float(stages.get('trigger_confirm') or 0)
    frames=(live.get('signal',{}).get('minute_resonance') or {}).get('minute_resonance') or {}
    frame=frames.get('m5') or {};context=frame.get('trade_context') or {};bars=context.get('recent_bars') or [];e=frame.get('entry_evidence') or {}
    stamp=context.get('stamp','');expected=latest_slot(now,SLOTS5)
    if not trigger or stamp!=expected or len(bars)<3:return None
    slots=[now.strftime('%Y%m%d')+x for x in SLOTS5 if now.strftime('%Y%m%d')+x<=expected]
    if [b[0][:12] for b in bars[-3:]]!=slots[-3:]:return None
    if not e.get('available') or e.get('stamp')!=stamp or e.get('volume_ratio',0)<1.2:return None
    last=bars[-1];avg=sum(b[5] for b in bars[:-1])/len(bars[:-1])
    if avg<=0 or last[5]<avg*1.1:return None
    if not (bars[-2][2]>=trigger and last[2]>=trigger and stock.price>=trigger):return None
    if last[2]<=last[1] or (last[2]-last[4])/max(.01,last[3]-last[4])<.65:return None
    if context.get('vwap',0)<=0 or last[2]<=context['vwap']:return None
    return dict(kind='盘中启动预警｜待收盘确认',side='buy',date=now.strftime('%Y%m%d'),level=trigger,invalid=trigger,tier=1,intraday=True,bar_time=stamp,
                reason=f"连续两根已完成5分钟收线守住日线启动门槛 {trigger:.2f}；同时间量比 {e['volume_ratio']:.2f}、局部量比 {last[5]/avg:.2f}；收线在振幅上部且位于分钟均价线上方。不是日线启动确认；跌回门槛或数据失鲜后撤下。")


def calculate(rows, now=None):
    b = closed_rows(rows, now)
    events = []
    if len(b) < 60:
        return dict(version=VERSION, available=False, events=[])
    dates={x[0] for x in b[-60:]}
    day=datetime.strptime(b[-60][0],'%Y%m%d')
    end=datetime.strptime(b[-1][0],'%Y%m%d')
    while day<=end:
        if is_trading_day(day) and day.strftime('%Y%m%d') not in dates:
            return dict(version=VERSION,available=False,events=[],reason='日线存在缺口')
        day+=timedelta(days=1)
    def add(kind, side, i, level, invalid, reason):
        events.append(dict(kind=kind, side=side, date=b[i][0], level=level, invalid=invalid, reason=reason, age=len(b)-1-i))
    pivots = [j for j in range(2, len(b)-2) if b[j][4] < min(b[k][4] for k in (j-2,j-1,j+1,j+2))]
    for i in range(max(40,len(b)-6), len(b)):
        c=b[i][2]; avg=sum(x[5] for x in b[i-5:i])/5
        volume=avg>0 and b[i][5]>=avg*1.3
        lows=[j for j in pivots if j+2<i]
        if len(lows)>=2:
            a,z=lows[-2:]
            high=max(x[3] for x in b[a:z+1])
            if z-a>=5 and b[z][4]>b[a][4] and c>high*1.003 and b[i-1][2]<=high*1.003 and volume:
                add('低点抬高＋突破前高','buy',i,high,b[z][4],'右侧两根日线确认低点；低点抬高，收盘突破两低点间高点0.3%，成交量达到前5日均量1.3倍')
            m20=sum(x[2] for x in b[i-19:i+1])/20
            p20=sum(x[2] for x in b[i-20:i])/20
            # Persistent weakness belongs in the trend column, not a new risk event.
        # Fixed breakout boundary from the 20 sessions preceding the breakout.
        for k in range(max(20,i-15),i-3):
            level=max(x[3] for x in b[k-20:k]); base=sum(x[5] for x in b[k-5:k])/5
            if not (base>0 and b[k][2]>level*1.003 and b[k][5]>=base*1.3):continue
            after=b[k+1:i]
            retest=any(level*.997<=x[4]<=level*1.02 and x[5]<b[k][5]*.8 for x in after)
            top=max(x[3] for x in after)
            if retest and min(x[2] for x in after)>=level*.997 and c>top*1.003 and b[i-1][2]<=top*1.003 and volume:
                add('突破回踩＋放量再上','buy',i,top,min(x[4] for x in after),'放量突破20日高点后，缩量回踩守住突破区；再次放量突破回踩段高点0.3%')
            failed=next((j for j in range(k+1,i-1) if b[j][2]<level*.997),None)
            if failed is not None:
                rebound=b[failed+1:i]
                if rebound and any(x[3]>=level*.99 for x in rebound) and max(x[2] for x in rebound)<level and c<min(x[4] for x in rebound) and c<b[i-1][2]:
                    add('突破失败＋反抽不过','sell',i,level,level,'放量突破后收盘跌回平台，随后反抽接近突破位却未收回，再次跌破反抽低点')
    # Main support: confirmed pullback followed by a break above its prior high.
    for j in pivots:
        if j<20:continue
        low=b[j][4];top=max(x[3] for x in b[j-10:j]);launched=False
        for i in range(j+3,len(b)):
            if not launched:
                if b[i][2]<low:break
                launched=b[i][2]>top*1.003
                continue
            if b[i][2]<low*.997 and b[i-1][2]<low:
                m=sum(x[2] for x in b[i-19:i+1])/20;p=sum(x[2] for x in b[i-20:i])/20
                if len(b)-1-i<3 and b[i][2]<m and b[i-1][2]<p and m<p:
                    add('主要支撑有效跌破','sell',i,low,low,'回踩低点曾支撑后续突破前高；首次连续两日收盘跌破，第二日低0.3%以上，20日线同步转弱')
                break
    # Crosses during the pivot's two right-hand confirmation bars are usable only
    # once divergence itself is confirmed, never backdated to the pivot day.
    from daily_divergence import calculate as divergence_calculate
    for d in divergence_calculate(rows,now).get('events',[]):
        if not d.get('strengthened'):continue
        i=next(j for j,r in enumerate(b) if r[0]==d['signal_date'])
        if len(b)-1-i<3:
            add('底背离＋金叉' if d['side']=='buy' else '顶背离＋死叉',d['side'],i,0,d['pivot_price'],f"背离确认 {d['confirmed_date']}；交叉实际发生 {d['cross_date']}；组合确认 {d['signal_date']}；当前交叉仍有效")
    # Expire after five subsequent bars; daily invalidation must not be undone by recovery.
    valid=[]
    for e in events:
        tail=[x for x in b if x[0]>e['date']]
        if any(x[2]<e['invalid'] if e['side']=='buy' else x[2]>e['invalid'] for x in tail):continue
        if not any(x['kind']==e['kind'] for x in valid):valid.append(e)
        else:
            valid=[x for x in valid if x['kind']!=e['kind']]+[e]
    from wave_cycle import calculate as cycle_calculate
    return dict(version=VERSION,available=True,asof=b[-1][0],events=valid,cycle=cycle_calculate(rows,now))


def select(stock, signal, now=None):
    now=now or datetime.now()
    trading=is_trading_day(now) and '09:30'<=now.strftime('%H:%M')<'15:05'
    if trading and not quote_fresh(stock.updated_at,now):return [],'盘中报价待更新'
    data=signal.get('wave_focus') or {}
    expected=expected_bar_date(now)
    previous=expected_bar_date(now.replace(hour=9,minute=0))
    closing_fallback=not trading and now.strftime('%H:%M')>='15:05' and data.get('asof')==previous
    if not data.get('available') or data.get('version')!=VERSION or (data.get('asof')!=expected and not closing_fallback):return [],'日线组合数据待更新'
    events=[dict(e,tier=0) for e in data.get('events') or [] if e.get('age',99)<3]
    cycle=data.get('cycle') or {}
    dates=cycle.get('bar_dates',[])
    def age(date):return len(dates)-1-dates.index(date) if date in dates else 99
    def event(kind,side,date,level,invalid,reason,tier=0,**extra):
        events.append(dict(kind=kind,side=side,date=date,level=level,invalid=invalid,reason=reason,tier=tier,age=age(date),**extra))
    active=cycle.get('cycle') if cycle.get('state') in ('反弹启动','反弹延续','反弹转弱') else None
    if active:
        note=f"本轮启动 {active['start']}；原突破位 {active['trigger']:.3f}；本轮保护 {active['protect']:.3f}；保护位只上移；"+cycle.get('reason','')
        if cycle.get('state')=='反弹转弱' and cycle.get('weak_age',99)<3:
            event('反弹转弱｜减仓观察','sell',cycle['weak_date'],active['trigger'],float('inf'),note,recovery=active['trigger'],cycle_event=True)
        elif cycle.get('state')!='反弹转弱' and age(active['start'])<3:
            event('近期反弹启动','buy',active['start'],active['trigger'],active['protect'],note,cycle_event=True)
    end=cycle.get('last_exit')
    if not active and end and age(end['end'])<3:
        event('本轮反弹结束','sell',end['end'],end['protect'],float('inf'),f"启动 {end['start']} → 结束 {end['end']}；保护 {end['protect']:.3f}；{end['reason']}；历史确认不会因短暂收回自动撤销",ended=True,old=age(end['end'])>=3)
    import daily_divergence
    d=daily_divergence.evaluate(stock,signal,{},now)
    if d.get('strengthened'):
        if d['side']=='buy' or age(d['cross_date'])<3:
            event('底背离＋金叉' if d['side']=='buy' else '顶背离＋死叉',d['side'],d.get('signal_date',d['cross_date']),0,d['pivot_price'],d['note'])
    stages=(signal.get('position_trend') or {}).get('stages') or {}
    if not active and stages.get('asof')==data['asof']:
        anchor=stages.get('anchor') or {}
        if stages.get('stage')=='企稳确认':
            label='金叉＋企稳观察' if signal.get('macd_golden_cross') else '企稳观察｜等待突破'
            event(label,'buy',data['asof'],stages.get('trigger_confirm',0),anchor.get('low',stages.get('ma5',0)), '企稳证据成立，但尚未完成价格突破；不是反弹启动确认',tier=1)
        elif d.get('side')=='buy' and stages.get('count',0)>=2 and stages.get('ma5_rising'):
            event('底背离修复观察','buy',d['confirmed_date'],stages.get('trigger_confirm',0),d['pivot_price'],'底背离且连续两日站上各自5日线；仍需结构突破确认；'+d['note'],tier=1)
    price=float(stock.price or 0)
    if price<=0:return [],'报价缺失'
    if active and price<active['protect']:
        events=[e for e in events if e['side']!='buy']
        event('反弹结束预警｜盘中破位','sell',data['asof'],active['protect'],float('inf'),'现价低于本轮保护位；仅盘中预警，未确认收盘结束',cycle_event=True)
    events=[e for e in events if (price>=e['invalid'] if e['side']=='buy' else price<=e['invalid'])]
    # Keep mixed evidence visible in the tooltip; confirmed exit wins the headline.
    events.sort(key=lambda e:(not e.get('ended',False),not(e.get('cycle_event') and e['side']=='sell'),e.get('tier',0),-int(e['date'])))
    # A more recent opposite event supersedes older evidence; same-day risk has priority.
    if not events:return [],''
    return events,''


def snapshot(now=None):
    now=now or datetime.now()
    from quant_core import load_stocks
    import watch_live
    base=Path(__file__).resolve().parent/'data'
    stocks=load_stocks(Path(os.environ.get('QUANT_DATA_FILE',base/'stocks.csv')))
    try:cache=json.loads((base/'intraday_signals_cache.json').read_text(encoding='utf8'))
    except (OSError,ValueError):cache={}
    # Consume completed daily computations immediately, without waiting for the full page.
    import swing_points
    for code, (_, value) in list(swing_points._CACHE.items()):
        if value.get('wave_focus',{}).get('version') == VERSION:
            cache[code]=value
    # Upgrade from existing local bars without waiting for a full-page network refresh.
    for stock in stocks:
        signal=cache.get(stock.code) or {}
        if signal.get('wave_focus',{}).get('version')==VERSION:continue
        path=base/'opportunity_bars'/(stock.code+'.json')
        try:
            key=(stock.code,path.stat().st_mtime_ns,expected_bar_date(now))
            upgraded=_UPGRADE_CACHE.get(key)
            if upgraded is None:
                raw=json.loads(path.read_text(encoding='utf8'))
                upgraded=calculate(raw,now)
                if upgraded.get('asof')!=expected_bar_date(now) and now.strftime('%H:%M')>='15:05':
                    upgraded=calculate(raw,now.replace(hour=14,minute=59))
                if len(_UPGRADE_CACHE)>200:_UPGRADE_CACHE.clear()
                _UPGRADE_CACHE[key]=upgraded
            cache[stock.code]=dict(signal,wave_focus=upgraded)
        except (OSError,ValueError):pass
    with watch_live._lock: live_state=dict(watch_live._state);quotes={c:dict(v.get('quote') or {}) for c,v in live_state.items() if not v.get('error')}
    items=[]; missing=0; seen=set();basis=set()
    for stock in sorted(stocks,key=lambda s:not s.holding):
        if stock.code in seen:continue
        seen.add(stock.code)
        q=quotes.get(stock.code,{})
        if q.get('updated_at','')>str(stock.updated_at or ''):
            stock.price=q.get('price',stock.price);stock.updated_at=q['updated_at']
        if not (is_trading_day(now) and '09:30'<=now.strftime('%H:%M')<'15:05') and float(stock.price or 0)<=0:
            daily_cycle=(cache.get(stock.code,{}).get('wave_focus') or {}).get('cycle') or {}
            stock.price=daily_cycle.get('close',0)
            stock.updated_at=str(daily_cycle.get('asof',''))+' 收盘参考'
        events,error=select(stock,cache.get(stock.code,{}),now)
        warning=intraday_start(stock,cache.get(stock.code,{}),live_state.get(stock.code,{}),now) if not error else None
        if warning and not any(e['side']=='sell' for e in events):events=[warning]+events
        missing+=bool(error)
        if not error:basis.add(cache.get(stock.code,{}).get('wave_focus',{}).get('asof',''))
        if not events:continue
        e=events[0]; holding=bool(stock.holding)
        action=('本轮结束｜核对退出安排' if e.get('ended') else '减仓观察｜核对价格结构') if holding else '暂缓入场｜等待修复'
        if e.get('old'):action='此前已结束｜持仓风险待核对'
        if e['side']=='buy':
            action='积极观察｜等待入场确认' if e.get('tier')==1 else '积极确认｜核对入场位置'
            if e.get('intraday'):action='盘中量价增强｜等待收盘确认'
            if e['level'] and stock.price>e['level']*1.03:action='积极信号｜偏离触发位，等待回踩'
        if any(x['side']!=e['side'] for x in events):action+='｜存在反向证据'
        items.append(dict(code=stock.code,name=stock.name,holding=holding,side=e['side'],kind=e['kind'],date=e['date'],action=action,note='；'.join(x['kind']+'：'+x['reason'] for x in events)+'；报价 '+str(stock.updated_at),risk=e.get('ended',False),tier=e.get('tier',0),old=e.get('old',False),intraday=e.get('intraday',False),quote_time=str(stock.updated_at),bar_time=e.get('bar_time','')))
    items.sort(key=lambda x:(x['old'],not x['risk'],x['tier'],not x['holding'],-int(x['date']),x['code']))
    asof=' / '.join(sorted(basis)) or expected_bar_date(now)
    if basis and basis!={expected_bar_date(now)}:asof+='（今日收盘日线待齐，保留已确认结果）'
    return dict(items=items,missing=missing,total=len(seen),asof=asof,checked_at=now.strftime('%Y-%m-%d %H:%M:%S'))


SHELL="""<section id='wave-focus-panel'><header><h3>当日波段重点观察 <small>反弹周期 · 确认 / 观察</small></h3><span title='优先近期3个交易日的启动、转弱和结束；积极观察单独标注。旧弱势不反复置顶，日线确认不等于当日买卖指令。'>入榜规则 ⓘ</span></header><nav><button type='button' data-focus-filter='all'>全部</button><button type='button' data-focus-filter='holding'>持仓</button><button type='button' data-focus-filter='watch'>自选</button></nav><div class='wf-columns'><section><h4 class='wf-buy'>积极方向 <span data-wf-count='buy'></span></h4><div data-wf-list='buy'>正在读取组合信号…</div></section><section><h4 class='wf-sell'>风险方向 <span data-wf-count='sell'></span></h4><div data-wf-list='sell'>正在读取组合信号…</div></section></div><footer data-wf-health>日线确认 · 盘中复核有效性</footer></section>"""
STYLE="""<style>#wave-focus-panel{border:1px solid #dce5ef;border-radius:9px;margin:14px 0 20px;padding:14px;background:white;font-size:13px}#wave-focus-panel header{display:flex;justify-content:space-between;gap:12px;align-items:center}#wave-focus-panel h3{margin:0;font-size:17px}#wave-focus-panel small,#wave-focus-panel header>span{font-size:12px;color:#73839a;font-weight:normal}#wave-focus-panel nav{display:flex;gap:5px;margin:10px 0}#wave-focus-panel button{padding:4px 12px;border:0;background:#f1f5fa;color:#47617f;border-radius:4px;cursor:pointer}#wave-focus-panel button[aria-pressed=true]{background:#e5edff;color:#245bca}.wf-columns{display:grid;grid-template-columns:1fr 1fr;gap:24px}.wf-columns h4{margin:0;padding:6px 0;border-bottom:1px solid #e4ebf3}.wf-buy{color:#dc2626}.wf-sell{color:#15803d}.wf-item{padding:10px 0;border-bottom:1px solid #edf1f5}.wf-item>div{margin-top:3px}.wf-item .wf-source{float:right;color:#64748b;font-size:12px}.wf-item small{margin-left:8px}#wave-focus-panel footer{font-size:12px;color:#78879c;margin-top:10px}.wf-empty{padding:15px 0;color:#78879c}@media(max-width:700px){.wf-columns{grid-template-columns:1fr;gap:10px}}</style>"""
SCRIPT="""<script>(()=>{if(window.waveFocusTimer)return;let data=null,filter='all',busy=false;const expanded={buy:false,sell:false};const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));function render(){const p=document.getElementById('wave-focus-panel');if(!p||!data)return;p.querySelectorAll('[data-focus-filter]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.focusFilter===filter)));['buy','sell'].forEach(side=>{const rows=data.items.filter(x=>x.side===side&&(filter==='all'||x.holding===(filter==='holding')));p.querySelector('[data-wf-count='+side+']').textContent=rows.length+'只';p.querySelector('[data-wf-list='+side+']').innerHTML=(expanded[side]?rows:rows.slice(0,3)).map(x=>'<article class="wf-item" title="'+esc(x.note)+'"><b>'+esc(x.name)+'</b><small>'+esc(x.code)+'</small><span class="wf-source">'+(x.holding?'持仓':'自选')+'</span><div class="wf-'+side+'"><b>'+esc(x.kind)+'</b></div><div>'+esc(x.action)+'</div><small>'+(x.intraday?'盘中预警：':'日线确认：')+esc(x.date)+' · 依据 ⓘ</small><div style="font-size:11px;color:#73839a">行情：'+esc(x.quote_time)+(x.intraday?' · 5分钟收线：'+esc(x.bar_time):'')+'</div></article>').join('')||'<div class="wf-empty">已核验股票中暂无符合门槛的组合信号</div>';if(rows.length>3)p.querySelector('[data-wf-list='+side+']').insertAdjacentHTML('beforeend','<button type="button" data-wf-expand="'+side+'" aria-expanded="'+expanded[side]+'" style="margin-top:8px">'+(expanded[side]?'收起，仅显示3只':'展开其余 '+(rows.length-3)+' 只')+'</button>');});p.querySelector('[data-wf-health]').textContent='日线依据 '+data.asof+' · 核对 '+data.checked_at+(data.missing?' · '+data.missing+'/'+data.total+'只数据待更新，未纳入重点榜':' · 数据核验完成');}document.addEventListener('click',e=>{const toggle=e.target.closest('[data-wf-expand]');if(toggle){const side=toggle.dataset.wfExpand;expanded[side]=!expanded[side];render();return;}const b=e.target.closest('[data-focus-filter]');if(b){filter=b.dataset.focusFilter;expanded.buy=false;expanded.sell=false;render();}});async function update(){if(busy||document.hidden)return;busy=true;try{const r=await fetch('/api/wave-focus',{cache:'no-store'});if(!r.ok)throw Error();data=await r.json();render();}catch(e){const p=document.querySelector('[data-wf-health]');if(p)p.textContent='组合信号更新失败，暂停展示旧榜单';document.querySelectorAll('[data-wf-list]').forEach(x=>x.textContent='等待数据恢复');}finally{busy=false;}}window.waveFocusTimer=setInterval(update,15000);update();})();</script>"""
