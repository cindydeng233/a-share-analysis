"""Compact entry-priority cards. No network I/O during rendering."""
from html import escape
from bottom_volume_entry import rank
from triple_volume_holdings_view import add_form


def render(pool, tags):
    esc=lambda x:escape(str(x),quote=True)
    ready=sorted([p for p in pool if p.get('entry_fit',{}).get('ready') or p.get('entry_fit',{}).get('pullback_confirmed')],key=rank)
    waiting=sorted([p for p in pool if not (p.get('entry_fit',{}).get('ready') or p.get('entry_fit',{}).get('pullback_confirmed'))],key=rank)
    out=["<style>.entry-fit-grid{display:grid;grid-template-columns:minmax(160px,1fr) minmax(200px,1.4fr) minmax(200px,1.2fr);gap:14px;padding:12px 10px;border-bottom:1px solid #e2e8f0;font-size:14px;align-items:start}.entry-fit-grid>*{min-width:0;overflow-wrap:anywhere}.entry-fit-grid p{margin:3px 0}.entry-fit-grid small{color:#64748b}.entry-fit-grid .buy{color:#dc2626}.entry-fit-grid .risk{color:#15803d}.entry-fit-grid .wait{color:#ca8a04}.entry-fit-grid details{font-size:12px}.entry-fit-grid input{max-width:100%;box-sizing:border-box}.entry-fit-head{background:#f1f5f9;font-weight:700}@media(max-width:760px){.entry-fit-grid{grid-template-columns:1fr}.entry-fit-head{display:none}}</style>",
         "<p class='muted'>回踩企稳重点置顶，其次观察突破站稳；放量倍数仅作背景。全池评估，每轮最多展示5只优先观察；无合适位置不凑数。盘中约每分钟复核，接口延迟时自动降为等待。</p>",
         f"<h4>优先观察 · {min(len(ready),5)}只</h4>",
         "<div class='entry-fit-grid entry-fit-head'><div>股票 / 板块 / 现价</div><div>入场判断</div><div>价格与风险</div></div>"]
    def card(p):
        r=p.get('entry_fit',{});isready=r.get('ready');review=r.get('review')
        tag=(tags.get(p['code'],{}).get('tags') or ['板块待同步'])[0]
        price=float(p.get('price') or p.get('latest_close') or 0)
        price_label='报价' if p.get('quote_updated_at') else '本轮信号价'
        stop=float(p.get('stop') or 0)
        status=r.get('status','数据待更新')
        focus="<p class='buy'><b>★ 重点关注 · 回踩企稳</b></p>" if r.get('pullback_confirmed') else ''
        color='buy' if isready else 'risk' if '失守' in status or '已破' in status else 'wait'
        interval=f"<b class='buy'>{'复盘区间' if review else '入场参考'}：{r['lower']:.2f}～{r['upper']:.2f}</b>" if isready else "<span class='wait'>等待确认后再显示入场区间</span>"
        overhead=f"{r['overhead']:.2f}" if r.get('overhead') else '待确认'
        risk=f"<p>至失效位 {r['risk_pct']:.1f}% · 至压力 {r['room_pct']:.1f}%</p>" if isready else ''
        return (f"<article class='entry-fit-grid'><div><b>{esc(p.get('name'))} {esc(p['code'])}</b><p>{esc(tag)} · {price_label} {price:.2f}</p><small>信号 {esc(p.get('signal_date'))} · 放量 {float(p.get('volume_ratio') or 0):.2f}倍</small>{add_form(p)}</div>"
                f"<div>{focus}<b class='{color}'>{esc(status)}</b><p>{'休市复盘 · 非当前可买' if review else '盘中动态判断'}</p><details><summary>查看依据与时间</summary>{esc(r.get('reason',''))}<p>量价证据 {esc(r.get('stamp') or '待确认')}</p><p>报价 {esc(p.get('quote_updated_at') or '待更新')}</p><p>板块强度未参与确认；排名不代表收益概率。</p></details></div>"
                f"<div>{interval}<p class='risk'>失效：{stop:.2f}</p><p>上方压力：{overhead}</p>{risk}</div></article>")
    if not ready:out.append("<p class='status-neutral'>当前暂无合适入场位置；继续监测承接和突破，不代表候选策略失效。</p>")
    out.extend(card(p) for p in ready[:5])
    out.append(f"<details open><summary>等待 / 风险 · {len(waiting)}只（展示前5只）</summary>")
    out.extend(card(p) for p in waiting[:5])
    out.append('</details>')
    if len(ready)>5:out.append(f'<p class="muted">另有{len(ready)-5}只符合观察条件，按回踩企稳优先、入场风险与压力空间保留前5只。</p>')
    out.append('<details><summary>入场优先规则</summary><p>回踩：完整5分钟K线触及参考位附近并收回，收盘高于开盘和前收。突破：完整15分钟K线站稳，量能至少为历史同时间均量1.2倍。两类均要求现价位于参考位上方0.1%～1.5%，失效价未破。</p><p>上方压力取信号前历史确认高点；未知压力或价格余量不足1.5%时列入等待。回踩企稳优先置顶，再比较入场风险与压力余量。已确认企稳但压力不足时仍重点提示，保留限制原因，不显示可入场区间。这里的1.5%是试行价格缓冲，不是原来的1.5倍盈亏比，也未代表已经验证的最优参数。</p></details>')
    return ''.join(out)
