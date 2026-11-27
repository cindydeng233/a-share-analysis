import holdings_intraday_exit
"""Third-column holdings panel for setup and reversal candidates."""
import uuid
import holdings_returns_view as returns
import opportunity_holdings as holdings
from triple_volume_holdings_view import esc, hidden, add_form as base_form, _sale_form, STYLE


def add_form(p):
    form=base_form(dict(p,signal_date=p.get('bar_date','')))
    form=form.replace('/api/triple-holdings/add','/api/opportunity-holdings/add')
    form=form.replace(hidden('code',p['code']),hidden('code',p['code'])+hidden('strategy',p['strategy']))
    form=form.replace('仅录入已成交交易；同一笔不要在普通持仓重复录入。', '按实际成交日期录入，允许同日买入及已有持仓补录；日线信号收盘后确认，补录不算信号确认后入场。同一笔不要重复录入。')
    return form.replace('已买入，记入持仓','记入策略持仓')


def render(data=None):
    try:
        data=holdings.snapshot() if data is None else data
    except ValueError as exc:
        return '<section id="opportunity-holdings"><h3>突破 / 反转持仓</h3><p>'+esc(exc)+'</p></section>'
    active=[x for x in data['lots'] if not x['closed']]
    archived=[x for x in data['lots'] if x['closed']]
    active.sort(key=lambda x:({'退出条件触发':0,'减仓观察':1}.get(x['analysis'].get('status'),2),x['code']))
    priced=[x for x in active if x['analysis'].get('price') is not None and not x['analysis'].get('stale',True)]
    pnl=sum((x['analysis']['price']-x['cost'])*x['qty'] for x in priced)
    counts={key:sum(x['strategy']==key for x in active) for key in holdings.STRATEGIES}
    out=["<section id='opportunity-holdings' class='opportunity-group oh-panel'><h3>突破 / 反转持仓</h3>"
         "<p class='muted'>专属持仓 · 离榜仍跟踪 · 与普通、三倍量持仓独立</p>",
         f"<div class='oh-summary'>蓄势突破 <b>{counts['setup']}</b> 笔　低位反转 <b>{counts['reversal']}</b> 笔"
         +returns.summary_html(data['lots'])+"</div>"]
    if not active:
        out.append("<div class='oh-empty'><b>买入后，留在这里持续跟踪</b><p>在上方两个推荐榜中点击「计入持仓」，填写实际成交成本、股数和日期。</p><p>推荐变化不会删除持仓。支持部分卖出，清仓后保留归档。</p></div>")
    out.append("<div class='oh-list'><div class='oh-list-head'><span>股票 / 市值</span><span>现价 / 持仓</span><span>浮动盈亏</span><span>状态 / 失效</span><span>策略 / 操作</span></div>")
    for lot in active:
        a=dict(lot['analysis'])
        if a.get('exit_date'):a['status']=a.get('exit_kind','有效破位')+'｜清仓提醒'
        price=a.get('price');stale=a.get('stale',True)
        profit=(price-lot['cost'])*lot['qty'] if price is not None else None
        price_text=f'{price:.2f}' if price is not None else '—'
        profit_text=f'{profit:+,.2f} 元（{(price/lot["cost"]-1)*100:+.2f}%）' if profit is not None else '等待报价'
        pnl_class='status-up' if profit and profit>0 else 'status-down' if profit and profit<0 else 'status-neutral'
        market_value=f'{price*lot["qty"]:,.2f} 元' if price is not None else '待报价'
        market_note=f"市值＝现价×剩余持仓股数；{lot['qty']} 股；报价时间：{a.get('price_time','等待行情')}"+('；使用上次报价' if stale else '')
        level_note='所示价格已低于失效位，不代表可成交卖价' if price is not None and price<lot['stop'] else '录入时策略失效价，非当前挂单卖价'
        out.append(f"<article class='oh-list-row'><div class='oh-list-stock'><div class='oh-title'><b>{esc(lot['name'])} <span>{esc(lot['code'])}</span></b></div>"
                   f"<div class='oh-market-value' tabindex='0' title='{esc(market_note)}'>市值 <b>{market_value}</b>{'（快照）' if stale and price is not None else ''}</div>"
                   f"</div><div data-label='现价 / 持仓' tabindex='0' title='报价时间：{esc(a.get('price_time','等待行情'))}'><b>{price_text}</b><small>{lot['qty']} 股 · 成本 {lot['cost']:.3f}</small></div>"
                   f"<div data-label='浮动盈亏'><b class='{pnl_class}'>{profit_text}</b></div>"
                   f"<div data-label='状态 / 失效'><b class='status-{esc(a.get('tone','neutral'))}' tabindex='0' title='{esc(a.get('reason','已保存，后台正在读取行情'))}'>{esc(a.get('status','等待首次分析'))}</b>"
                   +holdings_intraday_exit.html(a)
                   +( "<small class='status-neutral'>分析待更新；上述为上次结果</small>" if stale else '')
                   +f"<div class='oh-level' tabindex='0' title='{esc(level_note)}'>失效参考 <b class='status-down'>{lot['stop']:.2f}</b></div>"
                   +(f"<small title='已确认的主要回踩低点，仅上移；连续两日收盘跌破才触发波段退出'>波段保护 {a['wave_protection']:.2f}</small>" if a.get('wave_protection') else '')
                   +"</div><details class='oh-row-details'><summary><span class='oh-strategy'>"+esc(lot['strategy_name'])+"</span><span class='oh-detail-link'>持仓详情 / 记录卖出</span></summary><div class='oh-detail-body'>"
                   +f"<p>买入日期 {esc(lot['date'])} · {esc(lot['entry'])}<br>参考日线 {esc(lot['signal_date'])}<br>{esc(lot.get('entry_timing',''))}<br>录入依据：{esc(lot.get('entry_reason',''))}</p>"
                   +'<small>买入时参考：'+esc('；'.join(f'{label} {lot.get(key) or "—"}' for key,label in [('entry_support','支撑'),('entry_trigger','突破'),('entry_pressure','压力')]))+'</small>'
                   +returns.sale_lines(lot)
                   +_sale_form(lot).replace('/api/triple-holdings/sell','/api/opportunity-holdings/sell')+'</div></details></article>')
    out.append("</div>")
    from opportunity_wave_policy import RULES
    out.append("<div class='oh-rules' tabindex='0' title='"+esc(RULES+'；本区保护位为录入时固定失效价。仅记录实际成交，不会自动下单；按T+1和券商可卖数量处理。')+"'>止损止盈规则 ⓘ</div>")
    out.append(f"<details class='oh-archive'><summary>清仓归档（{len(archived)} 笔）</summary>")
    out.append(returns.archive_table(archived))
    out.append('</details></section>'+STYLE+CSS+REFRESH_SCRIPT)
    from sold_stock_quotes import SCRIPT
    out.append(SCRIPT)
    return ''.join(out)


REFRESH_SCRIPT="""<script>
if(!window.opportunityHoldingsRefresh){
 window.opportunityHoldingsRefresh=true;
 setInterval(async function(){
  const panel=document.getElementById('opportunity-holdings');
  if(!panel||document.hidden||document.querySelector('dialog[open]')||panel.querySelector('details[open]')||panel.contains(document.activeElement))return;
  try{
   const response=await fetch('/api/opportunity-holdings/view',{cache:'no-store'});
   if(!response.ok)return;
   const doc=new DOMParser().parseFromString(await response.text(),'text/html');
   const fresh=doc.getElementById('opportunity-holdings');
   if(fresh&&!document.querySelector('dialog[open]')&&!panel.querySelector('details[open]')&&!panel.contains(document.activeElement))panel.replaceWith(fresh);
  }catch(error){}
 },15000);
}
</script>"""

CSS="""<style>
.oh-panel{min-width:0;width:100%;box-sizing:border-box}.oh-lots-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;align-items:start}.oh-lots-grid .oh-lot{min-width:0;margin-top:0}.oh-panel .oh-summary{margin-bottom:12px}@media(max-width:1050px){.oh-lots-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:700px){.oh-lots-grid{grid-template-columns:1fr}}.oh-panel .oh-summary{padding:12px;background:#f1f5f9;border-radius:9px;font-size:13px}.oh-panel small{display:block;color:#64748b;font-size:11px;line-height:1.6}.oh-empty{padding:24px 15px;border:1px dashed #cbd5e1;border-radius:10px;margin:12px 0;font-size:13px}.oh-panel p{font-size:12px;line-height:1.6;margin:5px 0}.oh-panel .oh-lot{border:1px solid #e2e8f0;border-radius:9px;padding:12px;margin-top:10px;font-size:13px;overflow-wrap:anywhere}.oh-title{display:flex;flex-wrap:wrap;gap:6px;justify-content:space-between;align-items:center}.oh-title span{font-size:11px;color:#64748b}.oh-title em{font-style:normal;font-size:11px;background:#eff6ff;color:#2563eb;padding:2px 7px;border-radius:5px}.oh-quotes{display:grid;grid-template-columns:1fr 1.5fr;gap:8px;margin:9px 0}.oh-level{padding:7px 0;border-top:1px solid #f1f5f9;margin-top:8px}.oh-panel summary{color:#2563eb;font-size:12px;cursor:pointer}.oh-panel details{margin-top:10px}.oh-panel form{display:grid;gap:6px;margin-top:8px}.oh-panel label{font-size:12px}.oh-panel input{display:block;width:100%;min-width:0;box-sizing:border-box;padding:6px}.oh-panel button{font-size:12px;white-space:normal}.oh-panel>p.muted{margin:0 0 12px;min-height:38px}.oh-rules,.oh-archive{padding:8px 0}.opportunity-grid .oh-panel{align-self:start}@media(max-width:1050px) and (min-width:701px){.opportunity-grid .oh-panel{grid-column:1/-1}}@media(max-width:420px){.oh-quotes{grid-template-columns:1fr}}
</style>"""

CSS += """<style>
.oh-panel .oh-list{width:100%;min-width:0}.oh-list-head,.oh-list-row{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1fr) minmax(0,1.35fr) minmax(0,1.2fr) minmax(0,1.1fr);gap:14px;align-items:center;padding:12px 10px;box-sizing:border-box}.oh-list-head{background:#f8fafc;color:#64748b;font-size:12px}.oh-list-row{border-bottom:1px solid #e2e8f0;font-size:14px;position:relative}.oh-list-row>div,.oh-list-row>details{min-width:0;overflow-wrap:anywhere}.oh-panel .oh-list-row .oh-level{margin:4px 0 0;padding:0;border:0}.oh-market-value{margin-top:4px;font-size:13px;font-variant-numeric:tabular-nums}.oh-panel .oh-row-details{margin:0}.oh-panel .oh-row-details>summary{list-style:none;display:flex;flex-direction:column;align-items:flex-start;gap:7px}.oh-row-details>summary::-webkit-details-marker{display:none}.oh-strategy{background:#eff6ff;color:#2563eb;padding:2px 7px;border-radius:4px;font-size:12px}.oh-detail-link{font-size:12px}.oh-detail-link:before{content:'▸ ';}.oh-row-details[open] .oh-detail-link:before{content:'▾ ';}.oh-panel .oh-row-details[open]{display:contents}.oh-row-details[open]>summary{grid-column:5;grid-row:1}.oh-detail-body{grid-column:1/-1;background:#f8fafc;padding:12px;border-radius:6px}.oh-list-row [title]{cursor:help}.oh-list-row .oh-detail-body form{max-width:440px}
@media(max-width:700px){.oh-list-head{display:none}.oh-list-row{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;padding:12px 4px}.oh-list-stock{grid-column:1/-1}.oh-list-row [data-label]:before{content:attr(data-label);display:block;color:#64748b;font-size:11px}.oh-row-details[open]>summary{grid-column:auto;grid-row:auto}.oh-detail-body{grid-column:1/-1}}
</style>"""
