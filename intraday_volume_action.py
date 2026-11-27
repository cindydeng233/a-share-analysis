from fast_dates import minute_date
"""Completed five-minute price/volume paths, independent of daily trend gates."""
from datetime import datetime
from html import escape
from strategy_engine import quote_fresh
from intraday_trading import latest_slot
from trial_signals import trading, SLOTS5, SLOTS15

VERSION=3

def evaluate(stock, signal, now=None):
 now=now or datetime.now()
 def out(label,detail,tone='neutral',side='',level=0,confirmed=False,note=''):
  return dict(version=VERSION,label=label,detail=detail,tone=tone,side=side,level=level,confirmed=confirmed,note=note)
 if not trading(now):return out('休市参考','等待下一交易时段')
 if not quote_fresh(stock.updated_at,now):return out('报价延迟','现价超过3分钟未更新')
 m=(signal.get('minute_resonance') or {}).get('minute_resonance') or {}
 f=m.get('m5') or {};c=f.get('trade_context') or {};bars=c.get('recent_bars') or []
 expected=latest_slot(now,SLOTS5)
 # 行情源常在收线后数十秒才补齐；允许最多落后一根已完成5分钟K线，
 # 但不接受更旧数据，避免所有股票在接口轻微延迟时统一变成待确认。
 try:
  lag=(minute_date(expected)-minute_date(c.get('stamp',''))).total_seconds()/60 if expected and c.get('stamp') else 999
 except ValueError:lag=999
 if lag<0 or lag>5:return out('分钟线待更新','等待最新已完成5分钟K线')
 if lag>0:
  note_lag='行情源落后1根5分钟K线，以下为最近已完成K线判断。'
 else: note_lag=''
 if len(bars)<3:return out('量价数据待补齐','至少需要3根已完成5分钟K线')
 slots=[now.strftime('%Y%m%d')+s for s in SLOTS5 if now.strftime('%Y%m%d')+s<=c['stamp']]
 if [b[0][:12] for b in bars[-3:]]!=slots[-3:]:return out('分钟线不连续','等待连续3根已完成5分钟K线')
 last,prev,older=bars[-1],bars[-2],bars[-3]
 price=float(stock.price or 0);close=last[2];atr=c.get('minute_atr',0)
 margin=max(.01,close*.0015,atr*.2)
 e=f.get('entry_evidence') or {}
 ratio=e.get('volume_ratio',0) if e.get('available') and e.get('stamp')==c['stamp'] else 0
 same=bool(ratio>0);local=last[5]/(sum(b[5] for b in bars[:-1])/len(bars[:-1])) if sum(b[5] for b in bars[:-1])>0 else 0
 volume=same and ratio>=1.2 and local>=1.1
 shrinking=prev[5]<older[5]*.85
 width=max(last[3]-last[4],.01);upper=(last[3]-close)/width;position=(close-last[4])/width
 prior_high=max(b[3] for b in bars[:-1]);support=c.get('support') or c.get('opening_low',0)
 breakout=c.get('opening_high') or prior_high
 vwap=c.get('vwap',0)
 m15=m.get('m15') or {};fresh15=m15.get('available') and m15.get('last_stamp','')[:12]==latest_slot(now,SLOTS15)
 headwind=fresh15 and m15.get('falling')
 # Use pre-signal ranges so the impulse cannot inflate its own chase allowance.
 typical=sum(max(.01,b[3]-b[4]) for b in bars[:-1])/len(bars[:-1])
 surge=close-prev[2]>max(typical*2,close*.008)
 stretched=vwap>0 and price-vwap>max(typical*4,price*.02)
 note=f"5分钟收线 {c['stamp']}；同时间量比 {ratio:.2f}（{'可用' if same else '缺失'}）；局部量比 {local:.2f}；15分钟{'偏弱' if headwind else '偏强' if fresh15 and m15.get('rising') else '方向待确认'}。{note_lag}VWAP为分钟收盘价加权近似值；量价迹象不等于主力买入。"
 def signal_out(label,detail,tone,side='',level=0,confirmed=False):
  if lag>0:
   # A delayed bar may explain recent behavior, never issue a fresh execution range.
   return out(label.replace('买点确认','买入观察').replace('减仓确认','风险观察')+'（延迟参考）',
              '依据 '+c['stamp'][8:10]+':'+c['stamp'][10:12]+' 收线，等待新K线', 'neutral',note=note)
  r=out(label,detail,tone,side,level,confirmed,note)
  if side=='buy':
   if not confirmed:
    return out('回踩观察｜转强待确认',detail,'neutral',note=note)
   if surge or stretched:
    return out('急拉偏离｜等待消化','等待回踩或横盘，不追涨','neutral',note=note)
   # Fixed to the reclaimed structural high, never centered on the impulse close.
   lower=round(level+margin,2);upper_bound=round(level+2*margin,2)
   if not lower<=price<=upper_bound or close>upper_bound or price<=support:
    return out('已离开入场区｜等待下一次机会',f'原观察区间 {lower:.2f}～{upper_bound:.2f}，不追价','neutral',note=note)
   r.update(lower=lower,upper=upper_bound,entry_basis='回踩或平台高点',detail=detail)
   return r
  # Only a narrow, still-current range is actionable; never drag an old range with spot.
  if side and abs(price-close)<=margin and (side!='buy' or price>=level-margin):
   r.update(lower=round(max(.01,close-margin),2),upper=round(close+margin,2))
  elif side:
   r.update(label='现价已离开信号区间',tone='neutral',side='',confirmed=False,detail='等待新一根量价确认')
  return r
 if support>0 and close<support-margin:
  failed=prev[2]<support-margin and last[3]>=support-margin and close<prev[2] and last[3]<=support+margin
  if failed:return signal_out('支撑失守｜减仓确认','反抽未收回支撑','down','sell',support,True)
  if volume or (prev[2]<support-margin and close<prev[2]):return signal_out('放量下跌｜风险观察' if volume else '支撑失守｜风险观察',f'失守位置：{support:.2f}','down')
 if breakout>0 and prev[3]>breakout+margin and close<breakout-margin and close<prev[2] and position<.4:
  return signal_out('冲高回落｜减仓观察',f'跌回突破位 {breakout:.2f}','down','sell',breakout)
 if volume and upper>=.5 and last[3]>=prior_high-margin and close<=prev[2]+margin:
  return signal_out('放量滞涨｜回落预警',f'关注 {prior_high:.2f} 是否守住','neutral')
 # A retest must follow an earlier breakout, with lighter volume and a firm close.
 held=breakout>0 and older[2]>breakout+margin and abs(prev[4]-breakout)<=margin*2 and prev[2]>=breakout-margin
 if held and shrinking and volume and close>prev[3]+margin and position>=.65:
  return signal_out('回踩守住｜试仓观察','突破回踩高点，量能响应','up','buy',prev[3],not headwind)
 anchors=[x for x in (support,vwap) if x>0 and abs(prev[4]-x)<=margin*2]
 absorbed=bool(anchors and shrinking and prev[4]>=older[4]-margin and prev[2]>prev[1] and prev[2]>=prev[4]+(prev[3]-prev[4])*.6 and last[4]>=prev[4]-margin and close>prev[2])
 if absorbed:
  if volume and close>prev[3]+margin and position>=.65:
   return signal_out('回踩转强｜试仓观察','突破回踩小高点，量能响应','up','buy',prev[3],not headwind)
  return signal_out('承接改善｜等待转强',f'观察位 {min(anchors):.2f}，尚未突破回踩高点','neutral')
 # An earlier impulse plus three complete, quiet bars above its breakout.
 if len(bars)>=6 and [b[0][:12] for b in bars[-6:]]==slots[-6:]:
  impulse=bars[-5];platform=bars[-4:-1];base=max(b[3] for b in bars[:-5])
  top=max(b[3] for b in platform);floor=min(b[4] for b in platform)
  consolidated=(impulse[2]>base+margin and impulse[2]>impulse[1]
                and floor>=base and top-floor<=max(typical*1.5,close*.006)
                and all(b[5]<impulse[5]*.85 for b in platform))
  if consolidated and volume and close>top+margin and position>=.65:
   return signal_out('平台再突破｜试仓观察','上攻后横盘缩量，重新放量突破','up','buy',top,not headwind)
 if volume and close>prior_high+margin and position>=.75 and close>vwap:
  if surge or stretched:return signal_out('急拉偏离｜等待消化','等待回踩或横盘，不追涨','neutral')
  return signal_out('放量上攻｜等待回踩',f'突破观察位 {prior_high:.2f}，承接未确认','up')
 if close<prev[2] and last[5]<prev[5]*.85:return signal_out('缩量回落｜止跌未确认','等待低点稳定与承接','neutral')
 if volume and close<last[1] and position<=.25:return signal_out('放量下跌｜风险观察','卖压增加，观察支撑','down')
 # Informational tier: price structure can warn before volume confirmation.
 # These paths never supply an executable range or set confirmed=True.
 if support>0 and close<support-margin:
  return signal_out('支撑下方｜失守预警',f'关注能否收回 {support:.2f}，尚非减仓确认','down')
 if upper>=.5 and last[3]>=prev[3] and close<=prev[2]+margin:
  return signal_out('冲高乏力｜回落预警','上影较长、价格推进不足，尚未确认转弱','neutral')
 if breakout>0 and all(b[2]>breakout+margin for b in bars[-3:]):
  return signal_out('日内偏强｜突破仍守住',f'连续收线守住 {breakout:.2f}，等待回踩机会','up')
 rising=close>prev[2]>older[2] and last[4]>=prev[4]>=older[4]
 falling=close<prev[2]<older[2] and last[3]<=prev[3]<=older[3]
 if rising and close>vwap+margin:
  return signal_out('上攻增强｜提前关注','收盘与低点连续抬高，量能或买点仍待确认','up')
 if falling and vwap>0 and close<vwap-margin:
  return signal_out('日内偏弱｜下行延续','收盘与高点连续降低，关注支撑承接','down')
 if vwap>0 and last[3]>=vwap-margin and close<vwap-margin and close<last[1]:
  return signal_out('日内偏弱｜反抽无力',f'反抽未站回均价 {vwap:.2f}，尚非减仓确认','down')
 if vwap>0 and all(b[2]>vwap+margin for b in bars[-3:]):
  return signal_out('日内偏强｜均价线上方',f'近3根收线在均价 {vwap:.2f} 上方，尚无确认买点','up')
 if vwap>0 and all(b[2]<vwap-margin for b in bars[-3:]):
  return signal_out('日内偏弱｜均价线下方',f'近3根收线在均价 {vwap:.2f} 下方，观察修复','down')
 if not same:return signal_out('量能待确认','同时间量能不足，暂不确认放量','neutral')
 return signal_out('暂无日内买卖信号','等待回踩承接、突破或冲高转弱','neutral')

def render(r):
 if r.get('side')=='buy' and r.get('version',0)<VERSION:
  r=dict(r,label='历史买点待核验',detail='等待按回踩转强规则重新计算',tone='neutral',lower=0,upper=0)
 esc=lambda x:escape(str(x),quote=True)
 detail=r['detail']
 if r.get('lower') and r.get('upper'):detail=f"{'试仓' if r['side']=='buy' else '减仓'}参考：{r['lower']:.2f}～{r['upper']:.2f}"
 return f"<div class='operation-compact' tabindex='0' title='{esc(r.get('note',''))}'><p class='explanation-head status-{r['tone']}'>{esc(r['label'])}</p><p class='explanation-head operation-price status-{r['tone']}'>{esc(detail)}</p></div>"
