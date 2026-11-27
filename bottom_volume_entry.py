"""Current entry fit for the entire scheduled pool; cached I/O, pure decisions."""
import copy
import math
import threading
import time
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
import strategy_engine as engine
from trial_signals import minute_evidence, trading

_cache = {}
_lock = threading.RLock()
_started = False
BAND_PCT = .015
MIN_ROOM_PCT = .015
BREAK_VOLUME = 1.2


def identity(p):
    return (p['code'], p.get('round_day'), p.get('round_phase'))


def evaluate(p, q, raw5, raw15, daily, now=None):
    now = now or datetime.now()
    r = dict(ready=False, status='数据待更新', reason='', lower=0, upper=0,
             overhead=0, risk_pct=0, room_pct=0, stamp='', review=False, pullback_confirmed=False)
    def out(status, reason):
        r.update(status=status, reason=reason)
        return r
    anchor = now
    if not trading(now):
        r['review'] = True
        if engine.is_trading_day(now) and '11:31' <= now.strftime('%H:%M') < '13:00':
            anchor = now.replace(hour=11, minute=31, second=0, microsecond=0)
        elif now.strftime('%H:%M') >= '15:01' or not engine.is_trading_day(now):
            day = engine.expected_bar_date(now)
            anchor = datetime.strptime(day+'1501', '%Y%m%d%H%M')
        else:
            return out('开盘后重新确认', '保留候选；尚无本交易时段的完整分钟证据')
    fresh=bool(q and engine.quote_fresh(q.get('updated_at'), anchor))
    if r['review'] and q:
        digits=''.join(c for c in str(q.get('updated_at','')) if c.isdigit())
        try:
            stamp=datetime.strptime(digits[:14],'%Y%m%d%H%M%S')
            fresh=stamp.date()==anchor.date() and stamp>=anchor.replace(minute=anchor.minute-1) and stamp<=now
        except ValueError:fresh=False
    if not fresh:
        return out('报价待更新', '没有对应时段的可靠报价，不生成入场区间')
    day=str(p.get('round_day',''))
    try:age=(anchor-datetime.strptime(day,'%Y%m%d')).days
    except ValueError:age=999
    if age>12 or age<0:return out('候选已过期', '等待新一轮筛选；持仓继续独立跟踪')
    price = float(q.get('price', 0) or 0)
    support, trigger, stop = [float(p.get(k, 0) or 0) for k in ('support','trigger','stop')]
    if not all(math.isfinite(x) and x > 0 for x in (price,support,trigger,stop)):
        return out('参考价待核验', '报价、支撑、突破或失效价缺失')
    if price <= stop:return out('失效价已破', '优先处理风险，暂停入场观察')
    if price < support:return out('支撑失守，等待修复', '现价已回到箱体上沿下方')
    bars = engine.normalize(daily)
    expected = engine.expected_bar_date(anchor)
    if len(bars)<60 or bars[-1][0] < expected:
        return out('日线待更新', '历史压力与价格口径尚未核验')
    # Raw minute OHLC must agree with overlapping daily highs/lows.
    byday = {b[0]:b for b in bars}
    overlap = [b for b in raw5 if len(b)>=6 and str(b[0])[:8] in byday and str(b[0])[:8]<anchor.strftime('%Y%m%d')]
    if not overlap or any(float(b[3])>byday[str(b[0])[:8]][3]*1.003 or float(b[4])<byday[str(b[0])[:8]][4]*.997 for b in overlap):
        return out('价格口径待核验', '日线与分钟线缺少一致的重叠数据')
    m5 = minute_evidence(raw5,anchor,5)
    m15 = minute_evidence(raw15,anchor,15)
    if r['review'] and (not m5.get('available') or abs(m5['close']/price-1)>.003):
        return out('收盘数据待核验','休市报价需与该时段最后一根完整5分钟收盘价一致')
    level = trigger if price >= trigger else support
    if price > level*(1+BAND_PCT):
        return out('等待回踩，不追高', '现价已高于对应参考位1.5%的入场观察范围')
    kind = ''
    # Preserve verified pullback evidence independently of entry-space restrictions.
    if (m5.get('available') and m5['low']<=level*1.003 and m5['low']>=level*.995
          and m5['close']>level*1.001 and m5['close']>max(m5['open'],m5['previous_close']) and price>=level*1.001):
        kind='回踩企稳'; evidence=m5
        r.update(pullback_confirmed=True, stamp=m5['stamp'])
    elif (m15.get('available') and m15['close']>trigger*1.001 and m15['low']>=trigger*.999
            and m15['close']>m15['open'] and m15['volume_ratio']>=BREAK_VOLUME and price>=trigger*1.001):
        kind='突破站稳'; evidence=m15; level=trigger
    if not kind:
        return out('等待量价确认', m5.get('reason') or '价格位置接近；尚未出现完整5分钟承接或15分钟放量站稳')
    lower,upper = round(level*1.001,2),round(level*(1+BAND_PCT),2)
    if not lower<=price<=upper:return out('等待回踩，不追高','现价已离开本次确认区间')
    # Confirmed historical pivot highs, not the breakout line treated as a target.
    history=[b for b in bars if b[0]<p.get('signal_date','')][-250:]
    highs=[b[3] for b in history]
    pivots=[highs[i] for i in range(2,len(highs)-2) if highs[i]>=max(highs[i-2:i]+highs[i+1:i+3]) and highs[i]>level*1.001]
    if not pivots:return out('上方压力待确认','历史数据没有可识别的上方压力，不虚构目标价')
    overhead=min(pivots);r['overhead']=round(overhead,2)
    room=(overhead/price-1)*100
    r.update(room_pct=round(room,2),risk_pct=round((price-stop)/price*100,2),stamp=evidence['stamp'])
    if overhead <= upper or room < MIN_ROOM_PCT*100:
        return out('临近压力，等待打开空间','距已识别压力不足1.5%或压力落在入场区间内；这是价格余量，不是原来的1.5倍盈亏比')
    r.update(ready=True,lower=lower,upper=upper)
    return out('买入观察 · '+kind, ('5分钟收回参考位并走强' if kind=='回踩企稳' else '15分钟整根站稳；量能≥历史同时间均量1.2倍')+'；仍需关注次根K线，非下单指令')


def enrich(p, quote=None, now=None):
    with _lock:data=copy.deepcopy(_cache.get(identity(p),{}))
    options=[q for q in (quote,data.get('quote')) if q]
    q=max(options,key=lambda q: ''.join(c for c in str(q.get('updated_at','')) if c.isdigit()),default={})
    try:r=evaluate(p,q,data.get('m5',[]),data.get('m15',[]),data.get('daily',[]),now)
    except (ValueError,TypeError,KeyError,IndexError,OverflowError):
        r=dict(ready=False,status='数据待核验',reason='字段缺失或数值异常',lower=0,upper=0)
    p['entry_fit']=r;p['current_status']=r['status']
    if q.get('price'):p.update(price=q['price'],quote_updated_at=q.get('updated_at'))
    return p


def rank(p):
    r=p.get('entry_fit',{})
    return (0 if r.get('pullback_confirmed') else 1 if r.get('ready') else 2, not r.get('ready',False), r.get('risk_pct',999) if r.get('ready') else 999,
            -r.get('room_pct',0), -float(p.get('score',0) or 0),p['code'])


def refresh():
    from bottom_volume_schedule import display
    from live_quotes import fetch_realtime_quotes
    from intraday_points import _fetch_bars
    from bottom_volume import _fetch
    picks=display(None)
    quotes=fetch_realtime_quotes([p['code'] for p in picks]) if picks else {}
    def fetch(p):
        try:
            data=dict(quote=quotes.get(p['code'],{}),m5=_fetch_bars(p['code'],'m5'),m15=_fetch_bars(p['code'],'m15'),daily=_fetch(p['code']))
            with _lock:_cache[identity(p)]=data
        except Exception as exc:
            print('bottom-entry',p['code'],type(exc).__name__)
    with ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(fetch,picks))
    keys={identity(p) for p in picks}
    with _lock:
        for key in list(_cache):
            if key not in keys:del _cache[key]


def start_background():
    global _started
    if _started:return
    _started=True
    def work():
        while True:
            started=time.monotonic()
            try:refresh()
            except Exception as exc:print('bottom-entry-refresh',type(exc).__name__)
            time.sleep(max(5,60-(time.monotonic()-started)))
    threading.Thread(target=work,name='bottom-volume-entry',daemon=True).start()
