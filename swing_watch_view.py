"""Separate swing decisions from intraday execution in watch/holding rows."""
import copy
import html
from datetime import datetime, timedelta


def daily_basis_note(asof, now=None):
    from strategy_engine import is_trading_day
    now = now or datetime.now()
    expected = now.date()
    if now.hour < 15:
        expected -= timedelta(days=1)
    while not is_trading_day(expected):
        expected -= timedelta(days=1)
    digits = str(asof or '').replace('-', '')
    try:
        day = datetime.strptime(digits, '%Y%m%d').date()
    except ValueError:
        return '日线依据日期缺失，无法确认是否已更新至最近收盘。'
    text = f'依据{day.month}月{day.day}日收盘数据（{day.year}年）'
    if day < expected:
        text += f'；{expected.month}月{expected.day}日收盘数据待补齐'
    elif day > expected:
        text = f'日线标注日期{day.isoformat()}尚非已完成交易日，收盘数据待核验'
    return text


def esc(value):
    return html.escape(str(value), quote=True)


def reconcile(action, price, fresh=True):
    """A retained trigger is history, never an executable out-of-range quote."""
    action = copy.deepcopy(action)
    action['reference_current_price'] = price
    action['display_quote_fresh'] = fresh
    for key in ('intraday', 'intraday_observation', 'early_warning'):
        t = action.get(key) or {}
        if t.get('side') not in ('buy', 'sell'):
            continue
        lower, upper = t.get('lower', 0), t.get('upper', 0)
        departed = lower and upper and price > 0 and not lower <= price <= upper
        if departed or not fresh or t.get('display_cached'):
            t['previous_range'] = dict(lower=lower, upper=upper, stamp=t.get('stamp', ''), side=t['side'])
            t.update(triggered=False, active=False, lower=0, upper=0,
                     status='此前卖点已离开' if departed and t['side']=='sell' else '此前买点已离开' if departed else '历史信号待确认')
            t['note'] = t.get('note', '') + '；' + t['status']
    return action


def ma5_line(action):
    t = action.get('short_trend') or {}
    ma = t.get('ma5') or 0
    if not t.get('available') or ma <= 0:
        return "<span class='status-neutral'>5日线：数据待确认</span>"
    live = t.get('live_ma5') or 0
    price = action.get('reference_current_price') or 0
    if live > 0 and price > 0 and action.get('display_quote_fresh') and not action.get('display_cached'):
        delta = price-live
        state = '盘中在线上' if delta > 1e-9 else '盘中在线下' if delta < -1e-9 else '盘中贴线'
        tone = 'up' if delta > 1e-9 else 'down' if delta < -1e-9 else 'neutral'
        text = f'5日线 {live:.2f}｜{state}（待收盘）'
        detail = f"盘中动态5日均价；{t.get('detail','')}，截至 {t.get('asof','')}；盘中不计入连续收盘天数。"
    else:
        side = t.get('side', 0)
        state = '收盘在线上' if side > 0 else '收盘在线下' if side < 0 else '收盘贴线'
        tone = 'up' if side > 0 else 'down' if side < 0 else 'neutral'
        count = t.get('count', 0)
        text = f'5日线 {ma:.2f}｜{state}' + (f' {count}天' if count else '')
        detail = f"截至 {t.get('asof','待更新')} 的已完成日线；{t.get('detail','')}；不代表当前盘中位置。"
    return f"<span class='status-{tone}' title='{esc(detail)}'>{esc(text)}</span>"


def buy_watch_reference(action):
    """A daily setup supplies a watch level; only fresh absorption supplies a range."""
    alert = action.get('divergence_alert') or {}
    if alert.get('side') != 'buy' or not alert.get('strengthened'):
        return None
    levels = action.get('levels') or {}
    states = action.get('price_states') or {}
    price = action.get('reference_current_price') or action.get('price') or 0
    stop = levels.get('stop') or 0
    if action.get('label') in ('退出风险', '止损', '回避') or (stop > 0 and price > 0 and price <= stop):
        return ('暂停入场｜失效风险', 'down', '失效风险优先于历史底背离与金叉。')
    if any('有效跌破' in str((states.get(k) or {}).get('status', '')) for k in ('add', 'structural', 'stop')):
        return ('暂停入场｜支撑失守', 'down', '有效跌破后等待重新建立入场计划。')
    basis = (action.get('position_trend') or {}).get('asof')
    date_note = daily_basis_note(basis)
    if '待补齐' in date_note or '待核验' in date_note or '缺失' in date_note:
        return ('入场位置待更新', 'neutral', date_note)
    v = action.get('volume_action') or {}
    lo, hi = v.get('lower', 0), v.get('upper', 0)
    absorption = any(word in v.get('label', '') for word in ('承接改善', '回踩转强', '回踩守住'))
    pressure = (states.get('reduce') or {}).get('price') or levels.get('reduce') or 0
    current = action.get('display_quote_fresh') and not action.get('display_cached')
    if current and absorption and v.get('side') == 'buy' and 0 < lo <= price <= hi and (not pressure or hi < pressure):
        return (f'买入观察｜买入参考：{lo:.2f}～{hi:.2f}', 'up',
                '日线底背离＋金叉加强；日内已出现承接。'+v.get('note', '')+'；参考区间来自已完成分钟线，现价离开后不沿用。')
    if v.get('tone') == 'down' and current:
        return ('等待止跌｜日内偏弱', 'down', '日线积极信号仍需结合当前卖压；'+v.get('label', ''))
    candidates = []
    for key, name in (('structural', '结构支撑'), ('add', '近端支撑')):
        item = states.get(key) or {}
        level = item.get('price') or 0
        # Do not silently revive a broken level or invent support from the spot price.
        if 0 < level <= price and level > stop and '跌破' not in str(item.get('status', '')) and (not pressure or level < pressure):
            candidates.append((level, name))
    if not candidates:
        return ('买入观察｜回踩位置待形成', 'neutral', '底背离＋金叉已确认，但没有现价下方仍有效的支撑位置；不生成买入价。')
    level, name = max(candidates)
    note = f'日线底背离＋金叉已确认；{name} {level:.2f}；{date_note}。这是回踩关注位置，尚不代表止跌承接已确认。'
    if pressure:
        note += f' 上方压力 {pressure:.2f}，距关注价约{(pressure / level - 1) * 100:.1f}%；不是预期收益保证。'
    if not current:
        note += ' 当前为收盘或延迟参考，下一交易时段需用新报价和分钟线重新核验。'
    return (f'买入观察｜回踩关注：{level:.2f}附近', 'up', note)


def trend_cell(action, holding=False, cost=0):
    p = action.get('position_trend') or {}
    t = action.get('short_trend') or {}
    c = action.get('operation_context') or {}
    alert = action.get('divergence_alert') or {}
    price = action.get('reference_current_price', 0)
    label, tone = p.get('label', '数据待确认'), p.get('tone', 'neutral')
    operation, op_tone = '等待确认', 'neutral'
    risk = action.get('label') in ('退出风险', '止损', '回避')
    if risk:
        label, tone, operation, op_tone = '波段风险', 'down', ('退出风险提醒' if holding else '暂停入场'), 'down'
    elif c.get('swing'):
        label = '波段转强' if c.get('swing_stage')=='trial' else '波段修复观察'
        tone = 'up' if c.get('swing_stage')=='trial' else 'neutral'
        operation, op_tone = c.get('label', '等待确认'), tone
    elif p.get('state')=='weak':
        label, tone = '波段转弱', 'down'
        operation = '减仓观察'
        op_tone = 'neutral'
    elif p.get('state')=='holding':
        label, tone = '波段趋势仍在', 'up'
        operation = '持有观察' if holding else '等待入场确认'
    elif p.get('state')=='pullback':
        label = '波段回踩观察'
        operation = '关注回踩承接'
    if not risk and p.get('state')!='unavailable' and t.get('display_label')=='盘中修复，待收盘':
        label, tone = '波段修复观察', 'neutral'
    primary = (action.get('entry') or {}).get('primary') or {}
    if not risk and primary.get('actionable'):
        operation, op_tone = ('加仓条件满足' if holding else '入场条件满足'), 'up'
    reference = buy_watch_reference(action)
    if reference and not risk and (reference[1] == 'down' or (not primary.get('actionable') and not c.get('swing'))):
        operation, op_tone = reference[:2]
    signal = alert.get('kind', '')
    if signal and not alert.get('strengthened'):
        signal += ' · 待金叉' if alert.get('side')=='buy' else ' · 待死叉'
    if not signal:
        signal = t.get('display_label', t.get('label', '形态待确认')).replace('短线', '日线')
    notes = [daily_basis_note(p.get('asof')), action.get('note',''), c.get('note',''), alert.get('note',''),
             f"20日线 {p.get('ma20',0):.2f}；连续线下{p.get('below_days',0)}天；日线日期 {p.get('asof','待更新')}",
             f"5日线 {t.get('ma5',0):.2f}；{t.get('detail','')}；盘中变化不计入收盘确认"]
    if reference:
        notes.append(reference[2])
    from rebound_state import evaluate as rebound_status
    stages = rebound_status(action)
    stage_lines = ''
    if stages.get('available'):
        notes.append(stages.get('note',''))
        notes.append('阶段日线依据：'+stages.get('asof',''))
        if stages.get('uptrend'):
            u=stages['uptrend']
            notes.append(f"上升趋势确认：{u['date']}；更高回踩低点 {u['low']:.2f}（{u['low_date']}）；放量突破对应前高 {u['high']:.2f}并含0.2ATR缓冲；收盘站在向上20日线上。跌破该低点或失守20日线/均线不再向上时撤销此等级，不等于保证后续上涨。")
        anchor = stages.get('anchor') or {}
        if anchor:
            notes.append(f"固定止跌低点 {anchor['low']:.2f}，候选日 {anchor['date']}；跌破后重新寻找结构，不下移旧保护位。")
        fresh_daily = not any(x in daily_basis_note(stages.get('asof')) for x in ('待补齐','待核验','缺失'))
        broken = any('有效跌破' in str((action.get('price_states',{}).get(k) or {}).get('status','')) for k in ('add','structural','stop'))
        if not risk and not broken and fresh_daily:
            label, tone = stages['stage'], stages['tone']
        elif broken:
            label, tone, operation, op_tone = '企稳失效｜破位风险', 'down', '暂停入场', 'down'
        pending = '' if fresh_daily else '（日线待更新）'
        stage_lines = (f"<span class='status-neutral'>企稳条件：站上5日线 {stages['ma5']:.2f}｜{stages['count']}/2天{pending}</span>"
                       f"<span class='status-neutral'>启动关注：{stages['trigger_confirm']:.2f}｜等待收盘量价确认</span>")
        previous_exit = stages.get('last_exit')
        if previous_exit:
            notes.append(f"历史退出记录：启动 {previous_exit.get('date','')}；结束 {previous_exit.get('exit_date','')}；{previous_exit.get('reason','')}。历史提醒保留，不代表今天再次触发清仓。")
        launch = stages.get('launch') or (previous_exit if stages.get('exit_level')==3 else None)
        if stages.get('lifecycle_revision',0)>=3 and not launch and fresh_daily and not risk and not broken:
            operation, op_tone = stages.get('operation','等待企稳'), stages['tone']
            if stages.get('reason'):operation += '｜'+stages['reason']
        if stages.get('version') == 2 and launch:
            label, tone = stages['stage'], stages['tone']
            operation, op_tone = stages['operation'], stages['tone']
            if risk and stages.get('exit_level',0)<2:
                label, tone, operation, op_tone = '波段风险', 'down', '减仓观察', 'down'
            stage_lines = (f"<span class='status-neutral'>原突破位：{launch['price']:.2f}｜{esc(launch['date'])}</span>"
                           f"<span class='status-neutral'>再次启动关注：{stages['trigger_confirm']:.2f}｜未确认</span>"
                           f"<span class='status-{op_tone}'>退出保护：{launch['protect']:.2f}</span>")
            if stages.get('reason'):
                operation += '｜'+stages['reason']
            notes.append('退出保护只上移，不下调；新低点须左右各两根日线确认。日线收盘跌破保护位，或连续两根完整5分钟收盘跌破且第二根低至少0.3%，或单根低至少1.5%，发出清仓提醒。本轮确认清仓后反弹不撤销。与持仓成本无关。')
        notes.append(f"下一交易日站上5日线的收盘门槛约 {stages['ma5_next']:.2f}；上方显示的5日线为最近已收盘值。启动关注价含0.2ATR缓冲；盘中量不与全天均量直接比较。")
    if c.get('swing') and c.get('lower') and c.get('upper'):
        notes.append(f"波段参考 {c['lower']:.2f}～{c['upper']:.2f}；目标 {c.get('target',0):.2f}；失效 {c.get('stop',0):.2f}")
    tip = esc('\n'.join(str(x) for x in notes if x))
    return (f"<div class='stage-summary' tabindex='0' title='{tip}'>"
            f"<b class='status-{tone}'>{esc(label)}</b>"
            f"<span class='status-{esc(alert.get('tone', 'neutral'))}'>{esc(signal)}</span>"
            + (stage_lines or ma5_line(action)) +
            f"<span class='status-{op_tone}'>波段操作：{esc(operation)}</span></div>")


def intraday_cell(action):
    if action.get('volume_action'):
        from intraday_volume_action import render
        return render(action['volume_action'])
    t = action.get('intraday') or {}
    w = action.get('early_warning') or {}
    c = action.get('operation_context') or {}
    price = action.get('reference_current_price', 0)
    fresh = action.get('display_quote_fresh', True)
    label, tone, detail = '方向待确认', 'neutral', '尚无明确日内买卖条件'
    lower = upper = 0

    def usable(item):
        lo, hi = item.get('lower', 0), item.get('upper', 0)
        return (fresh and not item.get('display_cached') and not item.get('previous_range')
                and lo > 0 and hi >= lo and price > 0 and lo <= price <= hi)

    def reason(text):
        replacements = [
            ('5分钟止跌证据不足', '5分钟未止跌'),
            ('15分钟动能仍下降', '15分钟动能仍下降'),
            ('同时间量能不足或待更新', '量能不足或待更新'),
            ('有效入场区间未形成或现价已离开', '入场区间未形成或已离开'),
            ('上方目标待评估', '上方目标未明确'),
            ('遇阻证据不足', '5分钟遇阻未确认'),
            ('等待两根新5分钟线确认', '方向切换，等待两根5分钟线'),
        ]
        for source, short in replacements:
            if source in text:
                return short
        return text or '尚无明确日内买卖条件'

    context_label = c.get('label', '')
    context_note = c.get('summary') or c.get('note', '')
    gate = context_label in ('等待止跌', '买点待确认', '压力附近观察', '方向待确认', '等待确认')
    if action.get('label') in ('退出风险', '止损', '回避'):
        label, tone, detail = '风险退出优先', 'down', '暂停日内买入提示'
    elif not fresh or t.get('status') in ('数据待更新', '非交易时段'):
        label = '数据待确认' if not fresh or t.get('status')=='数据待更新' else '休市参考'
        detail = '行情或分钟数据待更新' if label=='数据待确认' else '非交易时段，等待开市重新确认'
    elif t.get('triggered') and t.get('side') in ('buy', 'sell') and usable(t):
        label = '买入' if t['side']=='buy' else '卖出'
        tone = 'up' if t['side']=='buy' else 'down'
        lower, upper = t['lower'], t['upper']
    elif c and not c.get('swing') and usable(c):
        label, tone = context_label, c.get('tone', 'neutral')
        lower, upper = c['lower'], c['upper']
    elif gate:
        # A failed observation gate must not be bypassed by its underlying preview.
        label = ('买入待确认' if context_label in ('等待止跌', '买点待确认') else
                 '卖出待确认' if context_label=='压力附近观察' else context_label)
        detail = reason(context_note)
    elif w.get('active') and usable(w):
        label = w.get('label', '买入预警' if w.get('side')=='buy' else '卖出预警')
        lower, upper = w['lower'], w['upper']
    elif t.get('side') in ('buy', 'sell') and usable(t):
        if t['side']=='buy':
            # Proximity alone is not evidence of stabilization.
            label, detail = '止跌未确认', '接近参考位置，等待止跌证据'
        else:
            label = '卖出观察'
            lower, upper = t['lower'], t['upper']
    elif c and not c.get('swing'):
        label, tone = context_label or label, c.get('tone','neutral')
        detail = reason(context_note)
        if c.get('lower') and c.get('upper'):
            label = '卖出待确认' if '卖' in context_label or '减仓' in context_label else '买入待确认'
            detail = '现价已离开参考区间'
    elif t.get('side') in ('buy','sell'):
        label = '买入待确认' if t['side']=='buy' else '卖出待确认'
        detail = '现价已离开参考区间' if t.get('previous_range') else reason(t.get('note',''))
    else:
        # Use the concrete current diagnostic, not a fabricated direction or missing condition.
        note = w.get('reason','') or t.get('note','')
        if note and note not in ('风险优先，沿用原风险提示', '已有确认信号，优先显示确认结果'):
            detail = reason(note).replace('底仓', '波段')
            if '买入' in note or '5分钟尚未初步走强' in note:
                label = '买入待确认'
            elif '数据' in note or '待更新' in note:
                label = '数据待确认'
        if t.get('side')=='risk':
            label, detail = '买入暂缓', reason(t.get('note','风险条件尚未解除')).replace('底仓','波段')

    if not (lower and upper) and label in ('买入待确认','买入暂缓','等待止跌','买点待确认'):
        if any(word in detail for word in ('数据','待更新')):
            label, tone = '数据待确认', 'neutral'
        elif any(word in detail for word in ('动能仍下降','动能下降','日线减仓风险','趋势转弱')):
            label, tone = '日内偏弱', 'down'
            if '日线减仓风险' in detail:
                label = '风险观察'
        elif any(word in detail for word in ('区间','已离开','目标','空间','压力待确认')):
            label, tone = '暂无合适买点', 'neutral'
        elif any(word in detail for word in ('止跌','尚未初步走强','等待两根')):
            label, tone = '止跌未确认', 'neutral'
        elif '量能不足' in detail:
            label, tone = '量能待确认', 'neutral'
        elif any(word in detail for word in ('风险','失效','未转强')):
            label, tone = '风险观察', 'neutral'
        else:
            label, tone = '条件未满足', 'neutral'

    if lower and upper:
        detail = f"{'卖出' if '卖' in label or '减仓' in label else '买入'}参考：{lower:.2f}～{upper:.2f}"
    notes = [t.get('note',''), w.get('reason',''), c.get('note','') if not c.get('swing') else '']
    for source in (t, w, action.get('intraday_observation') or {}):
        old = source.get('previous_range')
        if old:
            notes.append(f"历史{'卖' if old.get('side')=='sell' else '买'}点：{old.get('lower',0):.2f}～{old.get('upper',0):.2f}；{source.get('status','已撤销')}；{old.get('stamp','')}；非当前操作依据")
    bias = action.get('early_t') or {}
    if bias: notes.append(bias.get('label','')+'；'+bias.get('note',''))
    price_tone = ('down' if '卖' in label or '减仓' in label else 'up') if lower and upper else 'neutral'
    return (f"<div class='operation-compact' tabindex='0' title='{esc(chr(10).join(notes))}'>"
            f"<p class='explanation-head status-{tone}'>{esc(label)}</p>"
            f"<p class='explanation-head operation-price status-{price_tone}'>{esc(detail)}</p></div>")
