"""Completed daily bars govern opportunity holdings; fixed stop remains upstream."""
REVISION = 1


def apply(lot, bars, result):
    if result.get('exit_date') or result.get('status') in ('数据待确认', '跌破待确认'):
        return result
    if len(bars) < 21:
        result.update(status='波段数据待确认', tone='neutral', reason='波段判断需要至少21根完整日线；原失效价止损继续有效')
        return result
    start = max(lot['date'], lot.get('tracking_start', lot['date']))
    minute_missing = result.get('status') == '分钟确认待更新'
    episode = ''
    protection = None
    protection_known = -1
    previous_pivot = None
    trend = False
    reason = ''
    for i in range(20, len(bars)):
        r = bars[i]
        if r[0] < start:
            continue
        ma = lambda n, end: sum(b[4] for b in bars[end-n+1:end+1])/n
        m5, m10, m20 = (ma(n, i) for n in (5, 10, 20))
        p10, p20 = ma(10, i-1), ma(20, i-1)
        # Pivot becomes usable only AFTER both right-hand bars have completed.
        j = i-3
        if j >= 2 and bars[j][0] >= start and bars[j][3] < min(bars[j-1][3], bars[j-2][3]) and bars[j][3] <= min(bars[j+1][3], bars[j+2][3]):
            low = bars[j][3]
            rising = previous_pivot is not None and low > previous_pivot
            if rising and r[4] > max(b[2] for b in bars[j-2:j+3]) and m20 >= p20:
                trend = True
            previous_pivot = low
            # Only higher, confirmed pullbacks near/above MA20 are major protection.
            if trend and low >= m20*.98 and low < r[4]:
                if protection is None or low > protection:
                    protection = low
                    protection_known = i
        if lot['strategy'] == 'setup' and m20 > p20 and r[4] > max(b[2] for b in bars[i-5:i]) and previous_pivot is not None:
            trend = True
        avg = sum(b[5] for b in bars[i-5:i])/5
        heavy = avg > 0 and r[5] >= 1.5*avg and r[4] < r[1]
        weaker = r[4] < bars[i-1][4] < bars[i-2][4]
        pair = r[4] < m10 and bars[i-1][4] < p10 and m10 < p10
        broken = previous_pivot is not None and r[4] < previous_pivot
        if r[4] >= m10 and m10 >= p10:
            episode = ''
        if pair and (weaker or (heavy and broken)):
            episode = episode or r[0]
            reason = '连续两日收盘低于10日线且10日线向下，并有连续收盘走低或放量破坏回踩结构'
        # Apply newly introduced exit rules to the latest bar only, not old closed trades.
        if i != len(bars)-1:
            continue
        result.update(wave_policy_revision=REVISION, wave_trend=trend, wave_protection=protection,
                      reduction_episode=episode, reduction_done=False)
        structure_exit = trend and protection is not None and i-1 > protection_known and r[4] < protection and bars[i-1][4] < protection
        trend_exit = trend and broken and m20 < p20 and r[4] < m20 and bars[i-1][4] < p20
        if structure_exit or trend_exit:
            result.update(status='退出条件触发', tone='down', exit_date=r[0], exit_kind='波段结构退出',
                          reason='连续两日收盘跌破波段保护位' if structure_exit else '连续两日收盘低于20日线、20日线向下且主要回踩结构破坏')
        elif episode:
            done = any(s['date'] >= episode for s in lot.get('sales', []))
            status = '本轮已减仓，继续跟踪' if done else '转弱预警｜未到整笔退出条件' if lot['qty'] <= 100 else '减仓观察'
            result.update(status=status, tone='neutral' if done or lot['qty'] <= 100 else 'down', reduction_done=done,
                          reason=reason+'；'+('本轮已减仓，不重复要求卖出' if done else '仅提示部分减仓，不自动升级为清仓；剩余仓位跟踪失效价和波段结构'))
        elif r[4] < m10:
            result.update(status='趋势转弱｜关注承接', tone='neutral', reason='收盘低于10日线，尚未满足减仓确认条件')
        elif r[4] < m5:
            result.update(status='回调观察｜波段保护仍有效', tone='neutral', reason='收盘低于5日线，仅表示短期节奏转弱，不作为止盈卖点')
        else:
            result.update(status='波段持有｜趋势仍在' if trend else '持有跟踪｜等待趋势确认', tone='up' if trend else 'neutral',
                          reason='20日线和已确认回踩结构用于波段跟踪；均线恢复不自动提示买回')
        result['reason'] += '；日线依据 '+r[0]+'；初始失效价止损优先'
        if minute_missing:
            result['reason'] += '；分钟确认数据待更新，以上仅为日线判断'
    return result


RULES='整理蓄势/低位反转：原失效价有效跌破仍优先清仓。5日线仅提示回调；连续两日收盘低于10日线且10日线向下，并伴随连续收盘走低或放量破坏回踩结构，提示部分减仓。100股及以下不将减仓升级为清仓。趋势成立后，连续两日收盘破已确认波段保护位，或连续两日低于20日线、20日线向下且回踩结构破坏，提示清仓。回踩低点需左右各两根日线确认，保护位只上移。仅用完整日线；不使用成本决定技术退出。'
