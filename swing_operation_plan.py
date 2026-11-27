"""Conditional swing entries, shared by initial render and live operation refresh."""
from datetime import datetime
from html import escape
from strategy_engine import expected_bar_date
from rebound_state import evaluate


def build(action, now=None, holding=False):
    now=now or datetime.now()
    s=evaluate(action,now); levels=action.get('levels') or {}
    price=float(action.get('reference_current_price') or action.get('price') or 0)
    fresh=bool(action.get('display_quote_fresh') and not action.get('display_cached'))
    daily=bool(s.get('available') and s.get('asof')==expected_bar_date(now))
    launch=s.get('launch') or {}; anchor=s.get('anchor') or {}
    v=action.get('volume_action') or {}
    stop=max(float(launch.get('protect') or anchor.get('low') or 0),float(levels.get('stop') or 0))
    broken=any('有效跌破' in str((action.get('price_states',{}).get(k) or {}).get('status','')) for k in ('add','structural','stop'))
    exit_now=s.get('exit_level',0)>=3
    blocked=exit_now or broken or action.get('label') in ('退出风险','止损','回避') or (fresh and stop>0 and price<=stop)
    stable=s.get('stage') in ('企稳确认','上升趋势确认','波段转强','反弹启动','反弹延续')
    absorption=fresh and v.get('side')=='buy' and any(k in v.get('label','') for k in ('承接改善','回踩转强','回踩守住'))
    lo=float(v.get('lower') or 0);hi=float(v.get('upper') or 0)
    absorb_here=absorption and 0<lo<=price<=hi
    pressure=float(levels.get('reduce') or 0)
    rows=[]
    def row(name,reference,status,ready=False,note='',weak_status=None):
        if not daily:status='日线待更新';ready=False
        elif not fresh:status='报价待更新｜仅作计划参考';ready=False
        elif blocked:status='暂停入场｜先处理破位风险';ready=False
        elif v.get('tone')=='down':status=weak_status or '日内偏弱｜等待承接';ready=False
        if ready and pressure and price<pressure<=max(hi,price*1.01):
            status='临近压力｜暂不升级';ready=False
        rows.append(dict(name=name,reference=reference,status=status,tone='up' if ready else 'down' if blocked else 'neutral',note=note))
    trial=float(anchor.get('low') or 0)
    trial_ref=f'{lo:.2f}～{hi:.2f}' if stable and absorb_here and not launch else f'{trial:.2f}附近' if trial else '待形成'
    row('企稳试仓',trial_ref,'已有启动｜转看后两项' if launch else '试仓观察｜已有承接' if stable and absorb_here else '等待回踩承接' if stable else '尚未企稳',
        stable and absorb_here and not launch,'企稳只是准备；只有新鲜分钟信号在参考区间内出现承接，才升级试仓观察。候选低点仅为回踩观察位置，不是直接挂单价。')
    trigger=float(launch.get('confirmed_price') or s.get('trigger_confirm') or 0)
    near=bool(trigger and trigger<=price<=trigger*1.03)
    row('启动跟随',f'{trigger:.2f}' if trigger else '待形成',
        '启动已确认｜关注入场' if launch and near else '偏离触发位｜不追高' if launch and price>trigger*1.03 else '跌回触发位｜等待收回' if launch else '等待收盘量价确认',
        bool(launch and near and s.get('exit_level',0)==0),
        '启动须完整日线突破＋量能＋MACD动能确认；距启动确认价超过3%不提示跟随，3%为位置提示参数而非收益保证。')
    base=float(launch.get('price') or 0)
    from intraday_trading import latest_slot
    from trial_signals import SLOTS5, trading
    context=action.get('rebound_minutes') or {};bars=context.get('recent_bars') or []
    stamp=latest_slot(now,SLOTS5)
    slots=[now.strftime('%Y%m%d')+x for x in SLOTS5 if now.strftime('%Y%m%d')+x<=stamp]
    minute_fresh=bool(trading(now) and context.get('stamp')==stamp and len(bars)>=3
                      and [b[0][:12] for b in bars[-3:]]==slots[-3:])
    below=bool(base and price<base)
    held=bool(minute_fresh and base and all(b[2]>=base for b in bars[-2:]))
    reclaimed=bool(minute_fresh and base and price>=base and any(b[4]<base for b in bars))
    in_zone=bool(base and base<=price<=base*1.01)
    retest=bool(launch and in_zone and held and absorb_here and v.get('confirmed')
                and any(k in v.get('label','') for k in ('回踩转强','回踩守住'))
                and lo<=base*1.01 and hi>=base and price>stop and s.get('exit_level',0)==0)
    retest_status=('尚未启动' if not launch else '原突破位失守｜暂停加仓' if below
                   else '回踩转强｜加仓观察' if retest
                   else '跌破已收回｜等待守住转强' if reclaimed
                   else '已有承接｜等待转强' if in_zone and absorb_here
                   else '守住并转强后再考虑加仓')
    row('回踩观察',f'{lo:.2f}～{hi:.2f}' if retest else f'{base:.2f}附近' if base else '待启动后形成',
        retest_status,retest,
        '原突破位是观察位置，不是到价买点。现价低于原突破位时暂停加仓，不直接判定清仓。收回后需最新连续两根5分钟收线守住，缩量回踩后突破小高点且量能响应，并位于突破位上方1%内及有效承接区间，才升级加仓观察。近期分钟低点曾跌破时显示收回提示；缺失或延迟分钟数据不能确认转强。退出仍按现有保护位规则。',
        '原突破位失守｜暂停加仓' if below else None)
    sell='清仓提醒' if exit_now and holding else '本轮结束｜暂停入场' if exit_now else '减仓观察' if holding and s.get('exit_level',0)>=1 else '回落风险｜暂缓入场' if s.get('exit_level',0)>=1 else '保护位跟踪'
    if not daily:sell='退出判断待更新'
    return dict(rows=rows,exit=sell,stop=stop,exit_tone='down' if exit_now else 'neutral',
                note='日线依据 '+str(s.get('asof','缺失'))+'；'+str(s.get('reason',''))+'；有效跌破采用现有退出确认规则。持仓仅按可卖数量及T+1执行；本计划不自动下单。',holding=holding)


def render(action, holding=False, now=None):
    p=build(action,now,holding)
    out=["<div class='swing-operation-plan' style='font-size:12px;line-height:1.6;margin-top:6px;border-top:1px solid #e2e8f0;padding-top:5px'>"]
    for r in p['rows']:
        compact=r['status'].replace('报价待更新｜仅作计划参考','报价待更新').replace('暂停入场｜先处理破位风险','破位风险｜暂停').replace('已有启动｜转看后两项','已启动，看后两项').replace('偏离触发位｜不追高','偏离｜不追高').replace('跌回触发位｜等待收回','等待收回触发位').replace('日内偏弱｜等待承接','偏弱，等承接')
        out.append(f"<div class='status-{r['tone']}' title='{escape(r['status']+'；'+r['note'],quote=True)}'><b>{r['name']}</b>：{escape(r['reference'])}｜{escape(compact)}</div>")
    stop=f"{p['stop']:.2f}" if p['stop'] else '待形成'
    out.append(f"<div class='status-{p['exit_tone']}' title='{escape(p['note'],quote=True)}'><b>{p['exit']}</b>｜保护 {stop}</div></div>")
    return ''.join(out)


STYLE="""<style>
.watch-table th:nth-child(3){width:17%!important}
.watch-table th:nth-child(4){width:25%!important}
.watch-table th:nth-child(5){width:19%!important}
.watch-table th:nth-child(4),.watch-table td:nth-child(4){text-align:left!important;padding-left:7px!important;padding-right:7px!important}
.watch-table td:nth-child(4) .swing-operation-plan,.watch-table td:nth-child(4) .operation-compact{margin-left:0!important;text-align:left!important;width:100%;box-sizing:border-box}
.watch-table .swing-operation-plan>div{white-space:nowrap;overflow-wrap:normal;word-break:normal}
@media(max-width:900px){.watch-table .swing-operation-plan>div{white-space:normal}}
</style>"""
