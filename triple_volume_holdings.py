"""Independent, persisted lots for the triple-volume strategy. No order execution."""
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

FILE = Path(__file__).resolve().parent / 'data' / 'triple_volume_holdings.json'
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


def candidate(code, signal_date):
    from opportunity_service import snapshot
    from bottom_volume import RESULT_FILE
    import bottom_volume_schedule
    candidates = bottom_volume_schedule.display(None)
    try:
        candidates += json.loads(RESULT_FILE.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        pass
    found = next((p for p in candidates if p.get('code') == code and p.get('signal_date') == signal_date), None)
    if not found:
        raise ValueError('此信号已不在缓存中，请刷新推荐榜后再录入')
    return found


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
            p = pick if pick is not None else candidate(code, values.get('signal_date'))
            if p.get('code') != code or p.get('signal_date') != values.get('signal_date'):
                raise ValueError('信号不匹配，请刷新后重试')
            if day < p['signal_date'] or (day == p['signal_date'] and p.get('round_phase') != 'noon'):
                raise ValueError('三倍量信号收盘后才确认，买入日期应晚于信号日')
            stop = positive(p.get('signal_low'))
            lot = {'id': str(uuid.uuid4()), 'code': code, 'name': p.get('name', code),
                   'sector': '、'.join(p.get('sector_tags') or []) or '待同步',
                   'date': day, 'cost': price, 'initial_qty': int(qty), 'qty': int(qty),
                   'signal_date': p['signal_date'], 'signal_low': stop, 'round_phase': p.get('round_phase','close'),
                   'initial_stop': stop, 'stop': max(stop, positive(p.get('stop', stop))), 'stop_basis': p.get('stop_basis') or '三倍量信号日最低价', 'entry_stop': max(stop, positive(p.get('stop',stop))),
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
    """Bars: date, open, high, low, close, volume; closed daily bars only.

    A higher-volume bullish daily low may ratchet protection UP after its close.
    Exit checks use the protection known before that bar, never a future level.
    """
    now = now or now_local()
    target = expected_bar_date(now)
    bars = sorted({b[0]: b for b in bars if len(b) >= 6 and b[0] <= target
                   and all(math.isfinite(v) for v in b[1:6]) and min(b[1:5]) > 0
                   and b[5] >= 0 and b[2] >= max(b[1], b[3], b[4])
                   and b[3] <= min(b[1], b[4])}.values(), key=lambda b: b[0])
    result = {'status': '数据待确认', 'tone': 'neutral', 'reason': '等待完整日线与报价',
              'stop': lot['stop'], 'stop_basis': lot['stop_basis'], 'price': None,
              'price_time': '', 'checked_at': now.isoformat(timespec='seconds'), 'exit_date': ''}
    if not bars:
        return result
    last = bars[-1]
    result.update(price=last[4], price_time=last[0]+' 收盘', bar_date=last[0])
    signal = next((b for b in bars if b[0] == lot['signal_date']), None)
    if not signal or (lot.get('round_phase') != 'noon' and not math.isclose(signal[3], lot['signal_low'], abs_tol=.011, rel_tol=.001)):
        result['reason'] = '信号日数据缺失或复权基准变化，保护位需核对；暂停自动判断'
        return result
    available_days = {b[0] for b in bars}
    cursor = datetime.strptime(lot['signal_date'], '%Y%m%d')
    missing_day = ''
    while cursor.strftime('%Y%m%d') <= target:
        if is_trading_day(cursor) and cursor.strftime('%Y%m%d') not in available_days:
            missing_day = cursor.strftime('%Y%m%d')
            break
        cursor += timedelta(days=1)
    if missing_day:
        result['reason'] = '日线缺口：'+missing_day+' 未取得（含停牌可能），暂停新判断并保留保护位'
        return result
    if last[0] != target:
        result['reason'] = '日线缺口：最新 '+last[0]+'，应为 '+target+'；保留原保护位'
        return result
    stop, peak_volume, basis = lot['initial_stop'], signal[5], '三倍量信号日最低价'
    right_seen = False
    exit_day = ''
    for b in bars:
        if b[0] <= lot['signal_date']:
            continue
        if b[0] >= lot['date'] and b[4] < max(stop, lot.get('entry_stop',lot['initial_stop'])):
            exit_day = b[0]
            break
        if not right_seen and b[2] > signal[2]:
            right_seen = True
            if b[3] > stop:
                stop, basis = b[3], b[0]+' 右侧突破日最低价'
        if b[4] > b[1] and b[5] > peak_volume:
            peak_volume = b[5]
            if b[3] > stop:
                stop, basis = b[3], b[0]+' 更大量阳线低点'
    # Never move the protection backwards during the same recorded trade.
    stop = max(lot['stop'], stop)
    result.update(stop=stop, stop_basis=basis if stop > lot['stop'] else lot['stop_basis'])
    previous_exit = lot.get('analysis', {}).get('exit_date', '')
    exit_day = previous_exit or exit_day
    try:
        live = quote and quote_fresh(quote.get('updated_at'), now) and positive(quote.get('price'))
    except ValueError:
        live = False
    if live:
        result.update(price=float(quote['price']), price_time=quote['updated_at'])
    active = is_trading_day(now) and '09:30' <= now.strftime('%H:%M') <= '15:05'
    from triple_stop_confirmation import confirm
    # Today's newly raised daily protection cannot be applied to earlier minute bars.
    basis_day = ''.join(c for c in str(lot['stop_basis'])[:8] if c.isdigit())
    evidence = confirm(minute_rows, lot['stop'], now, lot.get('created_at',''), lot['date']) if basis_day != now.strftime('%Y%m%d') else {'available': False}
    if exit_day:
        result.update(status='退出条件触发', tone='down', exit_date=exit_day,
                      reason=exit_day+' 日线收盘跌破当时保护位；提醒保留至清仓，反弹不自动撤销')
        prior = lot.get('analysis', {})
        if previous_exit:
            for key in ('exit_time','exit_price','exit_stop','exit_kind'):
                if key in prior:result[key]=prior[key]
            result['reason']=prior.get('reason',result['reason'])
        else:
            result['exit_kind']='收盘确认破位'
    elif evidence.get('confirmed'):
        result.update({k:v for k,v in evidence.items() if k not in ('available','confirmed','closed_series')})
        result.update(status='退出条件触发',tone='down',reason=evidence['reason']+'；确认价 '+f"{evidence['exit_price']:.2f}"+'，止损价 '+f"{evidence['exit_stop']:.2f}"+'；'+evidence['exit_time']+' 确认，反弹不撤销')
    elif live and result['price'] < stop:
        result.update(status='跌破待确认', tone='neutral', reason='盘中跌破保护位；'+('等待5分钟有效跌破确认' if evidence.get('available') else '分钟确认数据待更新，不能视为已有效跌破'))
    elif evidence.get('recovered'):
        result.update(status='跌破后收回，继续观察',tone='neutral',reason='5分钟收盘已回到保护位之上，未触发清仓确认条件')
    elif active and not evidence.get('available'):
        result.update(status='分钟确认待更新',tone='neutral',reason='未取得新鲜已完成5分钟K线，暂不能确认盘中是否触发止损')
    elif len(bars) >= 6 and all(bars[i][0] >= lot['date'] and bars[i][4] < sum(b[4] for b in bars[i-4:i+1])/5 for i in (len(bars)-2,len(bars)-1)):
        result.update(status='减仓观察', tone='neutral', reason='连续两根已完成日线收盘低于各自5日均线，短线动能减弱')
    else:
        result.update(status='持有跟踪', tone='up', reason='尚未触发本策略日线退出条件；不代表新增买入信号')
    if result.get('exit_date'):
        from triple_stop_confirmation import repair
        exit_time=result.get('exit_time') or result['exit_date'][:4]+'-'+result['exit_date'][4:6]+'-'+result['exit_date'][6:8]+' 15:00'
        series=evidence.get('closed_series',[])
        if len(series)>=3:
            target=datetime.fromisoformat(series[-3][0]).strftime('%Y%m%d%H%M')
            for bar in minute_rows or []:
                if ''.join(c for c in str(bar[0]) if c.isdigit())[:12]==target:
                    evidence['reclaim_high']=float(bar[3]);break
        current=repair(evidence,result.get('stop',stop),result.get('price',0),bool(live),exit_time)
        result['repair_status']=current
        result['exit_history']=f"历史止损：{exit_time}；确认价 {result.get('exit_price','—')}；保护位 {result.get('exit_stop',stop):.2f}"
        result['reason']=result['exit_history']+'。当前：'+current+'；止损事件保留，修复不自动提示加仓或买回。'
        if current.startswith(('保护位已收回','破位后修复确认')):
            result.update(status=current,tone='neutral')
    if active and not live:
        result['reason'] += '；盘中报价待更新，当前仅依据收盘数据'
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
                if key in lot['analysis']:result[key]=lot['analysis'][key]
        import display_last_good
        if not display_last_good.missing(lot.get('analysis',{})):
            display_last_good.preserve('triple_volume_holdings.py:'+str(lot_id)+':'+str(version), lot.get('analysis',{}))
        display_last_good.preserve('triple_volume_holdings.py:'+str(lot_id)+':'+str(version), result)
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
        restored=display_last_good.preserve('triple_volume_holdings.py:'+str(lot['id'])+':'+str(lot['version']),a)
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
                try:minute_by_code[lot['code']] = _fetch_bars(lot['code'], 'm5')
                except Exception:minute_by_code[lot['code']] = []
            result = analyze_lot(lot, bars_by_code[lot['code']], quotes.get(lot['code']), minute_rows=minute_by_code[lot['code']])
            tags = fetch_concept_tags([lot['code']], active=False).get(lot['code'], {}).get('tags', [])
            result['sector'] = '、'.join(tags)
            merge_analysis(lot['id'], lot['version'], result)
        except Exception as exc:
            print('triple-volume holding refresh:', lot['code'], type(exc).__name__, str(exc))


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
                print('triple-volume holdings:', str(exc))
            _wake.wait(60)
    threading.Thread(target=run, daemon=True, name='triple-volume-holdings').start()
