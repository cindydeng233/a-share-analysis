"""Plain-language views for opportunities, audit history and research results."""
import html
import opportunity_holdings_view
import triple_volume_holdings_view
import json
from pathlib import Path

from strategy_engine import STRATEGIES
from strategy_store import history
from trade_plans import portfolio_risk


def esc(value):
    return html.escape(str(value))


# Shared status palette: rising/buy red, falling/sell green, undecided yellow.
STATUS_COLORS = {'up': '#dc2626', 'down': '#15803d', 'neutral': '#ca8a04'}


def status_tone(label):
    text = str(label or '')
    if any(word in text for word in ('失败', '失效', '破位', '跌破', '止损', '退出风险', '风险优先')):
        return 'down'
    if any(word in text for word in ('观察', '待', '等待', '暂缓', '未确认', '未触发', '未共振', '不足', '非交易', '远离买区', '不追高')):
        return 'neutral'
    if any(word in text for word in ('下降', '下跌', '减弱', '转弱', '走弱', '偏弱', '极弱', '卖出', '卖点', '减仓', '回避', '死叉', '顶背离', '空头')):
        return 'down'
    if any(word in text for word in ('买入', '买点', '加仓', '上升', '上涨', '增强', '转强', '走强', '偏强', '火热', '金叉', '底背离', '多头', '突破确认', '已突破', '回升')):
        return 'up'
    return 'neutral'


def status_class(label):
    return 'status-' + status_tone(label)


def watch_priority(signal, action):
    """Attention order, not a new buy signal; risk/data gates take precedence."""
    from stabilization import passed
    label = action.get('label', '数据不足')
    if label in ('数据不足', '数据待更新'):
        return 6
    if label in ('回避', '暂缓', '不追高', '止损', '减仓'):
        return 5
    if label == '买入条件':
        return 0
    if action.get('tier') == '盘中条件触发':
        return 1
    if passed(signal.get('stabilize_score', 0), signal.get('stabilize_missing')):
        return 2
    return 3


def stock_explanation(holding, signal, action):
    """Show the two independent conclusions: trend holding and intraday T point."""
    label=action.get('label','数据不足')
    tone=status_class(label)
    body=f"<div class='stock-explanation'><p class='explanation-head {tone}'>趋势：{esc(label)}</p>"
    body += f"<p>{esc(action.get('note','') or ('暂未触发趋势退出条件' if label=='持有' else ''))}</p>"
    if action.get('entry'):
        from swing_watch_view import intraday_cell
        return "<div class='stock-explanation'>" + intraday_cell(action) + '</div>'
    t=action.get('intraday') or {}
    status=t.get('status','数据待更新')
    side=t.get('side','')
    ict=status_class(status)
    body += f"<p class='explanation-head {ict}'>日内买卖：{esc(status)}</p>"
    if t.get('lower') and t.get('upper') and side in ('buy','sell'):
        range_label='买入参考' if side=='buy' else '卖出参考'
        body += f"<p class='explanation-head intraday-reference {ict}'>{range_label}：{float(t['lower']):.2f}～{float(t['upper']):.2f}</p>"
    body += f"<p>{esc(t.get('note',''))}</p>"
    stab=t.get('stabilization')
    if stab:
        scol=status_class(stab)
        body += f"<p class='explanation-head {scol}'>企稳：{esc(stab)}</p>"
    for e in (t.get('history') or [])[-3:]:
        stamp=e.get('stamp',''); when=stamp[8:10]+':'+stamp[10:12] if len(stamp)>=12 else ''
        body += f"<small>{esc(when)} {'买点' if e.get('side')=='buy' else '卖点'} · {esc(e.get('validity',''))}</small>"
    if holding and t.get('triggered'):
        body += '<small>做T须核对可卖老仓；当日新买通常不可卖</small>'
    return body+'</div>'


def opportunities(state):
    from opportunity_service import top_opportunities, DISPLAY_STRATEGIES
    picks = top_opportunities(state.get('picks', []))
    import opportunity_capital
    capital = opportunity_capital.snapshots([p for p in picks if p['strategy'] in ('setup','reversal')])
    descriptions = {
        'setup': '趋势整理或平台蓄势满足其一，股票去重后统一排名',
        'reversal': '已确认底背离、站回关键均线、动能修复',
        'bottom_volume': '低位三倍放量突破箱体，观察回踩企稳或右侧再突破',
    }
    coverage = ''
    parts = ["<div id='dynamic-pick' class='card section-anchor'><h2>动态选股 · 启动观察池</h2>",
             "<p class='muted'>整理蓄势突破、低位反转和底部三倍量分别展示；整理蓄势与低位反转各优选5只，三倍量优选5只。评分用于排序，不代表上涨概率。</p>",
             f"<p>更新 {esc(state.get('updated_at') or '等待首轮')} · 已扫描 {state.get('scanned',0)}/{state.get('universe_size',0)} 只 · 有效 {state.get('ok',0)} 只 · 数据不足/失败 {state.get('failed',0)} 只{coverage}{' · 扫描中' if state.get('running') else ''}</p>",
             "<form method='post' action='/api/opportunities/scan'><button>更新日线并重新扫描</button></form>"]

    def price(p, field):
        value = p.get(field, 0) or 0
        try:
            return f'{float(value):.2f}' if float(value) > 0 else '—'
        except (TypeError, ValueError):
            return '—'

    def render_compact_group(key):
        name = DISPLAY_STRATEGIES[key]
        group = [p for p in picks if p['strategy'] == key]
        total = state.get('candidate_counts', {}).get(key, len(group))
        parts.append(f"<section class='opportunity-group' data-strategy='{key}'><h3>{name} · 优选 {len(group)} 只</h3><p class='muted'>{descriptions.get(key, '')} · 本轮候选 {total} 只</p>")
        parts.append("<div class='opportunity-scroll'><table class='opportunity-table'><colgroup><col style='width:4%'><col style='width:14%'><col style='width:13%'><col style='width:24%'><col style='width:17%'><col style='width:18%'><col style='width:10%'></colgroup><thead><tr><th>排名</th><th>股票</th><th>趋势 / 评分</th><th>主力资金</th><th>当前状态</th><th>参考价格</th><th>现价</th></tr></thead><tbody>")
        if not group:
            parts.append("<tr><td colspan='7' class='opportunity-empty'>本轮暂无符合条件的股票。</td></tr>")
        for rank, p in enumerate(group, 1):
            trend = '30周线 ' + str(p.get('weekly_stage', '待更新'))
            trend_note = ('30周均线四阶段判断；仅使用已完成周K线；依据周线日期：'
                          +str(p.get('weekly_asof') or '待更新')+'；'
                          +str(p.get('weekly_stage_reason') or '阶段依据待更新')
                          +'；评分为选股策略评分，不是30周趋势得分。')
            trend_color = STATUS_COLORS[{2:'up',4:'down'}.get(p.get('weekly_stage_code'), 'neutral')]
            stage = p.get('stage', '等待买点')
            reason = p.get('reason', '')
            levels = ''.join(f"<div class='plan-row {cls}'><span class='plan-key'>{label}</span><span class='plan-price'>{price(p, field)}</span></div>" for label, field, cls in [('回踩','support','plan-add'),('压力','pressure','plan-reduce'),('突破','trigger','plan-add'),('失效','stop','plan-stop')])
            state_color = STATUS_COLORS[status_tone(stage)]
            setup_tags = '＋'.join(p.get('setup_tags', []))
            tags_html = f"<small>{esc(setup_tags)}</small>" if setup_tags else ''
            stamp = str(p.get('quote_updated_at','—'))
            price_label = '最近收盘' if '收盘' in stamp or not p.get('price') else '现价'
            parts.append(f"<tr class='opportunity-pick'><td><span class='opportunity-rank'>{rank}</span></td>"
                         f"<td class='stock-cell'><span class='stock-code'>{esc(p.get('code',''))}</span><span>{esc(p.get('name',''))}</span>{opportunity_holdings_view.add_form(p)}</td>"
                         f"<td title='{esc(trend_note)}'><div class='opportunity-trend' style='color:{trend_color}'>{esc(trend)}</div><small>评分 {float(p.get('score',0) or 0):.1f}</small></td>"
                         f"{opportunity_capital.cell(capital.get(p.get('code')))}"
                         f"<td class='opportunity-description' title='{esc(reason)}' tabindex='0'><strong style='color:{state_color}'>{esc(stage)}</strong>{tags_html}<small>悬停查看依据</small></td>"
                         f"<td><div class='level-plan'>{levels}</div></td>"
                         f"<td title='日线 {esc(p.get('bar_date',''))}；报价 {esc(stamp)}'><span class='price-main'>{price(p,'price')}</span><small>{price_label}</small></td></tr>")
        parts.append('</tbody></table></div></section>')

    parts.append("<div class='opportunity-grid'>")
    for key in ('setup', 'reversal'):
        render_compact_group(key)
    parts.append('</div>')
    parts.append("<style>.pick-capital{font-size:11px}.opportunity-table .pick-capital small{font-size:10px;margin-top:2px}.opportunity-table .pick-capital .up{color:#dc2626}.opportunity-table .pick-capital .down{color:#15803d}@media(max-width:1200px){.opportunity-grid{grid-template-columns:1fr}}</style>")
    parts.append(opportunity_holdings_view.render())

    # 底部三倍量单独占一行，采用宽表展示信号日、量能、箱体、低位、买点和止损。
    key = 'bottom_volume'
    import bottom_volume_schedule as schedule
    round_state = schedule.read()
    latest_round, close_fallback = schedule.formal_round(round_state)
    group = state.get('bottom_entry_pool', [p for p in picks if p['strategy'] == key])
    from concept_tags import fetch_concept_tags
    sector_tags = fetch_concept_tags([p['code'] for p in group], active=False)
    total = state.get('candidate_counts', {}).get(key, len(group))
    parts.append(f"<section id='bottom-volume' class='bottom-volume-group opportunity-group' data-strategy='{key}'><div class='bv-heading'><h3>底部三倍量 · 资金共振</h3><details class='bv-description'><summary><span class='bv-expand'>展开说明</span><span class='bv-collapse'>收起说明</span></summary><div class='bv-description-body'><p class='muted'>先看回踩转强，再看资金延续，最后跟踪趋势 · 每日最多5只，不凑数</p>")
    if close_fallback:
        parts.append("<p class='status-neutral'>全市场扫描未完整；逐只核验合格即可展示。上一轮已核验名单标注日期保留，已确认失效者移出。</p>")
    round_label = '已恢复的日线跟踪' if latest_round.get('phase') == 'daily_recovery' else '收盘确认'
    parts.append(f"<p class='muted'>仅按日线推荐：交易日15:10启动收盘扫描，成功后统一更新名单与排名；盘中保留名单，只更新报价和破位风险。</p>")
    if latest_round:
        parts.append(f"<p>{esc(latest_round.get('day'))} {round_label} · 完成 {esc(latest_round.get('completed_at'))} · 检查 {latest_round.get('processed',0)}/{latest_round.get('total',0)} · 数据不足 {latest_round.get('failed',0)} · 候选 {len(latest_round.get('items',[]))}</p>")
    else:
        parts.append("<p class='status-neutral'>等待首轮日线扫描完成。</p>")
    if round_state.get('running'):
        parts.append(f"<p class='status-neutral'>正在{'午盘初筛' if round_state.get('phase')=='noon' else '收盘确认'}：{round_state.get('processed',0)}/{round_state.get('total',0)}，完成后统一发布。</p>")
    import bottom_volume_daily_view
    table_html = bottom_volume_daily_view.render(group, sector_tags)
    intro, separator, table_html = table_html.partition('</p>')
    parts.append(intro + separator)
    parts.append('</div></details></div>')
    import bottom_volume_resonance
    parts.append("<p class='status-neutral' style='margin:6px 0 10px;font-size:13px'>"+esc(bottom_volume_resonance.status_text())+"</p>")
    parts.append(table_html)
    parts.append("<style>#bottom-volume .bv-heading{display:grid;grid-template-columns:auto 1fr;align-items:center;gap:8px 14px;margin-bottom:10px}#bottom-volume .bv-heading h3{margin:0}#bottom-volume .bv-description{display:contents}#bottom-volume .bv-description summary{grid-column:2;cursor:pointer;color:#2563eb;font-size:12px;width:max-content}#bottom-volume .bv-description-body{grid-column:1/-1;padding:8px 12px;background:#f8fafc;border-radius:6px;font-size:12px}#bottom-volume .bv-description-body p{margin:5px 0;min-height:0;line-height:1.5}#bottom-volume .bv-collapse{display:none}#bottom-volume details[open] .bv-collapse{display:inline}#bottom-volume details[open] .bv-expand{display:none}@media(max-width:700px){#bottom-volume .bv-heading{grid-template-columns:1fr}#bottom-volume .bv-description summary{grid-column:1}}</style>")
    parts.append('</section>')
    parts.append(triple_volume_holdings_view.render())
    parts.append("<style>.bottom-volume-group{margin-top:28px}.bottom-volume-group .opportunity-scroll{width:100%;min-width:0;box-sizing:border-box}.bottom-volume-group .bottom-volume-table{width:100%;min-width:0;table-layout:fixed;font-size:12px}.bottom-volume-table .bottom-sector{color:#475569;font-size:12px;overflow-wrap:anywhere}.bottom-volume-table th,.bottom-volume-table td{padding:8px 4px;line-height:1.45;text-align:center;vertical-align:middle;overflow-wrap:anywhere;white-space:normal}.bottom-volume-table th{background:#f8fafc;color:#334155;white-space:normal;font-size:12px}.bottom-volume-table .stock-cell{text-align:left}.bottom-volume-table .opportunity-description{text-align:left}.bottom-volume-table .bottom-buy-ref{text-align:left;line-height:1.7}.bottom-volume-table .bottom-flow{color:#9f1239;font-weight:700}.bottom-volume-table .plan-stop{color:#15803d;font-weight:700}.bottom-volume-table small{display:block;color:#64748b;font-size:11px}.bottom-volume-table .up{color:#b91c1c}.bottom-volume-group .bottom-volume-table .stock-code{white-space:normal;font-size:12px}.bottom-volume-group .bottom-volume-table .price-main{white-space:normal;font-size:13px}.bottom-volume-table .opportunity-description strong{font-size:12px}.bottom-volume-table .opportunity-description p{margin:3px 0 0;font-size:11px}.bottom-volume-table .bottom-buy-ref{font-size:12px;line-height:1.5}</style>")
    parts.append("<p class='muted'>使用已收盘日线进行推荐；数据异常不清空已保存名单。持仓离榜仍持续跟踪。</p><p><a href='/strategy-history'>查看信号变化记录</a> · <a href='/strategy-research'>查看历史验证</a></p></div>")
    return ''.join(parts)

def risk_html(stocks, actions, sentiment_score=None, sentiment_label=None):
    r = portfolio_risk(stocks, actions)
    mood = f"{sentiment_score:.1f}" if sentiment_score is not None else '—'
    label = sentiment_label if sentiment_score is not None and sentiment_label else '待更新'
    tone = status_class(label)
    return (f"<div class='action-summary'><b>持仓风险</b>"
            f"<span>市场情绪：<b class='{tone}'>{esc(label)} {mood}</b></span>"
            f"<span>已录入市值 {r['market_value']:,.0f} 元</span>"
            f"<span>跌至当前失效位的估计损失 {r['to_stop_loss']:,.0f} 元</span></div>")


def document(title, body):
    return f"<!doctype html><html lang='zh-CN'><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>{title}</title><style>body{{font:15px/1.7 system-ui;margin:30px auto;max-width:1200px;padding:0 20px;background:#f6f8fb;color:#24324a}}table{{border-collapse:collapse;width:100%;background:white}}td,th{{border:1px solid #dce3ee;padding:9px;text-align:left}}small{{color:#64748b}}a{{color:#245dc9}}</style><a href='/'>← 返回分析面板</a><h1>{title}</h1>{body}</html>"


def history_page():
    rows = history(200)
    body = "<p>仅记录状态变化；同状态刷新不重复写入。记录从本次升级开始积累。</p><table><tr><th>时间</th><th>股票</th><th>类别</th><th>状态</th><th>说明</th></tr>"
    for r in rows:
        p = r["payload"]
        note = p.get('note',p.get('reason',''))
        if r['category'] == '每日计划':
            note = f"回踩 {p.get('add',0):.2f}；突破 {p.get('breakout',0):.2f}；失效 {p.get('stop',0):.2f}；日线 {p.get('bar_date','')}"
        body += f"<tr><td>{esc(r['time'])}</td><td>{esc(r['code'])}</td><td>{esc(r['category'])}</td><td>{esc(r['state'])}</td><td>{esc(note)}</td></tr>"
    return document("信号变化记录", body + "</table>")


def bottom_pullback_research_page():
    study = Path(__file__).resolve().parent / 'reports' / 'bottom_volume_pullback_study.json'
    if study.exists():
        report=json.loads(study.read_text(encoding='utf8'))
        body="<h2>低位三倍量 → 缩量回踩 → 次日企稳</h2><p>离线事件研究：成功、失败和未完成样本均保留。以下是后续价格路径统计，不是可成交策略收益或胜率。</p>"
        body+=f"<p>生成 {esc(report['created_at'])} · 缓存股票 {report['coverage'].get('files',0)} · 原始信号 {report['coverage'].get('signals',0)} · 数据范围 {esc(' ～ '.join(report['period']))}</p>"
        body+='<table><tr><th>跟踪期限</th><th>企稳确认</th><th>确认前破位</th><th>未确认</th><th>窗口未结束</th><th>确认后20日：样本/上涨/下跌/持平</th><th>平均价格变化</th></tr>'
        for g in report['groups']:
            o=g['outcomes'];m=g['metrics']['pullback_20']
            body+=f"<tr><td>{g['window']}日</td><td>{o.get('confirmed',0)}</td><td>{o.get('broken',0)}</td><td>{o.get('unconfirmed',0)}</td><td>{o.get('incomplete',0)}</td><td>{m['n']} / {m['positive']} / {m['negative']} / {m['flat']}</td><td>{m['mean']}%</td></tr>"
        body+='</table><p>'+esc(report['limitations'])+'</p><p>线上仍保留8日跟踪。15/20日仅作对照，不据此自动更改参数；福建水泥的个案收益尚未单独核验。</p>'
        return document('三倍量回踩企稳 · 历史验证',body)
    return document('三倍量回踩企稳 · 历史验证', '<p>历史研究尚未完成，结果生成后展示；不以单只成功股票推断收益。</p>')


def research_page():
    path = Path(__file__).resolve().parent / "reports" / "strategy_backtest_v2.json"
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return document("分策略历史验证", "<p>尚无新策略验证结果。</p>")
    body = "<p><b>以下仅验证旧版日线放量突破分支，不验证当前60分钟启动前试仓规则。试仓v1尚无完整样本外收益报告，当前先积累模拟信号。</b></p>"
    body += f"<p>生成时间 {esc(report['created_at'])}；样本 {report['sample']} 只；每只最多回放 {report['days']} 个交易日。</p>"
    body += "<p>" + esc(report["method"]) + "</p><table><tr><th>策略 / 时间段</th><th>观察信号</th><th>完成交易</th><th>净均收益</th><th>胜率</th><th>平均最大不利波动</th><th>止损退出率</th></tr>"
    for r in report["groups"]:
        body += f"<tr><td>{esc(r['name'])} / {esc(r['split'])}</td><td>{r['signals']}</td><td>{r['trades']}</td><td>{r['mean_return']:.2f}%</td><td>{r['win_rate']:.1f}%</td><td>{r['mean_mae']:.2f}%</td><td>{r['stop_rate']:.1f}%</td></tr>"
    body += "</table><p>" + esc(report["limitations"]) + "</p>"
    return document("分策略历史验证", body)


def report_markdown(base, results, signals, state):
    # Keep market context, replace all old per-stock strategy/level sections.
    lines = [base.split("## 今日候选",1)[0].rstrip(), "", "## 动态选股 · 启动观察池", "",
             "| 股票 | 类别 | 状态 | 突破 | 回踩 | 失效 | 日线 |", "|---|---|---|---:|---:|---:|---|"]
    from opportunity_service import top_opportunities, DISPLAY_STRATEGIES
    for p in top_opportunities(state['picks']):
        lines.append(f"| {p['code']} {p['name']} | {p['strategy_name']} | {p['stage']} | {p['trigger']:.2f} | {p['support']:.2f} | {p['stop']:.2f} | {p['bar_date']} |")
    lines += ["", "## 自选与持仓 · 保存的每日计划", "", "| 股票 | 趋势 | 状态 | 回踩 | 突破 | 压力 | 失效 | 计划日期 |", "|---|---|---|---:|---:|---:|---:|---|"]
    from trade_plans import action
    for r in results:
        stock = r['stock']
        a = action(stock,signals.get(stock.code,{}))
        p = a.get('levels',{})
        lines.append(f"| {stock.code} {stock.name} | {a.get('trend','待更新')} | {a['label']} {a['tier']} | {p.get('add',0):.2f} | {p.get('breakout',0):.2f} | {p.get('reduce',0):.2f} | {p.get('stop',0):.2f} | {a.get('plan_day','—')} |")
        t = a.get('intraday') or {}
        if t:
            lines.append(f"日内买卖：{stock.code} {t.get('status','等待')}；{t.get('note','')}")
            for e in t.get('history',[]):
                lines.append(f"- {e['stamp']} {e['status']}：{e['validity']}")
    lines += ["", "0表示数据缺失或无已知压力；候选与技术条件不等于下单指令。历史验证和信号记录可在网页查看。"]
    return '\n'.join(lines)+'\n'


def entry_explanation(action):
    p = action['entry']['primary']
    t = action.get('intraday') or {}
    label, tone, lower, upper = '观察', 'neutral', p.get('lower',0), p.get('upper',0)
    if t.get('side') == 'sell':
        lower, upper = t.get('lower',0), t.get('upper',0)
        if t.get('triggered'):
            label,tone = '卖出','down'
    elif p.get('actionable'):
        label,tone = '买入','up'
    elif action.get('label') in ('退出风险','止损'):
        label,tone,lower,upper = '卖出','down',0,0
    warning=action.get('early_warning') or {}
    if label=='观察' and warning.get('active'):
        label=warning['label'];tone='up' if warning['side']=='buy' else 'down'
        lower,upper=warning['lower'],warning['upper']
    if label=='观察':
        if t.get('side')=='sell':label='卖出观察'
        elif lower and upper:label='买入观察'
        else:label='等待信号'
    details = [action.get('note',''), p.get('name','')+'：'+p.get('status',''), '空间判断：'+p.get('space','暂无法评估')]
    if warning:
        details.append('5分钟：'+warning.get('reason','')+'；信号时间 '+warning.get('stamp',''))
        event=warning.get('last_event') or {}
        if event:details.append(event.get('event','')+' '+event.get('observed_at',''))
    for item in action['entry'].get('choices',[]):
        details.append(item['name']+'：'+item['status']+'；'+item.get('basis',''))
    if t.get('side')=='sell': details.append(t.get('note',''))
    details.append('参考区间不等于成交保证。当天新买股票通常不可当天卖出。')
    context=action.get('operation_context') or {}
    if context:
        label,tone=context['label'],context['tone']
        lower,upper=context.get('lower',0),context.get('upper',0)
        details.append(context.get('note',''))
    price = f'{lower:.2f}～{upper:.2f}' if lower and upper else '暂未形成'
    direction='卖出' if label.startswith('卖出') else '买入' if label.startswith('买入') else ''
    price_line=f'{direction}参考：{price}' if direction else '暂无明确买卖方向'
    if context:
        price_line=('减仓参考：'+price if '减仓' in label else ('买入参考：' if label in ('买入观察','买入') else '试仓参考：')+price) if lower and upper else ('关注回踩承接' if label in ('突破后持有观察','突破回踩观察') else '等待合适入场' if label=='突破后观察' else '等待收线确认' if label=='突破回落观察' else '暂停新增买入' if label=='暂缓买入' else (context.get('note') or '风险条件触发，暂停低吸'))
    if context.get('summary') and not (lower and upper):price_line=context['summary']
    if context.get('swing') and lower and upper:
        price_line=('试仓参考：' if context.get('swing_stage')=='trial' else '观察区间：')+price
    if label=='等待信号' and warning.get('reason')=='等待首根5分钟收线（最早9:36）':price_line=warning['reason']
    space_hint=context.get('space_hint','') if lower and upper else ''
    hint_html=f"<p class='explanation-head status-neutral'>{esc(space_hint)}</p>" if space_hint else ''
    if space_hint:details.append(space_hint+'；仅作辅助参考')
    if context.get('swing_stage'):
        target=context.get('target',0);stop=context.get('stop',0)
        target_text=f'{target:.2f}' if target else '待评估'
        hint_html+=f"<p class='explanation-head status-neutral'>首目标 {target_text} · 失效 {stop:.2f}</p>"
        if target and upper>stop:
            details.append(f'按观察区间上沿计算：至首目标空间 {(target/upper-1)*100:.1f}%；至失效价距离 {(1-stop/upper)*100:.1f}%；目标为参考压力，不是保证收益')
        if not target:details.append('已知压力已被越过或目标缺失，仅保持启动观察，不升级试仓')
    label_html=esc(label)
    if lower and upper and label in ('买入观察','买入预警','卖出观察','卖出预警','减仓观察','减仓预警'):
        word=label[:2]
        direction_tone='up' if word=='买入' else 'down'
        label_html=f"<span class='status-{direction_tone}'>{esc(word)}</span><span class='status-neutral'>{esc(label[2:])}</span>"
        tone=direction_tone
    alert=action.get('divergence_alert') or {}
    alert_html=''
    if alert:
        details.append(alert.get('note',''))
        cross_detail=f" · {alert.get('cross_kind','')} {alert.get('cross_date','')}" if alert.get('strengthened') else ' · 等待后续金叉' if alert.get('side')=='buy' else ' · 等待后续死叉'
        alert_html=f"<p class='explanation-head status-{esc(alert['tone'])}'>{esc(alert['label'])}｜{esc(alert['kind'])}</p><p class='status-neutral' style='font-size:12px'>日线形态确认 {esc(alert['confirmed_date'])}{esc(cross_detail)} · 非当日成交指令</p>"
    bias=action.get('early_t') or {}
    bias_line=''
    if bias:
        details.append(bias.get('note',''))
        stamp=bias.get('stamp','')
        clock=(stamp[8:10]+':'+stamp[10:12]+'收线') if len(stamp)==12 else ''
        bias_line=f"<p class='explanation-head status-{esc(bias['tone'])}'>{esc(bias['label'])}<span class='status-neutral' style='font-size:12px'>（{esc(bias['phase'])}）</span></p>"
        details.append('早盘方向依据时间：'+clock)
        if label=='等待信号':
            label='等待观察';label_html=esc(label);price_line=bias.get('hint') or bias.get('reason','')
    if p.get('basis'):
        details.insert(1, '入场依据：'+str(p['basis']))
    if action.get('reasons'):
        reasons=action['reasons']
        details.insert(1, '判断依据：'+('；'.join(map(str,reasons)) if isinstance(reasons,list) else str(reasons)))
    heading='买入依据（观察不等于已触发买入）' if '买入' in label or '试仓' in label else '当日操作依据'
    tooltip=esc(chr(10).join([heading]+list(dict.fromkeys(str(d).strip() for d in details if str(d).strip()))))
    return f"<div class='operation-compact' tabindex='0' style='cursor:help' title='{tooltip}'>{alert_html}{bias_line}<p class='explanation-head status-{tone}' title='{tooltip}'>{label_html}</p><p class='explanation-head operation-price status-{tone}' title='{tooltip}'>{price_line}</p>{hint_html}</div>"


def entry_prices(action, original):
    levels = action.get('levels') or {}
    states = action.get('price_states') or {}
    primary = (action.get('entry') or {}).get('primary') or {}
    parts = ["<div class='entry-prices'>"]
    for key,label in [('add','支撑'),('reduce','压力'),('breakout','突破'),('stop','失效')]:
        state = states.get(key) or {}
        value = state.get('price',levels.get(key,0))
        status,tone = state.get('status',''),state.get('tone','neutral')
        if not status and primary.get('lower'):
            relevant = key=='breakout' and primary.get('kind')=='breakout'
            if relevant and not primary.get('actionable') and '等待' in primary.get('status',''):
                status = primary['status']
        suffix = f" <span class='reference-status status-{tone}'>（{esc(status)}）</span>" if status else ''
        amount = f'{value:.2f}' if value else '待形成'
        detail = state.get('detail','')

        from entry_methods import number
        current = number(action.get('reference_current_price', action.get('price')))
        reached = current > 0 and number(value) > 0 and (current <= value if key in ('add','stop') else current >= value)
        price_tone = ('status-down' if key in ('add','stop') else 'status-up') if reached else ''
        if reached:
            detail += f'；现价 {current:.2f} 已到达或越过此价位；到价颜色不代表有效突破/跌破确认。'
        structural_html = ''
        if key=='add':
            structural = states.get('structural') or {}
            structural_price = number(structural.get('price', levels.get('add')))
            structural_amount = f'{structural_price:.2f}' if structural_price else '待形成'
            structural_tone = 'status-down' if current > 0 and structural_price > 0 and current <= structural_price else ''
            structural_status = structural.get('status','')
            structural_suffix = f" · {esc(structural_status)}" if structural_status else ''
            structural_detail = structural.get('detail','结构支撑依据：'+str(levels.get('add_basis','待确认')))
            structural_html = f" <span class='structural-reference {structural_tone}' tabindex='0' title='{esc(structural_detail)}'>（结构支撑：{structural_amount}{structural_suffix}）</span>"
        parts.append(f"<div class='entry-distance' tabindex='0' title='{esc(detail)}'><span class='{price_tone}'>{label}：{amount}</span>{suffix}{structural_html}</div>")
    parts.append('</div>')
    return ''.join(parts)


def short_trend_cell(action,stage_text,weekly_color):
    t=action.get('short_trend') or {}
    label=t.get('display_label',t.get('label','数据待确认'));tone=t.get('display_tone',t.get('tone','neutral'))
    ma5=float(t.get('ma5',0) or 0)
    detail=(f"5日线 {ma5:.2f}｜" if ma5 else '')+t.get('detail','等待完整日线')
    tip='按每天收盘价与当天5日线比较；连续3个交易日确认，贴线重置。已确认日线日期：'+t.get('asof','待更新')
    if t.get('live_ma5'):tip+=f"；盘中动态5日线：{t['live_ma5']:.2f}，仅作观察，不计入连续天数"
    body=f"<div class='stage-summary' title='{esc(tip)}'><b class='status-{esc(tone)}'>短线趋势：{esc(label)}</b><small>{esc(detail)}</small>"
    if t.get('display_label') in ('盘中修复，待收盘','盘中转弱，待收盘') and t.get('live_ma5'):
        history=(f"连续线下{t.get('count',0)}天" if t.get('side')==-1 else f"连续线上{t.get('count',0)}天" if t.get('side')==1 else '贴线待确认')
        body=f"<div class='stage-summary' title='{esc(tip)}'><b class='status-neutral'>短线趋势：{esc(label)}</b><small>今日动态5日线：{t['live_ma5']:.2f}</small><small>上次收盘：{esc(history)}</small>"
    elif t.get('intraday'):body+=f"<small class='status-neutral'>{esc(t['intraday'])}</small>"
    p=action.get('position_trend') or {}
    direction={1:'均线向上',-1:'均线向下',0:'均线走平'}.get(p.get('slope'),'待更新')
    detail=f"20日线 {p['ma20']:.2f}｜{direction}" if p.get('ma20') else '等待完整日线'
    background=f"已确认日线：{p.get('asof','待更新')}；20日线与5个交易日前比较方向；连续线下{p.get('below_days',0)}天"
    if p.get('ma60'):background+=f"；60日线背景 {p['ma60']:.2f}，不作为单独入场门槛"
    body+=f"<b class='status-{esc(p.get('tone','neutral'))}' title='{esc(background)}'>底仓：{esc(p.get('label','数据待确认'))}</b><small>{esc(detail)}</small></div>"
    return body

