import holdings_intraday_exit
"""Compact strategy holdings UI. Forms record executed trades, never place orders."""
import html
import math
import uuid
import holdings_returns_view as returns
from datetime import datetime
import triple_volume_holdings as holdings


def esc(value):
    return html.escape(str(value), quote=True)


def hidden(key, value):
    return f"<input type='hidden' name='{key}' value='{esc(value)}'>"


BUY_AMOUNT_INPUT = """const f=this,p=f.elements.price,q=f.elements.qty,b=f.querySelector('[data-buy-budget]'),o=f.querySelector('[data-buy-estimate]');
const price=Number(p.value),budget=Number(b.value);
if(event.target===q)f.dataset.quantityMode='manual';
if(event.target===b)f.dataset.quantityMode='budget';
if((event.target===b||event.target===p)&&f.dataset.quantityMode==='budget'){
 q.value=price>0&&budget>0?String(Math.floor((budget*1000+0.000001)/(Math.round(price*1000)*100))*100):'';
}
const qty=Number(q.value);
o.textContent=price>0&&qty>0?'预计用款 '+(Math.round(price*1000)*qty/1000).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})+' 元（不含费用）':budget>0&&price>0?'金额不足买入100股':budget>0?'请先填写成交单价':'输入金额和单价，按100股向下取整；股数可手动修改';
"""


def add_form(p):
    dialog_id = 'tv-buy-'+str(uuid.uuid4())
    try:
        price = float(p.get('price') or 0)
        default_price = f'{price:.3f}'.rstrip('0').rstrip('.') if math.isfinite(price) and price > 0 else ''
    except (TypeError, ValueError):
        default_price = ''
    return (f"<div class='tv-add'><button type='button' onclick=\"document.getElementById('{dialog_id}').showModal()\">计入持仓</button>"
            f"<dialog id='{dialog_id}' class='tv-buy-dialog'><h3>记录已买入 · {esc(p.get('name', p['code']))}</h3>"
            f"<form class='tv-buy-form' oninput='{esc(BUY_AMOUNT_INPUT)}' method='post' action='/api/triple-holdings/add'>"
            + hidden('token', uuid.uuid4()) + hidden('code', p['code'])
            + hidden('signal_date', p.get('signal_date', ''))
            + f"<label>成交单价（元/股）<input name='price' type='number' min='0.001' step='0.001' value='{default_price}' required></label>"
              "<label>买入金额（元）<input data-buy-budget type='number' min='0.01' step='0.01' placeholder='如 5000，自动计算股数'></label>"
              "<label>买入股数<input name='qty' type='number' min='1' step='1' required></label>"
              "<label>买入日期<input name='date' type='date' required value='"+holdings.now_local().strftime('%Y-%m-%d')+"' max='"+holdings.now_local().strftime('%Y-%m-%d')+"'></label>"
              "<small class='tv-buy-note' data-buy-estimate aria-live='polite'>输入金额和单价，按100股向下取整；股数可手动修改</small>"
              "<small class='tv-buy-note'>仅录入已成交交易；同一笔不要在普通持仓重复录入。</small>"
              "<div class='tv-buy-actions'><button type='submit'>保存这笔买入</button><button type='button' onclick=\"this.closest('dialog').close()\">取消</button></div></form></dialog></div>")


def _sale_form(lot):
    return ("<details><summary>记录减仓 / 清仓</summary><form method='post' action='/api/triple-holdings/sell'>"
            +hidden('id', lot['id'])+hidden('token', uuid.uuid4())
            +f"<label>已卖出股数<input name='qty' type='number' min='1' step='1' max='{lot['qty']}' value='{lot['qty']}' required></label>"
             "<label>实际卖出价<input name='price' type='number' min='0.001' step='0.001' required></label>"
             "<label>卖出日期<input name='date' type='date' required max='"+holdings.now_local().strftime('%Y-%m-%d')+"'></label>"
             "<small>按券商成交记录填写；剩余股数为0时自动归档。</small>"
             "<button>保存已成交卖出</button></form></details>")


def render(data=None):
    try:
        data = holdings.snapshot() if data is None else data
    except ValueError as exc:
        return '<section id="triple-holdings"><h3>三倍量策略持仓</h3><p>'+esc(exc)+'</p></section>'
    active = [x for x in data['lots'] if not x['closed']]
    archived = [x for x in data['lots'] if x['closed']]
    active.sort(key=lambda x: ({'退出条件触发':0, '减仓观察':1, '数据待确认':2}.get(x['analysis'].get('status'),3), x['code']))
    exit_count = sum(x['analysis'].get('status') == '退出条件触发' for x in active)
    watch_count = sum(x['analysis'].get('status') == '减仓观察' for x in active)
    priced = [x for x in active if x['analysis'].get('price') is not None and not x['analysis'].get('stale')]
    pnl = sum((x['analysis']['price']-x['cost'])*x['qty'] for x in priced)
    parts = ["<section id='triple-holdings' class='tv-holdings'><header><div><h3>三倍量策略持仓</h3>"
             "<p>独立跟踪 · 离开推荐榜仍保留 · 每分钟后台检查</p></div>"
             f"<div class='tv-stats'>持仓 <b>{len(active)}</b> 笔　<span class='status-down'>退出提醒 {exit_count}</span>　"
             f"<span class='status-neutral'>减仓观察 {watch_count}</span>"
             + returns.summary_html(data['lots'])+"</div></header>"]
    parts.append("<div class='tv-cards'>")
    if not active:
        parts.append("<p class='tv-empty'>还没有三倍量策略持仓。在上方推荐股票中点击「计入持仓」，填写实际成交成本、股数和日期。</p>")
    for lot in active:
        a = lot['analysis']
        price = a.get('price')
        profit = (price-lot['cost'])*lot['qty'] if price is not None else None
        status = a.get('status', '等待首次分析')
        if a.get('exit_date'):
            status = a.get('exit_kind','有效破位') + '｜清仓提醒'
            if a.get('repair_status','').startswith(('保护位已收回','破位后修复确认')):
                status=a['repair_status']
        tone = a.get('tone', 'neutral')
        reason = a.get('reason', '已保存买入，后台正在读取日线；不会因离开推荐榜而删除')
        stale = a.get('stale', True)
        stale_note = '<small class="status-neutral">分析待更新，以下为上次结果</small>' if stale else ''
        price_text = f'{price:.2f}' if price is not None else '—'
        profit_text = f'{profit:+,.2f} 元（{(price/lot["cost"]-1)*100:+.2f}%）' if profit is not None else '等待报价'
        pclass = 'status-up' if profit and profit>0 else 'status-down' if profit and profit<0 else 'status-neutral'
        stop = lot['stop']
        below = price is not None and price < stop
        ref_note = '所示价格已低于保护位，不能视为可成交卖价' if below else '保护触发线，不是挂单卖价'
        parts.append(f"<article class='tv-card'><div class='tv-card-title'><b>{esc(lot['name'])} <small>{esc(lot['code'])}</small></b><em>三倍量</em></div>"
                     f"<div class='tv-card-quotes'><div>现价 <b>{price_text}</b><small>{esc(a.get('price_time','等待报价'))}</small></div>"
                     f"<div><b class='{pclass}'>{profit_text}</b><small>{lot['qty']} 股 · 成本 {lot['cost']:.3f}</small></div></div>"
                     f"<b class='status-{esc(tone)}'>{esc(status)}</b><p>{esc(reason)}</p>{stale_note}{holdings_intraday_exit.html(a)}"
                     f"<div class='tv-card-level'>保护位 <b class='status-down'>{stop:.2f}</b><small>{esc(a.get('stop_basis') or lot['stop_basis'])}</small><small>{ref_note}</small></div>"
                     "<details><summary>持仓详情 / 记录卖出</summary>"
                     f"<p>板块：{esc(a.get('sector') or lot['sector'])}<br>买入 {esc(lot['date'])} · {esc(lot['entry'])}<br>信号日 {esc(lot['signal_date'])}<br>信号初始保护 {lot['initial_stop']:.2f} → 当前 {stop:.2f}</p>"
                     "<small>同一笔交易保护位只上移。今天买入的A股通常次交易日才可卖；可卖数量以券商为准。</small>"
                     + returns.sale_lines(lot)
                     + _sale_form(lot)+"</details></article>")
    parts.append('</div>')
    from holdings_exit_policy import RULES
    parts.append("<details class='tv-rules'><summary>止损止盈规则</summary><p>"+esc(RULES)+"</p><p>三倍量保护位按原结构规则只上移不下调；新日线保护位不倒推用于此前分钟。仅记录实际交易，不自动下单；实际卖出遵循T+1及券商可卖数量。</p></details>")
    parts.append(f"<details class='tv-archive'><summary>已清仓归档（{len(archived)} 笔）</summary>")
    parts.append(returns.archive_table(archived))
    parts.append('</details></section>'+STYLE)
    from sold_stock_quotes import SCRIPT
    parts.append(SCRIPT)
    return ''.join(parts)


STYLE = """<style>
.tv-holdings{margin-top:20px;border-top:2px solid #e2e8f0;padding-top:16px;color:#334155}
.tv-holdings header{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;align-items:center}.tv-holdings h3{margin:0}.tv-holdings p{margin:5px 0;font-size:12px}.tv-stats{font-size:13px}.tv-holdings small{display:block;font-size:11px;line-height:1.6;color:#64748b}.tv-row{display:grid;grid-template-columns:1.1fr 1.2fr 1.8fr 1.4fr 1fr;gap:14px;padding:12px 8px;border-bottom:1px solid #e2e8f0;font-size:13px;align-items:start}.tv-row>div{min-width:0;overflow-wrap:anywhere}.tv-head{background:#f8fafc;font-weight:600;margin-top:12px}.tv-holdings summary,.tv-add summary{cursor:pointer;color:#2563eb;font-size:12px}.tv-holdings details+details{margin-top:8px}.tv-holdings label,.tv-add label{display:block;color:#475569;font-size:11px}.tv-holdings form,.tv-add form{display:grid;gap:5px;margin-top:7px;min-width:0}.tv-holdings input,.tv-add input,.tv-add select{width:100%;min-width:0;max-width:100%;box-sizing:border-box;padding:4px;font-size:12px}.tv-holdings button,.tv-add button{white-space:normal;font-size:11px;padding:5px 7px;max-width:100%}.tv-add{margin-top:6px}.tv-buy-dialog{width:360px;max-width:calc(100vw - 48px);box-sizing:border-box;border:1px solid #cbd5e1;border-radius:12px;padding:20px;text-align:left}.tv-buy-dialog::backdrop{background:#0f172a66}.tv-buy-dialog h3{font-size:16px}.tv-add .tv-buy-dialog label{font-size:13px}.tv-add .tv-buy-dialog input,.tv-add .tv-buy-dialog select{padding:8px;font-size:14px}.tv-add .tv-buy-dialog button{font-size:13px;padding:8px}.tv-rules,.tv-archive{margin-top:12px}.tv-empty{padding:20px;background:#f8fafc;border-radius:8px}.tv-archive small{margin-bottom:3px}@media(max-width:850px){.tv-row{grid-template-columns:1fr 1fr;gap:10px}.tv-row>div:nth-child(3){grid-column:1/-1}.tv-head{display:none}}@media(max-width:480px){.tv-row{grid-template-columns:1fr}.tv-row>div:nth-child(3){grid-column:auto}}
.tv-holdings header{display:block}.tv-stats{background:#f1f5f9;border-radius:9px;padding:12px;margin:14px 0}.tv-cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;align-items:start}.tv-card{min-width:0;border:1px solid #e2e8f0;border-radius:9px;padding:12px;font-size:13px;overflow-wrap:anywhere}.tv-card-title{display:flex;justify-content:space-between;align-items:center;gap:6px}.tv-card-title small{display:inline}.tv-card-title em{font-style:normal;background:#eff6ff;color:#2563eb;border-radius:5px;padding:2px 7px;font-size:11px}.tv-card-quotes{display:grid;grid-template-columns:1fr 1.5fr;gap:8px;margin:10px 0}.tv-card-level{border-top:1px solid #f1f5f9;margin-top:10px;padding:8px 0}.tv-card>details{margin-top:10px}.tv-holdings .status-up{color:#dc2626}.tv-holdings .status-down{color:#15803d}.tv-holdings .status-neutral{color:#ca8a04}.tv-cards>.tv-empty{grid-column:1/-1}@media(max-width:1050px){.tv-cards{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:700px){.tv-cards{grid-template-columns:1fr}}@media(max-width:420px){.tv-card-quotes{grid-template-columns:1fr}}
</style>"""

# Isolate modal sizing and typography from the narrow stock table cell.
STYLE += """<style>
.tv-add .tv-buy-dialog{width:480px;max-width:calc(100vw - 32px);max-height:calc(100dvh - 32px);padding:20px;box-sizing:border-box;white-space:normal!important;overflow-wrap:anywhere;text-align:left;font-size:14px;font-weight:400;color:#334155}
.tv-add .tv-buy-dialog h3{margin:0 0 14px;white-space:normal;font-size:17px;line-height:1.4}
.tv-add .tv-buy-dialog .tv-buy-form{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:0;width:100%;min-width:0}
.tv-add .tv-buy-dialog .tv-buy-form label{display:flex!important;flex-direction:column;gap:5px;min-width:0;width:auto;white-space:normal!important;font-size:13px!important;line-height:1.5;color:#475569}
.tv-add .tv-buy-dialog .tv-buy-form input:not([type=hidden]),.tv-add .tv-buy-dialog .tv-buy-form select{display:block;width:100%;min-width:0;max-width:100%;height:38px;box-sizing:border-box;padding:6px 8px;font-size:14px;background:#fff;color:#0f172a;border:1px solid #cbd5e1;border-radius:5px}
.tv-add .tv-buy-dialog .tv-buy-note{grid-column:1/-1;min-width:0;white-space:normal!important;overflow-wrap:anywhere;font-size:12px;line-height:1.5;font-weight:400;color:#64748b}
.tv-add .tv-buy-dialog .tv-buy-actions{grid-column:1/-1;display:flex;gap:8px;justify-content:flex-end;min-width:0}
.tv-add .tv-buy-dialog .tv-buy-actions button{width:auto;white-space:normal;font-size:13px;padding:8px 14px;margin:0}
@media(max-width:380px){.tv-add .tv-buy-dialog{padding:14px}.tv-add .tv-buy-dialog .tv-buy-form{gap:9px}}
</style>"""
