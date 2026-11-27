"""Independent gram-based gold ledger. No trading or inferred bank prices."""
from pathlib import Path
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json, threading, uuid, os, tempfile
from html import escape

FILE=Path(__file__).resolve().parent/'data/gold_holdings.json'
LOCK=threading.RLock()
PRODUCTS={'czbank':'浙商银行积存金','physical':'实物黄金'}

def read():
    try:return json.loads(FILE.read_text(encoding='utf8'))
    except FileNotFoundError:return {'lots':[],'tokens':[]}

def number(v,zero=False):
    try:n=Decimal(str(v))
    except InvalidOperation:raise ValueError('金额和克数必须是数字')
    if not n.is_finite() or n<0 or (not zero and n==0):raise ValueError('金额和克数必须是有效正数')
    return n

def transact(kind,v):
    with LOCK:
        state=read();token=v.get('token','')
        if not token:raise ValueError('请刷新表单后提交')
        if token in state['tokens']:return
        if kind=='add':
            product=v.get('product');purpose=v.get('purpose')
            if product not in PRODUCTS or purpose not in ('长期配置','波段'):raise ValueError('请选择产品和用途')
            date=datetime.strptime(v.get('date',''),'%Y-%m-%d')
            if date.date()>datetime.now().date():raise ValueError('买入日期不能晚于今天')
            grams=number(v.get('grams'));amount=number(v.get('amount'))
            state['lots'].append(dict(id=str(uuid.uuid4()),product=product,purpose=purpose,date=date.strftime('%Y-%m-%d'),grams=str(grams),remaining=str(grams),amount=str(amount),sales=[]))
        else:
            lot=next((x for x in state['lots'] if x['id']==v.get('id')),None)
            if not lot:raise ValueError('持仓不存在')
            if number(lot['remaining'],True)==0:raise ValueError('该笔持仓已清仓')
            if kind=='sell':
                date=datetime.strptime(v.get('date',''),'%Y-%m-%d')
                if not lot['date']<=date.strftime('%Y-%m-%d')<=datetime.now().strftime('%Y-%m-%d'):raise ValueError('卖出日期不合法')
                if lot['sales'] and date.strftime('%Y-%m-%d')<lot['sales'][-1]['date']:raise ValueError('请按卖出日期顺序记录')
                grams=number(v.get('grams'));amount=number(v.get('amount'),True)
                if grams>number(lot['remaining']):raise ValueError('卖出克数超过剩余持仓')
                cost=number(lot['amount'])/number(lot['grams'])*grams
                lot['sales'].append(dict(date=date.strftime('%Y-%m-%d'),grams=str(grams),amount=str(amount),pnl=str(amount-cost)))
                lot['remaining']=str(number(lot['remaining'])-grams)
            elif kind=='quote':
                price=number(v.get('price'));stamp=datetime.fromisoformat(v.get('stamp',''))
                if stamp>datetime.now() or stamp.strftime('%Y-%m-%d')<lot['date']:raise ValueError('报价时间不能晚于当前或早于买入日')
                lot['quote']=dict(price=str(price),stamp=stamp.isoformat(timespec='minutes'))
            else:raise ValueError('操作不存在')
        state['tokens'].append(token)
        FILE.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile('w',encoding='utf8',dir=FILE.parent,delete=False) as f:
            json.dump(state,f,ensure_ascii=False);temp=f.name
        os.replace(temp,FILE)

def form(kind,body,id=''):
    return f"<form method='post' action='/api/gold-holdings/{kind}'><input type='hidden' name='token' value='{uuid.uuid4()}'><input type='hidden' name='id' value='{escape(id)}'>{body}<button type='submit'>保存记录</button></form>"

def render():
    state=read();today=datetime.now().strftime('%Y-%m-%d');now=datetime.now().strftime('%Y-%m-%dT%H:%M')
    out=["<section id='gold-holdings' class='card section-anchor'><h2>黄金持仓</h2><p class='muted'>独立记账，不执行交易。买入总额包含费用；卖出填写扣费后实际到账。手动回购价仅作对应持仓估值，不替代银行实时报价。</p>"]
    out.append('<details><summary>＋ 记录买入</summary>'+form('add',f"<label>产品 <select name='product'><option value='czbank'>浙商银行积存金</option><option value='physical'>实物黄金</option></select></label><label>用途 <select name='purpose'><option>波段</option><option>长期配置</option></select></label><label>买入日期 <input type='date' name='date' value='{today}' required></label><label>克数 <input name='grams' type='number' min='0.000001' step='any' required></label><label>实际支付总额（含费，元）<input name='amount' type='number' min='0.01' step='0.01' required></label>")+'</details>')
    out.append("<table><thead><tr><th>产品 / 用途</th><th>持有克数</th><th>成本均价</th><th>回购参考价</th><th>参考浮盈亏</th><th>盈亏比例</th><th>操作</th></tr></thead><tbody>")
    opened=[x for x in state['lots'] if number(x['remaining'],True)>0]
    for x in opened:
        grams=number(x['remaining']);cost=number(x['amount'])/number(x['grams']);q=x.get('quote',{})
        pnl=(number(q['price'])-cost)*grams if q else None
        tone='up' if pnl is not None and pnl>0 else 'down' if pnl is not None and pnl<0 else 'status-neutral'
        price=f"{number(q['price']):.2f}<small>手动报价 {escape(q['stamp'])}</small>" if q else '待录入回购价'
        gain=f'{pnl:+.2f}元' if pnl is not None else '—';pct=f'{pnl/(cost*grams)*100:+.2f}%' if pnl is not None else '—'
        actions='<details><summary>报价 / 卖出</summary>'+form('quote',f"<label>客户卖出／回购价（元/克）<input name='price' type='number' min='0.01' step='any' required></label><label>报价时间 <input name='stamp' type='datetime-local' value='{now}' required></label>",x['id'])
        actions+=form('sell',f"<label>卖出日期 <input name='date' type='date' value='{today}' required></label><label>卖出克数 <input name='grams' type='number' min='0.000001' max='{grams}' step='any' required></label><label>实际到账（扣费后，元）<input name='amount' type='number' min='0' step='0.01' required></label>",x['id'])+'</details>'
        out.append(f"<tr><td>{PRODUCTS[x['product']]}<small>{escape(x['purpose'])} · {x['date']}</small></td><td>{grams}</td><td>{cost:.2f}</td><td>{price}</td><td class='{tone}'>{gain}</td><td class='{tone}'>{pct}</td><td>{actions}</td></tr>")
    if not opened:out.append("<tr><td colspan='7'>暂无黄金持仓，可记录积存金或实物黄金买入。</td></tr>")
    out.append("</tbody></table><details><summary>卖出与清仓记录</summary><table><tr><th>产品</th><th>卖出日期</th><th>克数</th><th>净到账</th><th>实现盈亏</th><th>盈亏比例</th><th>状态</th></tr>")
    for x in state['lots']:
        cost=number(x['amount'])/number(x['grams'])
        for s in x['sales']:
            pnl=number(s['amount'],True)-number(s['grams'])*cost
            tone='up' if pnl>0 else 'down' if pnl<0 else 'status-neutral'
            out.append(f"<tr><td>{PRODUCTS[x['product']]}</td><td>{s['date']}</td><td>{s['grams']}</td><td>{number(s['amount'],True):.2f}</td><td class='{tone}'>{pnl:+.2f}</td><td class='{tone}'>{pnl/(number(s['grams'])*cost)*100:+.2f}%</td><td>{'已清仓' if number(x['remaining'],True)==0 else '部分卖出'}</td></tr>")
    out.append('</table></details></section>')
    return ''.join(out)
