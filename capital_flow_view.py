"""Dated signed-flow board presentation."""
from datetime import datetime
from html import escape as esc
import strategy_engine as engine


def state(p,now=None):
    now=now or datetime.now()
    stamp=str(p.current_at or '')
    today=now.strftime('%Y-%m-%d')
    from capital_flow_board import days
    if p.history_dates != ','.join(days(now)):return '历史日期待对齐','status-neutral'
    if p.flow_version!=2 or p.current_net is None or p.current_ratio is None or not stamp or stamp[:10]!=today or p.history_note:
        return '方向待确认','status-neutral'
    if engine.is_trading_day(now) and '09:25'<=now.strftime('%H:%M')<'15:00' and not engine.quote_fresh(stamp,now,1200):
        return '快照待更新','status-neutral'
    if not p.history_source.startswith('东方财富'):return '口径不同，待确认','status-neutral'
    if p.main_net_inflow<0:
        return ('历史流出，当日回流','up') if p.current_net>0 else ('流出延续','down') if p.current_net<0 else ('当日资金平衡','status-neutral')
    return ('流入延续','up') if p.current_net>0 else ('历史流入，当日流出','down') if p.current_net<0 else ('当日资金平衡','status-neutral')


def render(inflow,outflow):
    out=["<div class='card signed-flow'><h2>主力资金 · 历史方向与当日变化</h2><details><summary>统计口径与数据时间</summary><p>近3日净额：最近3个完整交易日主力净额正负相抵；入榜需至少2/3日同向，且三日合计符合榜单方向。盘中固定名单与排名，当日快照约15分钟更新；收盘历史完整后换榜，不足10只不补单日股票。</p><p>候选来自数据源5日资金排序的前35只主板股票，不是全市场逐股排名。日期与来源悬停查看。不同来源口径不直接判定回流；历史缺失保留旧榜但不虚构三日净额。回流表示该快照为正，不表示刚刚由负转正，也不等于买点。</p></details><div class='capital-panels'>"]
    for title,items,direction in [('历史净流入',inflow,'流入'),('历史净流出',outflow,'流出')]:
        out.append(f"<div><h3>{title} · {len(items[:10])}只</h3><table class='capital-table'><thead><tr><th>排名</th><th>股票</th><th>最新价 / 涨跌幅</th><th>近3日净额</th><th>同向天数</th><th>当日净额 / 占比</th><th>资金状态</th></tr></thead><tbody>")
        for i,p in enumerate(items[:10],1):
            label,tone=state(p)
            signed=f'{p.main_net_inflow/1e8:+.2f}亿' if p.flow_version==2 else '待核验'
            n=f'{direction} {p.sustained_days}/3日' if p.flow_version==2 else '待核验'
            current=f'{p.current_net/1e8:+.2f}亿<br><small>{p.current_ratio:+.2f}%</small>' if p.current_net is not None and p.current_ratio is not None else '—<br><small>快照待更新</small>'
            color='up' if (p.current_net or 0)>0 else 'down' if (p.current_net or 0)<0 else 'status-neutral'
            history=esc(p.history_dates+' '+p.history_source+' '+p.history_note)
            stamp=esc(p.current_at or '无可靠快照时间')
            out.append(f"<tr><td>{i}</td><td>{esc(p.code)}<br>{esc(p.name)}</td><td>{p.price:.2f}<br><small class='{'up' if p.change_pct>0 else 'down'}'>{p.change_pct:+.2f}%</small></td><td title='{history}' class='{'up' if p.main_net_inflow>0 else 'down'}'>{signed}</td><td title='{history}'>{n}</td><td class='{color}' title='{stamp}'>{current}</td><td class='{tone}'>{label}<small>{stamp}</small></td></tr>")
        if not items:out.append('<tr><td colspan="7">暂无符合完整三日口径的候选；等待数据同步。</td></tr>')
        out.append('</tbody></table></div>')
    out.append("</div><style>.signed-flow .capital-table{table-layout:fixed;font-size:12px}.signed-flow .capital-table th,.signed-flow .capital-table td{white-space:normal;overflow-wrap:anywhere;min-width:0;padding:7px 4px}.signed-flow small{display:block;font-size:11px;color:#64748b}.signed-flow td:nth-child(6) small{color:inherit}.signed-flow summary{cursor:pointer;color:#2563eb;font-size:12px}.signed-flow .capital-table th:nth-child(1){width:5%}.signed-flow .capital-table th:nth-child(2){width:15%}.signed-flow .capital-table th:last-child{width:24%}@media(max-width:1100px){.signed-flow .capital-panels{grid-template-columns:1fr}}</style></div>")
    return ''.join(out).replace("class='card signed-flow'", "id='capital-flow' class='card signed-flow section-anchor'", 1)
