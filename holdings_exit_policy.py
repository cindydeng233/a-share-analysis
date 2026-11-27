"""Shared daily profit-taking overlay. Bars use date/open/high/low/close/volume."""
def apply(lot,bars,result):
    if lot.get('strategy') in ('setup','reversal'):
        from opportunity_wave_policy import apply as wave_apply
        return wave_apply(lot,bars,result)
    if result.get('exit_date') or result.get('status') in ('数据待确认','跌破待确认'):return result
    if len(bars)<10:return result
    start=max(lot['date'],lot.get('tracking_start',lot['date']))
    episode='';reason='';weak=False
    for i in range(9,len(bars)):
        row=bars[i]
        if row[0]<start:continue
        ma5=sum(b[4] for b in bars[i-4:i+1])/5
        prev5=sum(b[4] for b in bars[i-5:i])/5
        ma10=sum(b[4] for b in bars[i-9:i+1])/10
        weak=row[4]<ma5
        if row[4]>=ma5 and ma5>=prev5:
            episode='';reason=''
        pair=weak and bars[i-1][0]>=start and bars[i-1][4]<prev5 and ma5<prev5 and row[4]<ma10
        # Two bars on each side confirm a swing low; confirmation must predate this bar.
        pivots=[j for j in range(max(2,i-40),i-2) if bars[j][0]>=start and bars[j][3]<min(bars[j-1][3],bars[j-2][3]) and bars[j][3]<=min(bars[j+1][3],bars[j+2][3])]
        avg=sum(b[5] for b in bars[i-5:i])/5
        broken=bool(pivots and row[4]<row[1] and avg>0 and row[5]>=avg*1.5 and row[4]<bars[pivots[-1]][3])
        if pair or broken:
            episode=episode or row[0]
            reason='连续两日低于5日线、5日线向下且收盘跌破10日线' if pair else '放量阴线跌破此前已确认回踩低点'
    profit=(result.get('price') or bars[-1][4])>lot['cost']
    prefix='止盈' if profit else '风险'
    if episode:
        done=any(s['date']>=episode for s in lot.get('sales',[]))
        result.update(reduction_episode=episode,reduction_done=done,status='本轮已减仓，继续跟踪' if done else prefix+'减仓',tone='neutral' if done else 'down')
        result['reason']=reason+'；确认日 '+episode+'；'+('本轮已记录卖出，不重复要求减仓；剩余仓位按保护位跟踪' if done else '按可卖数量考虑部分减仓，剩余仓位按保护位跟踪')
        if lot['qty']<=100 and not done:result['reason']+='；当前仅100股或不足100股，请按券商数量规则决定是否整笔退出'
        if profit:result['reason']+='；浮盈未扣费用'
    elif weak:
        result.update(status=prefix+'观察｜跌破5日线',tone='neutral',reason='日线低于5日线，尚未满足减仓确认条件；保护位仍有效')
    elif lot.get('analysis',{}).get('reduction_episode'):
        result.update(status='转弱缓解',tone='neutral',reason='收盘回到5日线之上且均线不再下行，不自动形成加仓信号')
    if result.get('status','').startswith(('止盈','风险','本轮','转弱')):
        result['reason']+='；日线依据 '+bars[-1][0]
    return result

RULES='有效跌破保护位优先清仓：连续两根已完成5分钟收盘跌破，第二根低至少0.3%，或单根低至少1.5%；日线收盘跌破亦清仓。盈利时首次破5日线提示止盈观察；连续两日低于5日线、5日线向下且收盘破10日线，或放量阴线（前5日均量1.5倍）跌破此前已确认回踩低点，提示止盈减仓。亏损时称风险减仓。回踩低点采用左右各两根日线确认。清仓提醒反弹不撤销；本轮已记录减仓则不重复要求减仓。均线恢复不自动提示买回。ATR移动止盈尚未启用。'
