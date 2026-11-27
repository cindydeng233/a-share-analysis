"""Closed-daily stabilization stages, evaluated sequentially without future bars."""
from strategy_engine import closed_rows, ema

def calculate(rows, now=None):
 b=closed_rows(rows,now)
 if len(b)<35:return {'available':False}
 c=[r[2] for r in b];dif=[x-y for x,y in zip(ema(c,12),ema(c,26))];dea=ema(dif,9)
 anchor=None;broken=False;count=0;launch=None;retested=False;last_exit=None;uptrend=None
 for i in range(20,len(b)):
  r=b[i];ma5=sum(c[i-4:i+1])/5;old5=sum(c[i-5:i])/5
  ma20=sum(c[i-19:i+1])/20;old20=sum(c[i-20:i])/20
  atr=sum(max(b[j][3]-b[j][4],abs(b[j][3]-c[j-1]),abs(b[j][4]-c[j-1])) for j in range(i-13,i+1))/14
  margin=max(.01,.2*atr)
  anchor_failed=False
  if anchor and i-anchor['index']>20:
   anchor=None
  if anchor and (r[4]<anchor['low']-anchor['margin'] or r[2]<anchor['low']-anchor['margin']):
   anchor=None;broken=True;anchor_failed=True
  if anchor is None and r[4]<=min(x[4] for x in b[i-5:i]) and r[2]>=r[1] and r[2]>=r[4]+(r[3]-r[4])*.5:
   anchor={'low':r[4],'date':r[0],'index':i,'margin':margin};broken=False
  held=bool(anchor and i-anchor['index']>=2 and c[i]>=c[i-1])
  count=count+1 if c[i]>ma5 else 0
  stable=held and count>=2 and ma5>=old5
  trigger=max(x[3] for x in b[i-5:i]);meanvol=sum(x[5] for x in b[i-5:i])/5
  ratio=r[5]/meanvol if meanvol>0 else None
  momentum=dif[i]>dif[i-1] and dif[i]-dea[i]>dif[i-1]-dea[i-1]
  started=c[i]>trigger+margin and ratio is not None and ratio>=1.3 and momentum
  if launch and i>launch['index'] and r[4]<=launch['price']+margin and c[i]>=launch['price']:
   retested=True
  # Only pivots with two completed bars on either side are known at this point.
  pivots=[j for j in range(max(2,i-20),i-1) if b[j][4]<min(b[j-1][4],b[j-2][4]) and b[j][4]<=min(b[j+1][4],b[j+2][4])]
  prior_protect=launch['protect'] if launch else 0
  prior_pivot=launch.get('pullback',0) if launch else 0
  exited=False
  if launch and c[i]<prior_protect:
   last_exit=dict(launch,exit_date=r[0],reason='日线收盘跌破保护位');launch=None;retested=False;exited=True;uptrend=None
  if started and launch is None and not exited:
   support=b[pivots[-1]][4] if pivots else r[4]
   launch={'index':i,'price':trigger,'confirmed_price':trigger+margin,'date':r[0],
           'protect':support,'protect_date':b[pivots[-1]][0] if pivots else r[0],
           'protect_known':r[0],'pullback':0}
   last_exit=None
  if launch and not exited:
   after=[j for j in pivots if j>launch['index'] and b[j][4]>launch['protect'] and b[j][4]<c[i]]
   if after:
    j=after[-1];launch.update(protect=b[j][4],protect_date=b[j][0],protect_known=r[0],pullback=b[j][4])
  strong=bool(launch and retested and c[i]>ma20 and ma20>=old20 and c[i]>c[i-1])
  if uptrend and (c[i]<uptrend['low'] or c[i]<ma20 or ma20<=old20):uptrend=None
  if launch:
   for j in reversed(pivots):
    if j<=launch['index'] or b[j][4]<prior_protect or b[j][4]<=b[launch['index']][4]:continue
    high=max(x[3] for x in b[launch['index']:j+1])
    if c[i]>high+margin and ratio is not None and ratio>=1.3 and c[i]>ma20 and ma20>old20:
     if not uptrend or b[j][4]>uptrend['low']:
      uptrend=dict(date=r[0],low=b[j][4],low_date=b[j][0],high=high)
     break
  stage,tone=('波段转强','up') if strong else ('反弹启动','up') if launch else ('企稳确认','up') if stable else ('止跌观察','neutral') if held else ('企稳失效','down') if broken else ('波段偏弱｜未止跌','down')
  operation='等待企稳';reason='';level=0
  observation_stage,observation_tone=('企稳确认','up') if stable else ('止跌观察','neutral') if held else ('波段偏弱｜未止跌','down')
  observation_reason=''
  if not stable and c[i]>trigger+margin and not started:
   observation_stage,observation_tone='反弹尝试','neutral'
   observation_reason='、'.join(x for x,ok in [('量能确认',ratio is not None and ratio>=1.3),('MACD动能确认',momentum)] if not ok)+'不足'
  if not launch:
   stage,tone=observation_stage,observation_tone
   operation='关注回踩' if stable else '等待启动确认' if observation_stage=='反弹尝试' else '等待企稳'
   reason=observation_reason
   if anchor_failed:stage,tone='企稳失效','down'
  if launch:
   operation='持有观察'
   if i>launch['index']:stage='波段转强' if strong else '反弹延续'
   prev5=sum(c[i-5:i])/5;ma10=sum(c[i-9:i+1])/10
   reduce_ma=c[i]<ma5 and c[i-1]<prev5 and ma5<prev5 and c[i]<ma10
   reduce_pivot=prior_pivot>0 and c[i]<prior_pivot and r[2]<r[1] and ratio is not None and ratio>=1.5
   upper=r[3]-max(r[1],r[2]);width=max(.01,r[3]-r[4])
   stall=ratio is not None and ratio>=1.3 and r[3]>=trigger-margin and upper/width>=.5 and c[i]<=c[i-1]
   if reduce_ma or reduce_pivot:
    stage,tone,operation,level='反弹转弱','down','减仓提醒',2
    reason='连续失守5日线＋5日线向下＋跌破10日线' if reduce_ma else '放量阴线跌破确认回踩低点'
   elif c[i]<ma5 or c[i]<launch['price'] or stall:
    stage,tone,operation,level='启动后回落','neutral','减仓观察',1
    reason='收盘跌回原突破位' if c[i]<launch['price'] else '收盘跌破5日线' if c[i]<ma5 else '压力附近放量滞涨'
   if uptrend and level==0:
    stage,tone='上升趋势确认','up'
  elif last_exit and last_exit['exit_date']==r[0]:
   stage,tone,operation,level='反弹结束','down','清仓提醒',3;reason=last_exit['reason']
 next_ma=sum(c[-4:])/4
 next_trigger=max(r[3] for r in b[-5:])
 return dict(version=2,lifecycle_revision=4,uptrend=uptrend,observation_stage=observation_stage,observation_tone=observation_tone,observation_reason=observation_reason,available=True,asof=b[-1][0],stage=stage,tone=tone,operation=operation,reason=reason,exit_level=level,last_exit=last_exit,ma5=ma5,count=min(count,2),ma5_rising=ma5>=old5,anchor=anchor,launch=launch,trigger=next_trigger,trigger_confirm=next_trigger+margin,ma5_next=next_ma,volume_ratio=ratio,momentum=momentum,
  note='仅使用已完成日线；止跌候选为近5日新低后收阳且收在振幅上半区，随后至少两日守住固定低点（容差为候选日0.2ATR）。企稳还需连续两日收于各自5日线上且5日线不下降。启动须收盘突破此前5日高点+0.2ATR、成交量达到此前5日均量1.3倍且MACD动能改善。波段转强还需启动后回踩守住、再次上涨，并站上走平或上升的20日线。参数为初版规则，尚未经胜率验证。')
