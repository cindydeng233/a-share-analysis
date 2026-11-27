"""Price-specific intraday confirmations; no uncompleted candle confirmations."""
from datetime import datetime
from signal_rules import upward
from entry_methods import number
from intraday_trading import latest_slot
from trial_signals import SLOTS15, trading
from strategy_engine import expected_bar_date, quote_fresh, VERSION


def evaluate(stock, signal, action, now=None):
    now = now or datetime.now()
    levels = action.get('levels') or {}
    f = signal.get('strategy_features') or {}
    m = ((signal.get('minute_resonance') or {}).get('minute_resonance') or {}).get('m15') or {}
    e = m.get('entry_evidence') or {}
    price = number(stock.price)
    valid = f.get('version') == VERSION and f.get('bar_date') == expected_bar_date(now)
    live = valid and trading(now) and quote_fresh(stock.updated_at, now)
    fresh = live and m.get('available') and e.get('available') and e.get('stamp') == latest_slot(now,SLOTS15) and m.get('last_stamp') == e.get('stamp')
    result = {}
    day = signal.get('stabilize_day') or {}
    anchor = str(day.get('date','')).replace('-','')
    bar_date = str(f.get('bar_date','')).replace('-','')
    aligned = str(signal.get('bar_date','')).replace('-','') == bar_date
    near = number(day.get('low')) if signal.get('stabilize_confirmed') and aligned and len(anchor)==8 and anchor <= bar_date else 0
    for key, label in [('add','支撑'),('structural','结构支撑'),('reduce','压力'),('breakout','突破'),('stop','失效')]:
        level = near if key=='add' else number(levels.get('add' if key=='structural' else key))
        if level <= 0:
            result[key] = dict(price=0,status='',tone='neutral',detail='有效结构价格暂未形成')
            continue
        buffer = max(.01, level*.001, number(f.get('atr'))*.15)
        up = key in ('reduce','breakout')
        threshold = level+buffer if up else level-buffer
        status,tone = '', 'neutral'
        if live:
            close = number(e.get('close'))
            # Volume is compared against completed bars from the same time slot.
            confirmed = fresh and number(e.get('volume_ratio')) >= 1.2 and ((upward(level,number(f.get('atr')),price,e,m.get('rising'))) if up else (0 < close <= threshold and price <= threshold and m.get('falling') and close < number(e.get('open'))))
            if confirmed:
                status,tone = ('15分钟有效突破','up') if up else ('15分钟确认跌破','down')
            elif (up and price > level) or (not up and price < level):
                status,tone = ('越过·待确认','neutral') if up else ('跌破·待确认','neutral')
            elif fresh and up and number(e.get('previous_close')) >= threshold and close < level and price < level:
                status,tone = '突破失败','down'
            elif fresh and not up and 0 < number(e.get('previous_close')) <= threshold and close > level and price > level:
                status,tone = '已收回·跌破未确认','neutral'
        detail = f'{label}基准：{level:.2f}；日线日期：{f.get("bar_date","待更新")}；15分钟确认线：{threshold:.2f}。已完成15分钟收盘及现价越过确认线，方向一致、收阳/收阴且同时间段量比≥1.2才确认。盘中确认不等于日线确认。'
        if key=='add': detail += f'近端观察依据：已确认企稳日最低价；企稳日期：{anchor}。不是对未来承接的保证。'
        if key=='structural': detail += f'结构依据：{levels.get("add_basis","待确认")}；确认日期：{levels.get("add_anchor_date","待确认")}。'
        if not live: detail += '当前非交易时段或数据未对齐，暂停盘中确认。'
        result[key] = dict(price=level,status=status,tone=tone,detail=detail)
    return result
