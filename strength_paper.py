"""Separate paper-trading ledger; never writes to actual holdings."""
import json, threading, uuid, os
from pathlib import Path
from html import escape
from triple_volume_holdings import positive, trade_date, now_local

FILE=Path(__file__).resolve().parent/'data/strength_paper.json'
LOCK=threading.RLock()
WAKE=threading.Event()

def save(d):
    FILE.parent.mkdir(parents=True,exist_ok=True)
    tmp=FILE.with_suffix('.tmp');tmp.write_text(json.dumps(d,ensure_ascii=False,allow_nan=False),encoding='utf8');os.replace(tmp,FILE)

def adapt(p,bars):
    """Freeze known signal-day structure, never use later prices for entry risk."""
    anchor=next((b for b in bars if b[0]==p['signal_date']),None)
    p.setdefault('initial_qty',p['original_qty'])
    p.update(closed=p['qty']==0,strategy='setup',strategy_name='持续走强 · 模拟')
    p.setdefault('analysis',{})
    p.setdefault('version',1)
    p.setdefault('sector','待同步')
    p.setdefault('entry','模拟买入')
    p.setdefault('entry_timing','模拟记录；不代表实际成交')
    p.setdefault('created_at',now_local().isoformat(timespec='seconds'))
    p.setdefault('tracking_start',max(p['date'],p['signal_date']))
    if anchor:
        p.setdefault('signal_close',anchor[4])
        p.setdefault('initial_stop',anchor[3])
        p.setdefault('stop',p['initial_stop'])
        p.setdefault('stop_basis','启动日最低价（固定结构失效参考）')
    return p

def read():
    if not FILE.exists():return {'lots':[],'requests':[]}
    try:
        d=json.loads(FILE.read_text(encoding='utf8'))
        if not isinstance(d['lots'],list) or not isinstance(d['requests'],list):raise ValueError()
        return d
    except (OSError,ValueError,KeyError,TypeError) as exc:raise ValueError('模拟仓记录无法读取，未覆盖原文件') from exc

def transact(action,v):
    with LOCK:
        d=read();token=v.get('token','')
        if not token:raise ValueError('请刷新页面后重新提交')
        if token in d['requests']:return
        price=positive(v.get('price'));q=positive(v.get('qty'))
        if not q.is_integer():raise ValueError('股数必须为整数')
        qty=int(q);day=trade_date(v.get('date'))
        if action=='add':
            import regulatory_filter as regulation
            state=regulation.read()
            if not regulation.fresh(state):raise ValueError('今日监管名单尚未核验，请稍后重试')
            if v.get('code') in regulation.active(state):raise ValueError('该股票处于重点监控期，已暂停推荐及新增模拟仓')
            if qty%100:raise ValueError('模拟买入请使用100股的整数倍')
            import sustained_strength
            p=next((p for p in sustained_strength.read().get('items',[]) if p['code']==v.get('code')),None)
            if not p:raise ValueError('候选已更新，请刷新页面后重试')
            if day<p['signal_date']:raise ValueError('模拟买入日期不能早于启动日')
            d['lots'].append(dict(id=str(uuid.uuid4()),code=p['code'],name=p['name'],signal_date=p['signal_date'],date=day,cost=price,qty=qty,original_qty=qty,sales=[]))
        elif action=='sell':
            lot=next((p for p in d['lots'] if p['id']==v.get('id')),None)
            if not lot or qty>lot['qty']:raise ValueError('可卖股数不足')
            if day<=lot['date']:raise ValueError('模拟A股遵循T+1，请选择买入日之后的交易日')
            if lot['sales'] and day<lot['sales'][-1]['date']:raise ValueError('卖出日期不能早于上一笔卖出')
            lot['qty']-=qty;lot['sales'].append(dict(date=day,price=price,qty=qty))
        else:raise ValueError('不支持的操作')
        d['requests'].append(token)
        FILE.parent.mkdir(parents=True,exist_ok=True)
        temp=FILE.with_suffix('.tmp');temp.write_text(json.dumps(d,ensure_ascii=False,allow_nan=False),encoding='utf8');os.replace(temp,FILE)
    WAKE.set()

def fields(default_price=''):
    today=now_local().strftime('%Y-%m-%d')
    return f"<label>模拟价格（元）<input name='price' type='number' min='0.001' step='0.001' value='{escape(str(default_price),quote=True)}' oninput=\"this.dataset.edited='1'\" required></label><label>股数<input name='qty' type='number' min='1' step='1' required></label><label>模拟日期<input name='date' type='date' value='{today}' max='{today}' required></label>"

def hidden(k,v):return f"<input type='hidden' name='{k}' value='{escape(str(v),quote=True)}'>"

def add_form(p):
    ident='paper-'+uuid.uuid4().hex
    click=f"""const d=document.getElementById('{ident}'),p=d.querySelector('[name=price]'),n=d.querySelector('[data-quote-note]');d.showModal();
const request=String(Date.now());d.dataset.quoteRequest=request;p.dataset.edited='';n.textContent='正在获取最新报价；当前暂填参考收盘价，可手动修改。';
fetch('/api/strength-paper/quote?code={p['code']}',{{cache:'no-store'}}).then(r=>r.json()).then(q=>{{
if(!d.open||d.dataset.quoteRequest!==request)return;
if(!(q.price>0))throw Error('missing');
if(!p.dataset.edited)p.value=q.price;
n.textContent='最新可用报价 '+q.price+' 元（'+q.updated_at+'）'+(p.dataset.edited?'；保留你的手动价格。':'；已自动填入，可修改。');
}}).catch(()=>{{if(d.open&&d.dataset.quoteRequest===request)n.textContent='最新报价暂不可用；参考收盘 {p['close']:.2f} 元（{p['date']}），请核实价格。';}});"""
    return (f"<button type='button' onclick=\"{escape(click,quote=True)}\">计入模拟仓</button>"
            f"<dialog id='{ident}' class='tv-buy-dialog'><h3>模拟买入 · {escape(p['name'])}</h3><p>仅用于练习，不会下单。</p><p data-quote-note>参考收盘 {p['close']:.2f} 元（{p['date']}）</p>"
            "<form class='tv-buy-form' style='display:grid;gap:10px' method='post' action='/api/strength-paper/add'>"+hidden('code',p['code'])+hidden('token',uuid.uuid4())+fields(f"{p['close']:.3f}")+
            "<small>买入股数须为100股整数倍；不计手续费、滑点，不校验涨跌停成交可行性。</small><button>保存模拟买入</button><button type='button' onclick=\"this.closest('dialog').close()\">取消</button></form></dialog>")

def refresh_once():
    import copy
    import opportunity_holdings as common
    from bottom_volume import _closed_bars
    from live_quotes import fetch_realtime_quotes
    from intraday_points import _fetch_bars
    with LOCK:lots=copy.deepcopy(read()['lots'])
    active=[p for p in lots if p['qty']>0]
    if not active:return
    quotes=fetch_realtime_quotes(list({p['code'] for p in active}))
    for lot in active:
        try:
            bars=_closed_bars(lot['code']);adapt(lot,bars)
            if 'stop' not in lot:continue
            try:minutes=_fetch_bars(lot['code'],'m5')
            except Exception:minutes=[]
            result=common.analyze_lot(lot,bars,quotes.get(lot['code']),minute_rows=minutes)
            prior=lot.get('analysis',{})
            if prior.get('exit_date') and not result.get('exit_date'):
                result.update(exit_date=prior['exit_date'],status='退出条件触发',tone='down',reason='此前退出确认仍有效；'+result['reason'])
            with LOCK:
                d=read();current=next((x for x in d['lots'] if x['id']==lot['id']),None)
                if current is None or current['qty']!=lot['qty'] or current['sales']!=lot['sales']:continue
                current.update(lot);current['analysis']=result
                current['stop']=max(lot['stop'],result['stop']);save(d)
        except Exception as exc:print('paper refresh',lot['code'],str(exc))

def snapshot():
    import copy,strategy_engine as engine
    with LOCK:d=copy.deepcopy(read())
    for lot in d['lots']:
        try:
            rows=engine.closed_rows(json.loads((FILE.parent/'opportunity_bars'/f"{lot['code']}.json").read_text(encoding='utf8')))
            bars=[(b[0],b[1],b[3],b[4],b[2],b[5]) for b in rows]
        except (OSError,ValueError):bars=[]
        adapt(lot,bars)
        # No invented protective price if source history is unavailable.
        if 'stop' not in lot:lot.update(stop=0,stop_basis='结构数据待核验')
        a=lot['analysis']
        if not a and bars:a.update(price=bars[-1][4],price_time=bars[-1][0]+' 收盘',status='数据待确认',tone='neutral',reason='等待统一持仓规则核验')
        try:a['stale']=(now_local()-__import__('datetime').datetime.fromisoformat(a['checked_at'])).total_seconds()>600
        except (KeyError,ValueError):a['stale']=True
    return d

def render():
    import re
    import opportunity_holdings_view as shared
    try:d=snapshot()
    except ValueError as exc:return "<section id='strength-paper'><p>"+escape(str(exc))+'</p></section>'
    html=shared.render(d)
    import regulatory_filter as regulation
    blocked=regulation.active()
    warnings=[p for p in d['lots'] if p['qty']>0 and p['code'] in blocked]
    if warnings:
        html=html.replace('</h3>','</h3><p class="status-down">监管风险提示：'+escape('、'.join(p['name']+' '+p['code'] for p in warnings))+'处于重点监控期；已有记录保留，可记录减仓或清仓。</p>',1)
    html=html.replace('opportunity-holdings','strength-paper').replace('opportunityHoldingsRefresh','strengthPaperRefresh')
    html=html.replace('突破 / 反转持仓','持续走强 · 模拟持仓').replace('蓄势突破 <b>','持续走强 <b>')
    html=re.sub(r'　低位反转 <b>\d+</b> 笔','',html)
    html=html.replace('专属持仓 · 离榜仍跟踪 · 与普通、三倍量持仓独立','模拟练习 · 离榜仍跟踪 · 与其他持仓账本独立 · 每分钟核验')
    html=html.replace('录入时策略失效价','启动日最低价固定失效参考')
    html=html.replace('本区保护位为录入时固定失效价','本区初始失效价采用启动日最低价并固定保存；波段保护复用突破持仓规则')
    html=html.replace('实际成交','模拟成交').replace('按券商成交记录填写','填写模拟成交记录').replace('实际卖出价','模拟卖出价').replace('保存已成交卖出','保存模拟卖出')
    html=html.replace('在上方两个推荐榜中','在上方持续走强观察池中').replace('点击「计入持仓」','点击「计入模拟仓」')
    html=html.replace('失效参考 <b class=\'status-down\'>0.00</b>','失效参考 待核验')
    return html

def start():
    def work():
        while True:
            WAKE.clear()
            try:refresh_once()
            except Exception as exc:print('paper holdings',str(exc))
            WAKE.wait(60)
    threading.Thread(target=work,name='strength-paper',daemon=True).start()
