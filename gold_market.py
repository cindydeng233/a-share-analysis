"""Independent London spot-gold quotes and explicitly provisional price alerts."""
import copy
import json
import math
import re
import threading
import time
from pathlib import Path
from datetime import datetime, timedelta
from html import escape
from urllib.request import Request, urlopen
from indices import _ema

FILE=Path(__file__).resolve().parent/'data/gold_market.json'
_lock=threading.Lock()
_started=False
_state={}


def fetch_text(url):
    req=Request(url,headers={'User-Agent':'Mozilla/5.0','Referer':'https://finance.sina.com.cn/'})
    with urlopen(req,timeout=10) as r:
        return r.read().decode('utf8',errors='replace')


def parse_quote(text):
    match=re.search(r'hq_str_hf_XAU="([^"]+)"',text)
    if not match:raise ValueError('伦敦金报价格式异常')
    f=match[1].split(',')
    price,prev,high,low=map(float,(f[0],f[7],f[4],f[5]))
    if not all(math.isfinite(x) and x>0 for x in (price,prev,high,low)) or not low<=price<=high:
        raise ValueError('伦敦金报价数值异常')
    stamp=datetime.strptime(f[12]+' '+f[6],'%Y-%m-%d %H:%M:%S')
    return dict(price=price,prev_close=prev,high=high,low=low,updated_at=stamp.isoformat(sep=' '),
                change_pct=(price/prev-1)*100,source='新浪伦敦金现货 XAU',unit='美元/盎司')


def parse_history(text):
    start,end=text.find('(['),text.rfind('])')
    if start<0 or end<0:raise ValueError('伦敦金日线格式异常')
    rows=json.loads(text[start+1:end+1]);valid={}
    for r in rows:
        try:
            day=datetime.strptime(r['date'],'%Y-%m-%d').strftime('%Y-%m-%d')
            o,c,h,l=map(float,(r['open'],r['close'],r['high'],r['low']))
            if all(math.isfinite(x) and x>0 for x in (o,c,h,l)) and l<=min(o,c)<=max(o,c)<=h:
                valid[day]=dict(date=day,open=o,close=c,high=h,low=l)
        except (KeyError,ValueError,TypeError):continue
    return [valid[k] for k in sorted(valid)][-320:]


def parse_fx(text):
    match=re.search(r'hq_str_fx_susdcny="([^"]+)"',text)
    if not match:raise ValueError('人民币汇率格式异常')
    f=match[1].split(',');bid,ask=map(float,f[1:3])
    if not all(math.isfinite(v) and v>0 for v in (bid,ask)) or bid>ask:
        raise ValueError('人民币汇率数值异常')
    stamp=datetime.strptime(f[17]+' '+f[0],'%Y-%m-%d %H:%M:%S')
    return dict(rate=(bid+ask)/2,updated_at=stamp.isoformat(sep=' '),source='新浪 USD/CNY 在岸买卖报价中间值')


def convert_cny(q,fx,now=None):
    now=now or datetime.now()
    try:
        price=float(q['price']);rate=float(fx['rate'])
        if not all(math.isfinite(v) and v>0 for v in (price,rate)):raise ValueError()
        stamps=[datetime.strptime(x['updated_at'],'%Y-%m-%d %H:%M:%S') for x in (q,fx)]
        stale=any(not -30<=(now-t).total_seconds()<=180 for t in stamps)
        return dict(price=round(price*rate/31.1034768,2),rate=rate,stale=stale,
                    fx_time=fx['updated_at'],gold_time=q['updated_at'])
    except (KeyError,ValueError,TypeError):return {}


def analyze(q, rows, now=None):
    now=now or datetime.now()
    result=dict(label='等待行情',tone='neutral',reason='需要有效伦敦金报价与日线')
    try:stamp=datetime.strptime(q['updated_at'],'%Y-%m-%d %H:%M:%S')
    except (KeyError,ValueError):return result
    age=(now-stamp).total_seconds()
    # Exclude current calendar day conservatively; no A-share holiday/calendar gate.
    cutoff=min(now,stamp)
    # Overseas sessions can run into the next Beijing morning. Before 07:00,
    # exclude yesterday too rather than treating an unfinished session as final.
    if cutoff.hour<7:cutoff-=timedelta(days=1)
    closed=[r for r in rows if r['date']<cutoff.strftime('%Y-%m-%d')]
    if len(closed)<60:
        return dict(result,label='技术数据待补齐',reason='至少需要60根已完成日线')
    c=[r['close'] for r in closed]
    ma5=sum(c[-5:])/5;ma20=sum(c[-20:])/20;ma60=sum(c[-60:])/60
    prior20=sum(c[-21:-1])/20
    dif=[a-b for a,b in zip(_ema(c,12),_ema(c,26))];dea=_ema(dif,9)
    momentum=dif[-1]>dif[-2] and dif[-1]-dea[-1]>dif[-2]-dea[-2]
    weak=dif[-1]<dif[-2] and dif[-1]-dea[-1]<dif[-2]-dea[-2]
    deltas=[b-a for a,b in zip(c[-15:-1],c[-14:])]
    gain=sum(max(d,0) for d in deltas)/14;loss=sum(max(-d,0) for d in deltas)/14
    rsi=100-100/(1+gain/loss) if loss else (100 if gain else 50)
    sd=math.sqrt(sum((v-ma20)**2 for v in c[-20:])/20)
    trigger=max(r['high'] for r in closed[-5:]);support=min(r['low'] for r in closed[-5:])
    result.update(ma5=ma5,ma20=ma20,ma60=ma60,macd=dif[-1],dea=dea[-1],rsi=rsi,
                  boll_lower=ma20-2*sd,boll_upper=ma20+2*sd,trigger=trigger,support=support,
                  asof=closed[-1]['date'],label='等待信号',reason='日线与盘中价格尚未共振')
    last_day=datetime.strptime(closed[-1]['date'],'%Y-%m-%d')
    if not -30<=age<=180 or (now-last_day).days>4:
        return dict(result,label='非实时｜暂停新预警',tone='neutral',reason='保留最近价格和技术指标；报价延迟或日线过期，不当作实时买卖信号')
    price=q['price']
    if price<support:
        result.update(label='卖出预警｜跌破5日低点',tone='down',reason='盘中价格低于前5个完整交易日最低价；尚非收盘破位确认')
    elif price<ma20 and ma20<prior20 and weak:
        result.update(label='卖出观察｜趋势转弱',tone='down',reason='价格低于20日线，均线下降且已完成日线MACD动能减弱')
    elif price>trigger and ma20>=prior20 and momentum:
        if price>trigger*1.015 or rsi>=70:
            result.update(label='上涨偏离｜等待回踩',reason='已突破，但价格偏离触发位或日线RSI偏热，不追价')
        else:
            result.update(label='买入观察｜突破转强',tone='up',reason='盘中越过前5日高点，20日线不下降，日线MACD动能改善；不是成交或收盘确认')
    elif rsi<=30:
        result.update(label='超跌观察｜等待止跌',reason='RSI超卖仅作观察，不单独提示买入')
    return result


def refresh():
    global _state
    with _lock:state=copy.deepcopy(_state)
    try:
        q=parse_quote(fetch_text('https://hq.sinajs.cn/list=hf_XAU'))
        state.update(quote=q,error='')
    except Exception as e:state['error']='报价更新失败：'+type(e).__name__
    try:
        state.update(fx=parse_fx(fetch_text('https://hq.sinajs.cn/list=fx_susdcny')),fx_error='')
    except Exception:state['fx_error']='汇率更新失败，保留最近报价'
    if time.time()-state.get('history_fetched',0)>900:
        try:
            rows=parse_history(fetch_text('https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_data=/GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=XAU'))
            if len(rows)>=60:state.update(history=rows,history_fetched=time.time())
        except Exception:state['history_error']='日线更新失败，保留最近记录'
    with _lock:_state=state
    try:
        FILE.parent.mkdir(parents=True,exist_ok=True)
        temp=FILE.with_suffix('.tmp');temp.write_text(json.dumps(state,ensure_ascii=False),encoding='utf8');temp.replace(FILE)
    except OSError:pass


def start():
    global _started,_state
    with _lock:
        if _started:return
        _started=True
        try:_state=json.loads(FILE.read_text(encoding='utf8'))
        except (OSError,ValueError):pass
    def work():
        while True:
            try:refresh()
            except Exception:pass
            time.sleep(30)
    threading.Thread(target=work,name='gold-market',daemon=True).start()


def snapshot():
    start()
    with _lock:s=copy.deepcopy(_state)
    q=s.get('quote',{});a=analyze(q,s.get('history',[]))
    if s.get('error'):
        a.update(label='行情更新失败｜保留快照',tone='neutral',reason=s['error']+'；暂停新预警')
    converted=convert_cny(q,s.get('fx',{}))
    if converted and (s.get('fx_error') or s.get('error')):converted['stale']=True
    return dict(quote=q,analysis=a,history=s.get('history',[]),conversion=converted,bank=dict(available=False,name='浙商银行积存金',buy_price=None,sell_price=None,unit='元/克',reason='银行报价待接入；客户买入/卖出价以银行交易页面为准'))


def render(data=None):
    import gold_context
    data=data or snapshot();q=data['quote'];a=data['analysis'];esc=escape
    price=f"{q['price']:.2f}" if q else '—'
    color={'up':'#dc2626','down':'#15803d'}.get(a['tone'],'#ca8a04')
    metrics=''
    if a.get('ma20'):
        metrics=(f"<div class='index-ma'>MA5 {a['ma5']:.2f} · MA20 {a['ma20']:.2f}<br>MA60 {a['ma60']:.2f}<br>MACD {a['macd']:.2f} · RSI {a['rsi']:.1f}<br>突破参考 {a['trigger']:.2f}<br>支撑参考 {a['support']:.2f}</div>")
    change=f"{q['change_pct']:+.2f}%" if q else '等待报价'
    conv=data.get('conversion') or {}
    cny=f"{conv['price']:.2f}" if conv else '—'
    tip=(f"伦敦金×USD/CNY汇率 {conv['rate']:.5f}÷31.1034768；汇率时间 {conv['fx_time']}；金价时间 {conv['gold_time']}；新浪在岸买卖报价中间值。" if conv else '汇率待更新。')+'国际金价折算参考，不是浙商银行积存金成交价，不含点差及费用。'
    stale='（快照）' if conv.get('stale') else ''
    return (f"<div class='index-name'>伦敦金 <span class='muted'>XAU/USD</span></div>"
            f"<div style='display:flex;align-items:baseline;gap:10px;flex-wrap:wrap'><div class='index-price'>{price}</div>"
            f"<span style='font-size:13px;white-space:nowrap' title='{esc(tip,quote=True)}'>人民币折算 <b>{cny}</b> <span class='muted'>元/克{stale}</span></span></div>"
            f"<div class='muted'>美元/盎司 · {change}</div>{metrics}"
            f"<div class='index-alerts' style='color:{color};font-weight:700' title='{esc(a['reason'],quote=True)}'>{esc(a['label'])}</div>"
            f"<small class='muted'>报价 {esc(q.get('updated_at','待更新'))}<br>日线依据 {esc(a.get('asof','待更新'))}<br>新浪公开报价 · 时间按北京时间显示</small>"+gold_context.render())


def panel():
    return "<div id='gold-market-card' class='index-card' aria-live='polite'>"+render()+"</div>"


SCRIPT="""<script>(function(){if(window.goldMarketTimer)return;async function refreshGold(){try{const r=await fetch('/api/gold-market/view',{cache:'no-store'});if(!r.ok)return;const html=await r.text();const el=document.getElementById('gold-market-card');if(el)el.innerHTML=html;}catch(e){}}window.goldMarketTimer=setInterval(refreshGold,15000);refreshGold();})();</script>"""
