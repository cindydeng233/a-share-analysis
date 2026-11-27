"""Independent, persisted lots for the opportunity strategy. No order execution."""
from __future__ import annotations
import copy
import json
import math
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from strategy_engine import expected_bar_date, is_trading_day, quote_fresh

FILE = Path(__file__).resolve().parent / 'data' / 'opportunity_holdings.json'
_lock = threading.RLock()
_wake = threading.Event()
_started = False


def now_local():
    return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)


def _read():
    if not FILE.exists():
        return {'lots': [], 'requests': []}
    try:
        data = json.loads(FILE.read_text(encoding='utf-8'))
        if not isinstance(data.get('lots'), list) or not isinstance(data.get('requests'), list):
            raise ValueError('invalid ledger')
        return data
    except (ValueError, OSError, AttributeError) as exc:
        raise ValueError('策略持仓文件无法读取，请先检查文件，系统不会覆盖原记录') from exc


def _save(data):
    FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = FILE.with_suffix('.tmp')
    with temp.open('w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, FILE)


def positive(value):
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ValueError('价格和数量必须为正数')
    if not math.isfinite(n) or n <= 0:
        raise ValueError('价格和数量必须为有限正数')
    return n


def trade_date(value, now=None):
    try:
        day = datetime.strptime(str(value), '%Y-%m-%d')
    except ValueError:
        raise ValueError('交易日期格式应为 YYYY-MM-DD')
    if day.date() > (now or now_local()).date() or not is_trading_day(day):
        raise ValueError('请填写已发生的交易日期，不能为未来、周末或已知休市日')
    return day.strftime('%Y%m%d')


STRATEGIES = {'setup': '蓄势突破', 'reversal': '低位反转'}


def candidate(code, signal_date, strategy):
    from opportunity_service import snapshot
    candidates = snapshot().get('picks', [])
    found = next((p for p in candidates if p.get('code') == code
                  and p.get('bar_date') == signal_date and p.get('strategy') == strategy), None)
    if not found:
        raise ValueError('推荐已变化，请刷新页面后重新选择；已保存的持仓不受影响')
    return dict(found, signal_date=found['bar_date'])


def transact(action, values, pick=None, now=None):
    now = now or now_local()
    try:
        token = str(uuid.UUID(values.get('token', '')))
    except (ValueError, AttributeError):
        raise ValueError('表单已失效，请刷新页面后重试')
    with _lock:
        data = _read()
        if token in data['requests']:
            return
        day = trade_date(values.get('date', ''), now)
        qty = positive(values.get('qty'))
        if qty != int(qty) or qty > 100_000_000:
            raise ValueError('股数必须为合理的正整数')
        price = positive(values.get('price'))
        if action == 'add':
            code = values.get('code', '')
            if len(code) != 6 or not code.isdigit() or not code.startswith(('600','601','603','605','000','001','002','003')):
                raise ValueError('此策略仅支持沪深主板股票')
            p = pick if pick is not None else candidate(code, values.get('signal_date'), values.get('strategy'))
            strategy = values.get('strategy')
            if strategy not in STRATEGIES or p.get('strategy') != strategy:
                raise ValueError('策略来源不匹配')
            if p.get('code') != code or p.get('signal_date') != values.get('signal_date'):
                raise ValueError('信号不匹配，请刷新后重试')
            timing = ('已有持仓补录，参考信号晚于买入' if day < p['signal_date'] else
                      '信号同日买入，不视为收盘确认后入场' if day == p['signal_date'] else
                      '信号日后买入')
            stop = positive(p.get('stop'))
            signal_close = positive(p.get('close'))
            lot = {'id': str(uuid.uuid4()), 'code': code, 'name': p.get('name', code),
                   'sector': '、'.join(p.get('sector_tags') or []) or '待同步',
                   'date': day, 'cost': price, 'initial_qty': int(qty), 'qty': int(qty),
                   'signal_date': p['signal_date'], 'signal_close': signal_close,
                   'entry_timing': timing, 'tracking_start': max(day, p['signal_date']),
                   'strategy': strategy, 'strategy_name': STRATEGIES[strategy],
                   'entry_support': p.get('support'), 'entry_trigger': p.get('trigger'),
                   'entry_pressure': p.get('pressure'), 'entry_reason': p.get('reason',''),
                   'initial_stop': stop, 'stop': stop, 'stop_basis': '录入时策略失效价（固定参考）',
                   'entry': values.get('entry', '按策略买入')[:30],
                   'created_at': now.isoformat(timespec='seconds'), 'sales': [],
                   'analysis': {}, 'closed': False, 'version': 1}
            data['lots'].append(lot)
        elif action == 'sell':
            lot = next((x for x in data['lots'] if x['id'] == values.get('id')), None)
            if not lot or lot['closed']:
                raise ValueError('该笔持仓不存在或已清仓')
            if qty > lot['qty']:
                raise ValueError('卖出股数不能超过该笔剩余持仓')
            if day <= lot['date'] or (lot['sales'] and day < lot['sales'][-1]['date']):
                raise ValueError('卖出日期必须晚于买入日，且不早于上一笔卖出记录（T+1）')
            lot['sales'].append({'date': day, 'qty': int(qty), 'price': price,
                                 'pnl': round((price-lot['cost'])*qty, 2)})
            lot['qty'] -= int(qty)
            lot['closed'] = lot['qty'] == 0
            lot['version'] += 1
        else:
            raise ValueError('未知持仓操作')
        data['requests'].append(token)
        _save(data)
    _wake.set()


from holdings_intraday_exit import attach as attach_intraday_exit

@attach_intraday_exit
def analyze_lot(lot, bars, quote=None, now=None, minute_rows=None):
    """Track the frozen entry plan, independent of today's recommendation ranking."""
    now = now or now_local()
    target = expected_bar_date(now)
    bars = sorted({b[0]: b for b in bars if len(b) >= 6 and b[0] <= target
                   and all(math.isfinite(v) for v in b[1:6]) and min(b[1:5]) > 0
                   and b[2] >= max(b[1], b[3], b[4]) and b[3] <= min(b[1], b[4])}.values())
    result = dict(status='数据待确认', tone='neutral', reason='等待完整日线', stop=lot['stop'],
                  stop_basis=lot['stop_basis'], price=None, price_time='', exit_date='',
                  checked_at=now.isoformat(timespec='seconds'))
    if bars:
        result.update(price=bars[-1][4], price_time=bars[-1][0]+' 收盘', bar_date=bars[-1][0])
    try:
        live = quote and quote_fresh(quote.get('updated_at'), now) and positive(quote.get('price'))
    except ValueError:
        live = False
    if live:
        result.update(price=float(quote['price']), price_time=quote['updated_at'])
    anchor = next((b for b in bars if b[0] == lot['signal_date']), None)
    if not anchor or not math.isclose(anchor[4],lot['signal_close'],abs_tol=.011,rel_tol=.001):
        result['reason'] = '信号日数据缺失或复权基准变化，暂停新判断并保留原失效价'
        return result
    dates = {b[0] for b in bars}
    cursor = datetime.strptime(lot['signal_date'],'%Y%m%d')
    while cursor.strftime('%Y%m%d') <= target:
        if is_trading_day(cursor) and cursor.strftime('%Y%m%d') not in dates:
            result['reason'] = '日线缺口 '+cursor.strftime('%Y%m%d')+'，暂停新判断'
            return result
        cursor += timedelta(days=1)
    stop = lot['stop']
    exit_day = lot.get('analysis',{}).get('exit_date') or next(
        (b[0] for b in bars if b[0] >= lot.get('tracking_start',lot['date']) and b[4] < stop),'')
    from triple_stop_confirmation import confirm
    evidence=confirm(minute_rows,stop,now,lot.get('created_at',''),lot['date'])
    if exit_day:
        result.update(status='退出条件触发',tone='down',exit_date=exit_day,exit_kind='收盘确认破位',reason=exit_day+' 收盘跌破保护位；反弹不撤销')
        prior=lot.get('analysis',{})
        if prior.get('exit_date'):
            for key in ('exit_time','exit_price','exit_stop','exit_kind','reason'):
                if key in prior:result[key]=prior[key]
    elif evidence.get('confirmed'):
        result.update({k:v for k,v in evidence.items() if k not in ('available','confirmed')})
        result.update(status='退出条件触发',tone='down',reason=evidence['reason']+'；'+evidence['exit_time']+'；确认价 '+str(evidence['exit_price'])+'；保护位 '+str(stop)+'；反弹不撤销')
    elif live and result['price'] < stop:
        result.update(status='跌破待确认',tone='neutral',reason='盘中跌破保护位；'+('等待5分钟确认' if evidence.get('available') else '分钟确认数据待更新'))
    elif len(bars)>=6 and all(bars[i][0]>=lot.get('tracking_start',lot['date']) and bars[i][4]<sum(b[4] for b in bars[i-4:i+1])/5
                              for i in (len(bars)-2,len(bars)-1)):
        result.update(status='减仓观察',tone='neutral',reason='买入后连续两根日线低于各自5日均线，短线动能转弱')
    else:
        result.update(status='持有跟踪',tone='up',reason='未触发本持仓退出条件；离开推荐榜不作为卖出依据')
    if not exit_day and not evidence.get('confirmed') and result['status']=='持有跟踪' and is_trading_day(now) and '09:30'<=now.strftime('%H:%M')<='15:05' and not evidence.get('available'):
        result.update(status='分钟确认待更新',tone='neutral',reason='缺少新鲜已完成5分钟K线，暂不能确认盘中止损')
    if is_trading_day(now) and '09:30' <= now.strftime('%H:%M') <= '15:05' and not live:
        result['reason'] += '；盘中报价待更新，判断依据为日线收盘'
    from holdings_exit_policy import apply
    result=apply(lot,bars,result)
    return result


def merge_analysis(lot_id, version, result):
    with _lock:
        data = _read()
        lot = next((x for x in data['lots'] if x['id'] == lot_id), None)
        if not lot or lot['closed'] or lot['version'] != version:
            return False
        # Missing data must not erase a previously confirmed exit.
        prior_exit = lot['analysis'].get('exit_date')
        if prior_exit and not result.get('exit_date'):
            result = dict(result, exit_date=prior_exit, status='退出条件触发', tone='down',
                          reason=prior_exit+' 已确认退出；'+result['reason'])
        for key in ('exit_time','exit_price','exit_stop','exit_kind'):
            if prior_exit and key in lot['analysis']:result[key]=lot['analysis'][key]
        import display_last_good
        if not display_last_good.missing(lot.get('analysis',{})):
            display_last_good.preserve('opportunity_holdings.py:'+str(lot_id)+':'+str(version), lot.get('analysis',{}))
        display_last_good.preserve('opportunity_holdings.py:'+str(lot_id)+':'+str(version), result)
        lot['analysis'] = result
        lot['stop'] = max(lot['stop'], result['stop'])
        lot['stop_basis'] = result['stop_basis']
        _save(data)
        return True


def snapshot():
    with _lock:
        data = copy.deepcopy(_read())
    data.pop('requests', None)
    now = now_local()
    for lot in data['lots']:
        a = lot['analysis']
        try:
            stale = (now-datetime.fromisoformat(a['checked_at'])).total_seconds() > 600
        except (KeyError, ValueError):
            stale = True
        import display_last_good
        restored=display_last_good.preserve('opportunity_holdings.py:'+str(lot['id'])+':'+str(lot['version']),a)
        a.update(restored)
        a['stale'] = False if a.get('display_cached') and display_last_good.closed(now) else stale
    return data


def refresh_once():
    from bottom_volume import _closed_bars
    from live_quotes import fetch_realtime_quotes
    from concept_tags import fetch_concept_tags
    lots = [x for x in snapshot()['lots'] if not x['closed']]
    if not lots:
        return
    quotes = fetch_realtime_quotes(sorted({x['code'] for x in lots}))
    bars_by_code = {}
    minute_by_code = {}
    for lot in lots:
        try:
            if lot['code'] not in bars_by_code:
                bars_by_code[lot['code']] = _closed_bars(lot['code'])
            if lot['code'] not in minute_by_code:
                from intraday_points import _fetch_bars
                try:minute_by_code[lot['code']]=_fetch_bars(lot['code'],'m5')
                except Exception:minute_by_code[lot['code']]=[]
            result = analyze_lot(lot, bars_by_code[lot['code']], quotes.get(lot['code']), minute_rows=minute_by_code[lot['code']])
            tags = fetch_concept_tags([lot['code']], active=False).get(lot['code'], {}).get('tags', [])
            result['sector'] = '、'.join(tags)
            merge_analysis(lot['id'], lot['version'], result)
        except Exception as exc:
            print('opportunity holding refresh:', lot['code'], type(exc).__name__, str(exc))


def start_background():
    global _started
    with _lock:
        if _started:
            return
        _started = True
    def run():
        while True:
            _wake.clear()
            try:
                refresh_once()
            except Exception as exc:
                print('opportunity holdings:', str(exc))
            _wake.wait(60)
    threading.Thread(target=run, daemon=True, name='opportunity-holdings').start()
