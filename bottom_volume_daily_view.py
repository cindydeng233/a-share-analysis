"""Stable daily triple-volume display: rankings change only when rounds publish."""
import bottom_volume as bv
import strategy_engine as engine
from datetime import datetime
from html import escape
from triple_volume_holdings_view import add_form


def refresh_panel(page):
    """Keep a cached full page from showing an obsolete recommendation list."""
    import re
    import bottom_volume_resonance as resonance
    from concept_tags import fetch_concept_tags
    if not re.search(r"<section\b[^>]*id=['\"]bottom-volume['\"]",page):return page
    pool=[enrich(p) for p in resonance.display()]
    tags=fetch_concept_tags([p['code'] for p in pool],active=False)
    content=render(pool,tags)
    intro,separator,table=content.partition('</p>')
    panel=("<section id='bottom-volume' class='bottom-volume-group opportunity-group' data-strategy='bottom_volume'>"
           "<div class='bv-heading'><h3>底部三倍量 · 资金共振</h3><details class='bv-description'><summary>展开说明</summary>"
           "<div class='bv-description-body'>"+intro+separator+"</div></details></div>"
           "<p class='status-neutral' style='margin:6px 0 10px;font-size:13px'>"+escape(resonance.status_text())+"</p>"+table+"</section>")
    import sustained_strength
    page=re.sub(r"<section\b[^>]*id=['\"]sustained-strength['\"][^>]*>.*?</section>",'',page,flags=re.S)
    page=re.sub(r"<section\b[^>]*id=['\"]strength-paper['\"][^>]*>.*?</section>",'',page,flags=re.S)
    return re.sub(r"<section\b[^>]*id=['\"]bottom-volume['\"][^>]*>.*?</section>",lambda _:sustained_strength.render()+panel,page,count=1,flags=re.S)


def rank(p):
    if 'resonance_tier' in p:
        from bottom_volume_resonance import rank as resonance_rank
        return resonance_rank(p)
    tone=p.get('tone','wait')
    return ({'pullback':0,'right':1,'left':2,'wait':3,'broken':4}.get(tone,3),-float(p.get('score',0) or 0),p['code'])


def enrich(p, quote=None, live_check=True):
    p=dict(p)
    # The scan stores daily state, not the former minute-entry verdict.
    p.pop('entry_fit',None)
    preview=p.get('round_phase')=='noon' and p.get('signal_date')==p.get('round_day')
    p['buy_state']='午盘候选·待收盘确认' if preview else p.get('historical_state') or p.get('buy_state') or '等待买点'
    p['daily_advice']=bv.entry_advice(dict(p,price=p.get('latest_close',p.get('price',0))))
    q=quote or {}
    if engine.quote_fresh(q.get('updated_at'),datetime.now()):
        p.update(price=q['price'],quote_updated_at=q['updated_at'],change_pct=q.get('change_pct'))
        if q['price']<=float(p.get('stop',0) or 0):p['live_risk']='现价跌破止损，暂停入场'
    import bottom_volume_trial
    p['trial_state']=bottom_volume_trial.snapshot(p,q) if live_check else dict(label='历史候选｜等待核验',tone='neutral',note='本轮未进入前5只实时核验名单')
    return p


def render(pool,tags):
    esc=lambda s:escape(str(s),quote=True)
    def num(p,k):
        v=float(p.get(k,0) or 0)
        return f'{v:.2f}' if v else '—'
    from bottom_volume_resonance import select
    pool=select(pool)
    out=["<p class='muted'>每日最多5只，不凑数。仅推荐低位回踩转强、低位回踩守住两档。放量前分位≤35、当前收盘分位≤50；≤25和≤40优先。首次放量未回踩只入折叠候选，失效移出推荐。近3日净流入、至少2日流入且最新收盘日仍流入；日线与资金日期对齐。收盘更新排名，盘中仅核验入场与风险。资金数据为供应商估算，不代表已验证的上涨概率。详细依据悬停查看。</p>",
         "<div class='opportunity-scroll'><table class='bottom-volume-table daily-compact'><colgroup><col style='width:11%'><col style='width:7%'><col style='width:6%'><col style='width:6%'><col style='width:6%'><col style='width:7%'><col style='width:17%'><col style='width:9%'><col style='width:9%'><col style='width:7%'><col style='width:6%'><col style='width:9%'></colgroup><thead><tr><th>股票 / 板块</th><th>信号日</th><th>放量倍数</th><th>箱体突破</th><th>信号日涨幅</th><th>低位位置</th><th>买点状态 · 本轮判断</th><th>买点参考</th><th>当前止损</th><th>现价</th><th>主力资金</th><th>操作</th></tr></thead><tbody>"]
    for i,p in enumerate(sorted(pool,key=rank)[:5],1):
        advice=p.get('daily_advice') or bv.entry_advice(p)
        state=p.get('buy_state','等待买点');tone=p.get('tone')
        basis='上午初筛，待收盘确认' if p.get('round_phase')=='noon' and p.get('signal_date')==p.get('round_day') else '已收盘日线'
        trial=p.get('trial_state') or dict(label='历史候选｜等待核验',tone='neutral',note='历史企稳不代表当前可买')
        state=p['resonance_label']
        if p.get('resonance_historical'):
            state='历史保留｜'+state
            trial=dict(label='等待最新核验 · 非当期推荐',tone='neutral',note='保留上轮已核验结果；依据日期 '+str(p.get('resonance_day')),actionable=False)
        if p.get('round_fallback'):
            state='历史跟踪｜'+state
        color='#dc2626' if p['resonance_tier']==0 and not p.get('resonance_historical') else '#ca8a04'
        focus='<small style="color:#dc2626">★ 回踩转强试仓关注</small>' if trial.get('actionable') else ''
        sector='、'.join(tags.get(p['code'],{}).get('tags',[])[:1]) or '板块待同步'
        action=trial['label']
        if p.get('live_risk'):action=p['live_risk'];color='#15803d'
        action_color=color
        flow='—<small>数据待更新</small>'
        f=p.get('resonance_flow') or {}
        if f:
            flow=f"<span title='{esc(str(f.get('dates',[]))+'；'+f.get('source',''))}'>{float(f['net'])/1e8:+.2f}亿<small>近3日 · {f['days']}/3日流入</small><small>末日 {float(f['latest_net'])/1e8:+.2f}亿</small></span>"
        out.append(f"<tr><td class='stock-cell'><b>{i}. {esc(p['code'])}<br>{esc(p.get('name',''))}</b>{focus}<small>{esc(sector)}</small></td>"
                   f"<td>{esc(p.get('signal_date','—'))}<small>T+{esc(p.get('days_since',0))}</small></td><td><b>{num(p,'volume_ratio')}x</b></td>"
                   f"<td>{num(p,'box_breakout_pct')}%<small>{num(p,'box_high')}</small></td><td>{num(p,'gain_pct')}%</td>"
                   f"<td title='历史样本：放量前 {p['resonance_evidence'].get('pre_samples',0)}日；当前 {p['resonance_evidence'].get('current_samples',0)}日'><b>{p['resonance_evidence']['pre_percentile']:.0f} → {p['resonance_evidence']['current_percentile']:.0f}分位</b><small>放量前 → 当前收盘</small><small>{p['resonance_evidence'].get('current_samples',0)}日样本</small></td>"
                   f"<td title='{esc(trial.get('note',''))}'><b style='color:{color}'>{esc(state)}</b><small style='color:{action_color}'>{esc(action)}</small><small>依据 {esc(p.get('latest_date',''))} {basis}</small></td>"
                   f"<td>回踩 {num(p,'pullback_support') if p.get('pullback_support') else num(p,'box_high')}<small>右侧突破 {num(p,'signal_high')}</small></td>"
                   f"<td style='color:#15803d'>{num(p,'stop')}<small>{esc(p.get('stop_basis',''))}</small></td>"
                   f"<td>{num(p,'price')}<small>{esc(p.get('quote_updated_at') or '本轮收盘价')}</small></td><td>{flow}</td><td class='bv-record-action'>{add_form(p)}</td></tr>")
    if not pool:
        import bottom_volume_resonance as resonance
        progress='正在逐只核验，合格即展示。' if resonance.read().get('running') else '本轮核验已结束；可查看候选观察及筛选依据。'
        out.append('<tr><td colspan="12">暂无通过同日量价与资金核验的推荐；'+progress+'</td></tr>')
    out.append('</tbody></table></div>')
    import bottom_volume_resonance as resonance
    saved=resonance.read()
    candidates=[p for p in saved.get('items',[]) if p.get('resonance_tier')==2 and resonance.low_position(p) and not resonance.failed(p)]
    invalid={p['code']:p for p in saved.get('rejected',[]) if p.get('excluded_reason')=='计划已失效'}
    invalid.update({p['code']:p for p in saved.get('items',[]) if resonance.failed(p)})
    for title,group in [('候选观察 · 未回踩或位置偏离',candidates),('失效记录 · 不再推荐',list(invalid.values()))]:
        out.append(f'<details><summary>{title}（{len(group)}只）</summary>')
        for p in group:out.append(f"<p>{esc(p['code'])} {esc(p.get('name',''))} · 信号 {esc(p.get('signal_date',''))} · {'本次计划失效' if p['code'] in invalid else '等待回踩结构，不是买入推荐'}</p>")
        out.append('</details>')
    out.append("<details><summary>筛选依据与验证</summary><p>重点关注：近5日出现缩量回踩（低于此前5日均量85%）守住支撑，最新收盘突破回踩段高点且量能达此前5日均量1.2倍。提前观察：已缩量回踩守住，资金支持但未突破。尚未回踩或价格偏离的股票只列折叠候选。放量前分位≤35、当前收盘分位≤50，优先≤25和≤40；分位使用最多250日实际样本，短历史明确标注。同档先比较低位优势，再按原形态评分排序，最多5只；参数为初版，未证明提高胜率。</p><p><a href='/bottom-pullback-research'>原三倍量历史验证（不代表新组合策略验证结果）</a></p></details>")
    out.append("<style>#bottom-volume .daily-compact th,#bottom-volume .daily-compact td{padding:5px 4px;line-height:1.3}#bottom-volume .daily-compact small{display:block;line-height:1.3;margin:1px 0}#bottom-volume .daily-compact .tv-add{margin:0}#bottom-volume .daily-compact .bv-record-action .tv-add>button{font-size:11px;padding:5px 6px;line-height:1.3;max-width:100%;width:100%;box-sizing:border-box;white-space:normal;margin:0}#bottom-volume .daily-compact .bv-record-action{vertical-align:middle}</style>")
    return ''.join(out)
