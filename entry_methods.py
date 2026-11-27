"""Read-only entry assessments from completed structural and minute data."""
from datetime import datetime
import math
from signal_rules import upward, meaningful
from position_trend import entry_allowed
from strategy_engine import expected_bar_date, quote_fresh, VERSION
from intraday_trading import latest_slot
from trial_signals import trading, SLOTS5, SLOTS15


def number(value):
    try:
        value = float(value or 0)
        return value if math.isfinite(value) else 0
    except (TypeError, ValueError):
        return 0


def assess(stock, signal, action, now=None):
    now = now or datetime.now()
    f = signal.get('strategy_features') or {}
    levels = action.get('levels') or {}
    t = action.get('intraday') or {}
    price = number(stock.price)
    stop, pressure = number(levels.get('stop')), number(levels.get('reduce'))
    minute = (signal.get('minute_resonance') or {}).get('minute_resonance') or {}
    m5, m15 = minute.get('m5') or {}, minute.get('m15') or {}
    c, e = m5.get('trade_context') or {}, m15.get('entry_evidence') or {}
    fresh5 = bool(m5.get('available') and c.get('stamp') == latest_slot(now, SLOTS5) and c.get('stamp'))
    fresh15 = bool(m15.get('available') and m15.get('last_stamp') == latest_slot(now, SLOTS15) and m15.get('last_stamp'))
    valid = f.get('version') == VERSION and f.get('bar_date') == expected_bar_date(now)
    blocked = ''
    if not valid or action.get('label') in ('数据不足', '数据待更新'):
        blocked = '数据待更新'
    elif not trading(now):
        blocked = '非交易时段·待确认'
    elif not quote_fresh(stock.updated_at, now) or not fresh5 or not fresh15:
        blocked = '分钟或行情数据待更新'
    elif stop <= 0 or price <= 0:
        blocked = '失效依据不足'
    elif price <= stop or number(c.get('day_low')) <= stop:
        blocked = '结构失效·停止入场'
    elif action.get('label') in ('退出风险', '趋势转弱', '止损', '回避', '减仓', '暂缓') or t.get('side') in ('risk','sell'):
        blocked = '风险优先·暂停入场'
    elif not entry_allowed(signal,now):
        blocked = '20日线底仓未转强或数据待确认·暂缓入场'

    def setup(kind, name, basis):
        return dict(kind=kind, name=name, status=blocked or '参考位置暂未形成',
                    tone='down' if '失效·' in blocked or '风险优先' in blocked else 'neutral',
                    lower=0, upper=0, stop=stop, pressure=pressure, basis=basis,
                    actionable=False, relevant=False, confirmation='待确认', space='暂无法评估')

    pull = setup('pullback', '回踩买入', '日内支撑回踩＋5分钟止跌、15分钟转强')
    brk = setup('breakout', '突破买入', '日线前20日高点＋已完成15分钟放量站上')
    left = setup('left', '左侧试仓', '日线结构支撑＋缩量、探低收回')
    choices = [pull, brk, left]

    def zone(item, lower, upper, relevant, confirmed, confirmation):
        lower, upper = round(lower, 2), round(upper, 2)
        if lower <= stop or upper < lower or lower <= 0:
            return
        item.update(lower=lower, upper=upper, relevant=bool(relevant))
        mid = (lower + upper) / 2
        item.update(reference=mid, loss_pct=(stop / mid - 1)*100)
        if pressure > 0:
            item['gain_pct'] = (pressure / mid - 1)*100
            item['space'] = '较充足' if pressure > upper and (pressure-upper)/(upper-stop) >= 2 else '偏小'
        if item['kind']=='breakout' and pressure<=lower:
            item.update(space='上方空间待评估',gain_pct=None)
        if blocked:
            # No stale or invalid entry range is presented as a current opportunity.
            item.update(lower=0, upper=0, relevant=False)
            return
        in_zone = lower <= price <= upper
        item['confirmation'] = confirmation if confirmed else '待确认'
        if not relevant:
            item['status'] = '等待接近参考区间'
        elif not in_zone:
            item['status'] = '现价不在参考区间·等待'
        elif item['space'] != '较充足':
            item['status'] = '上方空间偏小·暂缓' if item['space']=='偏小' else '突破上方目标待评估' if item['kind']=='breakout' else '上方压力待确认'
        elif confirmed:
            item.update(status={'pullback':'回踩买点触发','breakout':'突破买点触发','left':'左侧试仓条件满足'}[item['kind']], tone='up', actionable=True)
        else:
            item['status'] = {'pullback':'等待回踩止跌','breakout':'等待放量突破','left':'等待下跌缓和'}[item['kind']]

    if t.get('side') == 'buy' and number(t.get('lower')) and number(t.get('upper')):
        zone(pull, number(t['lower']), number(t['upper']), True, bool(t.get('triggered')), '企稳转强')

    trigger, cap = number(levels.get('breakout')), number(levels.get('entry_max'))
    if trigger > stop and cap >= trigger and f.get('contract') and entry_allowed(signal,now):
        confirmed = bool(fresh15 and e.get('stamp') == m15.get('last_stamp')
                         and upward(trigger,number(f.get('atr')),price,e,m15.get('rising'))
                         and number(e.get('close')) <= cap and number(e.get('day_low')) > stop)
        zone(brk, trigger, cap, trigger*.98 <= price <= cap, confirmed, '放量站上突破位')

    structure = f.get('pullback_structure') or {}
    support = number(structure.get('price'))
    if structure.get('version') == 4 and structure.get('source') in ('前平台','抬高低点','确认前低') and support > stop:
        left['basis'] = '日线'+structure['source']+' '+str(structure.get('anchor_date',''))
        eased = bool(f.get('shrink') and fresh5 and number(c.get('high')) > number(c.get('low'))
                     and support*.992 <= number(c.get('low')) <= support*1.008
                     and number(c.get('close')) >= support and number(c.get('close')) > number(c.get('open'))
                     and number(c.get('low')) >= number(c.get('previous_low'))
                     and (number(c.get('close'))-number(c.get('low')))/(number(c.get('high'))-number(c.get('low'))) >= .7
                     and meaningful(number(c.get('open')),number(c.get('close')),number(c.get('minute_atr'))))
        zone(left, support*.995, support*1.005, abs(price/support-1) <= .015, eased, '下跌缓和；右侧尚未确认')
        if t.get('side') == 'buy' and t.get('triggered') and left.get('actionable'):
            left.update(actionable=False, tone='neutral', status='已有右侧确认·优先回踩买入', confirmation='右侧已确认')

    eligible = [x for x in choices if x['relevant'] and x['lower']]
    priority = {'pullback':0,'breakout':1,'left':2}
    eligible.sort(key=lambda x: (not x['actionable'], x['space']!='较充足', priority[x['kind']]))
    primary = eligible[0] if eligible else dict(kind='none',name='暂无合适入场',status=blocked or '等待回踩或整理',tone='down' if '失效·' in blocked or '风险优先' in blocked else 'neutral',lower=0,upper=0,actionable=False,confirmation='待确认',space='暂无法评估',basis='当前缺少满足条件的入场位置',stop=stop,pressure=pressure)
    return dict(primary=primary, choices=choices, version=1)
