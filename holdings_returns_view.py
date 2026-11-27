"""Realized returns derived from executed sales, backwards compatible with ledgers."""
from html import escape
from decimal import Decimal
import math


def summary(lots):
    """Realized sales plus remaining quantity valuation; never count post-sale moves."""
    realized = Decimal('0')
    floating = Decimal('0')
    missing = stale = 0
    for lot in lots:
        cost = Decimal(str(lot['cost']))
        for sale in lot.get('sales', []):
            realized += Decimal(str(sale['pnl'])) if sale.get('pnl') is not None else (Decimal(str(sale['price']))-cost)*Decimal(str(sale['qty']))
        if lot.get('closed') or lot.get('qty',0)<=0:
            continue
        a = lot.get('analysis') or {}
        price = a.get('price')
        if price is None or not math.isfinite(float(price)) or float(price)<=0:
            missing += 1
            continue
        floating += (Decimal(str(price))-cost)*Decimal(str(lot['qty']))
        stale += bool(a.get('stale', True))
    return dict(realized=realized, holding=None if missing else floating,
                total=None if missing else realized+floating, missing=missing, stale=stale)


def summary_html(lots):
    values=summary(lots)
    note='总收益＝全部已卖出部分实现盈亏＋剩余持仓浮动盈亏；包含部分卖出，不包含清仓后股价涨跌。按已录入成交计算，未扣费用。'
    if values['stale']:note+=f"使用最近报价快照的持仓：{values['stale']}笔。"
    if values['missing']:note+=f"{values['missing']}笔持仓缺少报价，暂不显示完整合计。"
    def amount(value):
        if value is None:return "<b class='status-neutral'>待报价</b>"
        tone='up' if value>0 else 'down' if value<0 else 'neutral'
        return f"<b class='status-{tone}'>{value:+,.2f} 元</b>"
    suffix=' <span class="status-neutral">（快照）</span>' if values['stale'] and not values['missing'] else ''
    return f"<div class='holdings-income-summary' tabindex='0' title='{escape(note,quote=True)}'>总收益 {amount(values['total'])}　持仓收益 {amount(values['holding'])}{suffix}</div>"

def badge(pnl,basis):
    tone='#dc2626' if pnl>0 else '#15803d' if pnl<0 else '#ca8a04'
    pct=f'{pnl/basis*100:+.2f}%' if basis>0 else '成本待核验'
    return f"<b style='color:{tone}'>{pnl:+,.2f} 元（{pct}）</b>"

def sale_lines(lot):
    lines=[]
    for sale in lot.get('sales',[]):
        basis=lot['cost']*sale['qty']
        pnl=sale.get('pnl',(sale['price']-lot['cost'])*sale['qty'])
        lines.append(f"<small>{escape(str(sale['date']))} 卖出 {sale['qty']} 股 × {sale['price']:.3f} · 本次盈亏 {badge(pnl,basis)} · 未扣费用</small>")
        lines.append(after_sale(lot,sale))
    return ''.join(lines)

def total(lot):
    pnl=sum(s.get('pnl',(s['price']-lot['cost'])*s['qty']) for s in lot.get('sales',[]))
    return badge(pnl,lot['cost']*lot['initial_qty'])


def after_sale(lot,sale,label='卖出后涨跌'):
    from sold_stock_quotes import read
    code=lot['code'];base=sale['price'];day=sale['date']
    q=read().get(code,{})
    text=label+'：等待后续报价';color='#ca8a04'
    stamp=str(q.get('updated_at',''));digits=''.join(c for c in stamp if c.isdigit())
    if base>0 and q.get('price',0)>0 and digits[:8]>=day:
        pct=(q['price']/base-1)*100
        text=f"{label} {pct:+.2f}% · 最新价 {q['price']:.2f} · 报价 {stamp}（相对卖出价，非持仓收益）"
        color='#dc2626' if pct>0 else '#15803d' if pct<0 else '#ca8a04'
    return f"<small data-sold-code='{escape(code)}' data-sold-price='{base}' data-sold-date='{escape(day)}' data-sold-label='{label}' style='color:{color}'>{escape(text)}</small>"

def after_close(lot):
    if not lot.get('sales'):return ''
    sale=lot['sales'][-1]
    return f"<small>清仓基准：最后一笔卖出价 {sale['price']:.3f} · {escape(sale['date'])}</small>"+after_sale(lot,sale,'清仓后涨跌')


def archive_table(lots):
    from sold_stock_quotes import read
    quotes=read()
    out=["<table class='closed-positions'><thead><tr><th>股票名称</th><th>实现盈亏（元）</th><th>盈亏比例</th><th>清仓均价</th><th>现价</th><th>清仓后涨跌比例</th></tr></thead><tbody>"]
    def color(x):return '#dc2626' if x>0 else '#15803d' if x<0 else '#ca8a04'
    for lot in reversed(lots):
        sales=lot.get('sales',[]);qty=sum(s['qty'] for s in sales)
        avg=sum(s['qty']*s['price'] for s in sales)/qty if qty else 0
        pnl=sum(s.get('pnl',(s['price']-lot['cost'])*s['qty']) for s in sales)
        basis=lot['cost']*lot['initial_qty'];pct=pnl/basis*100 if basis else 0
        code=lot['code'];day=max((s['date'] for s in sales),default='')
        q=quotes.get(code,{});stamp=str(q.get('updated_at',''));digits=''.join(c for c in stamp if c.isdigit())
        valid=bool(avg and q.get('price',0)>0 and digits[:8]>=day)
        price=f"{q['price']:.2f}" if valid else '—'
        change=(q['price']/avg-1)*100 if valid else 0
        change_text=f'{change:+.2f}%' if valid else '待更新'
        attrs=f"data-sold-code='{escape(code)}' data-sold-price='{avg}' data-sold-date='{escape(day)}'"
        tip=escape(f"{code}；买入 {lot['date']}；清仓 {day}；盈亏未扣费用；清仓均价按卖出股数加权")
        out.append(f"<tr><td title='{tip}'>{escape(lot['name'])}</td><td style='color:{color(pnl)}'>{pnl:+,.2f}</td><td style='color:{color(pnl)}'>{pct:+.2f}%</td><td>{avg:.3f}</td><td {attrs} data-sold-mode='price' title='报价 {escape(stamp)}'>{price}</td><td {attrs} data-sold-mode='percent' title='报价 {escape(stamp)}；相对清仓加权均价' style='color:{color(change)}'>{change_text}</td></tr>")
    if not lots:out.append("<tr><td colspan='6'>暂无清仓记录</td></tr>")
    out.append("</tbody></table><style>.closed-positions{width:100%;table-layout:fixed;border-collapse:collapse;font-size:13px;margin-top:8px}.closed-positions th,.closed-positions td{text-align:right;padding:8px 5px;border-bottom:1px solid #e2e8f0;white-space:nowrap}.closed-positions th{background:#f8fafc;font-size:12px}.closed-positions th:first-child,.closed-positions td:first-child{text-align:left;width:20%}@media(max-width:700px){.closed-positions{font-size:11px}.closed-positions th{font-size:10px;white-space:normal}.closed-positions td,.closed-positions th{padding:6px 2px}.closed-positions td:first-child{overflow:hidden;text-overflow:ellipsis}}</style>")
    return ''.join(out)
