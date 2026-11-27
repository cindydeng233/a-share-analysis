"""Graphical market warning view; consumes background snapshots only."""
import json

CSS = '\n#market-warning{--bg:light-dark(#fff,#172237);--fg:light-dark(#152b47,#e5edf9);--sub:light-dark(#63758c,#adbed4);--line:light-dark(#e0e7f0,#394c64);--soft:light-dark(#f5f8fc,#202e44);--red:light-dark(#d62b42,#ff8593);--green:light-dark(#16854b,#6bdaa0);--yellow:light-dark(#ac7108,#f2c465);font:14px/1.5 system-ui;color:var(--fg);padding:8px}\n#market-warning *{box-sizing:border-box}#market-warning .window{background:var(--bg);border-radius:16px;border:1px solid var(--line);padding:22px}#market-warning h2{font-size:22px;margin:0;font-weight:650}#market-warning .sub{color:var(--sub);font-size:12px}#market-warning .controls{display:flex;gap:6px;flex-wrap:wrap;margin:16px 0}#market-warning button{font:inherit;font-size:13px;background:var(--bg);color:var(--fg);border:1px solid var(--line);border-radius:7px;padding:8px 12px}#market-warning button[aria-pressed=true]{background:var(--fg);color:var(--bg)}#market-warning .hero{display:flex;align-items:center;gap:16px;background:var(--soft);padding:18px;border-radius:12px;border-left:5px solid var(--signal)}#market-warning .hero strong{font-size:25px;color:var(--signal);display:block}#market-warning .dots{display:flex;gap:6px;margin:10px 0 4px}#market-warning .dots i{height:7px;width:30px;border-radius:4px;background:var(--line)}#market-warning .dots i.on{background:var(--signal)}#market-warning .evidence{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:18px 0}#market-warning .e{min-width:0;border-bottom:2px solid var(--line);padding:0 0 12px}#market-warning .e b{display:block;font-size:16px;margin:7px 0;color:var(--tone)}#market-warning .track{height:8px;display:flex;border-radius:4px;overflow:hidden;margin:8px 0;background:var(--line)}#market-warning .track span{height:100%}#market-warning .flow{display:grid;grid-template-columns:1fr 1fr;gap:14px}#market-warning .period{background:var(--soft);border-radius:10px;padding:14px;min-width:0}#market-warning .value{font-size:24px;font-weight:650;color:var(--tone);font-variant-numeric:tabular-nums}#market-warning .chart{height:112px;width:100%}#market-warning .chart svg{display:block;width:100%;height:112px}#market-warning .chart text{font:11px system-ui;fill:var(--sub)}#market-warning .strip{display:flex;gap:3px;margin:9px 0 5px}#market-warning .strip span{flex:1;height:9px;border-radius:2px;min-width:0}#market-warning .foot{display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px;margin-top:16px;border-top:1px solid var(--line);padding-top:12px}#market-warning details{margin-top:12px;font-size:12px;color:var(--sub)}#market-warning summary{color:var(--fg)}#market-warning .next{margin-top:14px;font-size:13px}#market-warning .legend{margin-top:8px;font-size:12px;color:var(--sub)}@media(max-width:560px){#market-warning .window{padding:14px}#market-warning .flow{grid-template-columns:1fr}#market-warning .evidence{grid-template-columns:1fr}#market-warning .hero strong{font-size:22px}}\n\n#market-warning{padding:0}#market-warning .window{border:0;padding:0}#market-warning .history{margin-top:12px;font-size:12px}#market-warning .missing{height:112px;display:flex;align-items:center;color:var(--sub)}'

CSS += '''
#market-warning .hero>div:first-child{flex:1;min-width:0}
#market-warning .hero .mw-sentiment{flex:1.3;min-width:0;margin:0;padding:0 0 0 22px;border:0;border-left:1px solid var(--line);border-radius:0;box-shadow:none;background:transparent}
#market-warning .mw-sentiment h2{font-size:18px;margin:0 0 8px}
#market-warning .mw-sentiment .sentiment{gap:16px;align-items:center}
#market-warning .mw-sentiment .sentiment-score{font-size:30px;flex-shrink:0}
#market-warning .mw-sentiment strong{display:inline;font-size:inherit;color:inherit}
#market-warning .mw-sentiment .sentiment-main{min-width:0;font-size:12px}
#market-warning .mw-sentiment .meter{width:100%;max-width:260px;margin:5px 0}
#market-warning .mw-sentiment .sentiment-label{font-size:16px}
@media(max-width:1000px){#market-warning .hero{flex-wrap:wrap}#market-warning .hero .mw-sentiment{flex-basis:100%;padding:12px 0 0;border-left:0;border-top:1px solid var(--line)}}
'''

SHELL = r"""
<div id='theme-sectors' class='card section-anchor'><section id='market-warning'>
<div class='window'><h2>市场风险与启动预警</h2><div id='mw-asof' class='sub'></div>
<div id='mw-status' aria-live='polite'></div>
<div class='flow'><section class='period' id='mw-seven'></section><section class='period' id='mw-twenty'></section></div>
<div class='legend'>曲线：窗口内累计主力净流向（亿元）　色带：每日方向，红＝流入、绿＝流出</div>
<div id='mw-next' class='next'></div><div id='mw-events' class='history'></div>
<div id='mw-source' class='foot sub'></div>
<details><summary>预警依据与数据说明</summary><p>资金方向：近3日至少2日同向，且3日平均净额绝对值至少为前20日平均绝对净额的0.8倍。市场涨跌分布：上涨或下跌占比达到65%。指数确认：上证、深证各连续2个已收盘日站上此前20日最高价，或跌破最低价；不是15分钟确认。参数为初版规则，尚未经收益回测验证。</p><p>早期观察：近3日至少2日流入且合计为正，上涨占比达到60%，显示市场修复；两指数同时站上向上5日线且较前收上涨，升级反弹启动观察。65%上涨占比和资金强度门槛仍用于强确认，指数关键位失守优先提示风险。三项强条件同向给出共振提示，两项同向给出观察。盘中涨跌分布与已收盘资金、指数背景组合，只显示盘中观察；收盘数据齐全后才确认。7日、20日窗口必须交易日齐全；缺失、过期或覆盖不完整时暂停确认。3/3表示证据同向数量，不是涨跌概率。</p><p>主力净流向来自成交订单分类统计，不等于市场真实新增或撤离资金。相同状态不重复记入提醒；当前仅页面提示，不发送外部消息。</p></details>
</div></section></div>
"""
SCRIPT = r"""
<script>
(()=>{const root=document.getElementById('market-warning');if(!root)return;
let state=__STATE__;
let sentimentPanel=null;
function placeSentiment(){
 const hero=root.querySelector('.hero');
 sentimentPanel=sentimentPanel||document.getElementById('market-sentiment');
 if(!hero||!sentimentPanel)return;
 sentimentPanel.classList.remove('card');
 sentimentPanel.classList.add('mw-sentiment');
 hero.appendChild(sentimentPanel);
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',placeSentiment,{once:true});

const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=v=>(v>0?'+':'')+v.toLocaleString('zh-CN',{maximumFractionDigits:1});
const sign=v=>v>0?'red':v<0?'green':'yellow';
function plot(el,rows){const a=rows.map(r=>r.net),w=Math.max(210,el.clientWidth||280),h=112,L=48,R=8,T=13,B=22;let t=0;const c=[0,...a.map(v=>t+=v)];const lo=Math.min(...c,0),hi=Math.max(...c,0),span=hi-lo||1;const y=v=>T+(hi-v)/span*(h-T-B),x=i=>L+i/(c.length-1)*(w-L-R);const path=c.map((v,i)=>(i?'L':'M')+x(i).toFixed(1)+','+y(v).toFixed(1)).join(' ');el.innerHTML=`<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="累计净流向，终点${fmt(t)}亿元"><line x1="${L}" x2="${w-R}" y1="${y(0)}" y2="${y(0)}" stroke="var(--line)"/><text x="${L-4}" y="${y(hi)+4}" text-anchor="end">${Math.round(hi)}</text>${lo!==hi?`<text x="${L-4}" y="${y(lo)+4}" text-anchor="end">${Math.round(lo)}</text>`:''}<path d="${path}" fill="none" stroke="var(--${sign(t)})" stroke-width="2.5"/><circle cx="${x(c.length-1)}" cy="${y(t)}" r="3" fill="var(--${sign(t)})"/><text x="${L}" y="${h-3}">${esc(rows[0].date)}</text><text x="${w-R}" y="${h-3}" text-anchor="end">${esc(rows.at(-1).date)}</text></svg>`;}
function period(id,v){const el=root.querySelector(id);el.innerHTML=`<div>近${v.days}个交易日 · 累计净流向</div><div class="value" style="--tone:var(--${v.ready?sign(v.net):'yellow'})">${v.ready?fmt(v.net)+' 亿':'数据待补齐'}</div><div class="chart"></div><div class="strip"></div><div class="sub">${v.ready?`${v.up}日流入 / ${v.down}日流出${v.flat?' / '+v.flat+'日持平':''}`:`有效数据 ${v.coverage}/${v.days} 日，暂停累计判断`}</div>`;if(v.ready){plot(el.querySelector('.chart'),v.rows);el.querySelector('.strip').innerHTML=v.rows.map(r=>`<span title="${esc(r.date)}：${fmt(r.net)}亿元" style="background:var(--${sign(r.net)})"></span>`).join('');}else el.querySelector('.chart').innerHTML='<div class="missing">历史数据不足，不绘制估算曲线</div>';}
function draw(){const s=state,b=s.breadth,m=s.money,i=s.index;const up=b.ready?100*b.up/b.total:0,down=b.ready?100*b.down/b.total:0;const tone=s.tone;root.querySelector('#mw-asof').textContent=`沪深A股 · 资金/指数截至 ${s.asof} · ${s.display_mode==='saved_close'?'最近完整收盘':s.confirmed?'收盘确认':s.display_mode==='closing_pending'?'收盘同步中':s.ready?'盘中观察':'数据待确认'}`;
root.querySelector('#mw-status').innerHTML=`<div class="hero" style="--signal:var(--${tone})"><div><strong>${esc(s.title)}</strong><div>${s.ready?[m.label,b.label||(b.sign===1?'上涨扩散':b.sign===-1?'下跌扩散':'涨跌分歧'),i.label].map(esc).join(' · '):esc(s.display_note||'部分证据缺失或过期，暂停风险与启动确认')}</div><div class="dots">${[1,2,3].map(n=>`<i class="${s.ready&&n<=s.count?'on':''}"></i>`).join('')}</div><div class="sub">${s.ready?'积极改善 '+(s.improving??0)+'/3 · 强确认同向 '+s.count+'/3 · 非涨跌概率':'资金 '+(m.ready?'已齐':'待更新')+' / 个股分布 '+(b.ready?'已齐':'待更新')+' / 指数 '+(i.ready?'已齐':'待更新')}</div></div></div><div class="evidence"><div class="e" style="--tone:var(--${sign(m.direction??m.sign)})"><span class="sub">01 / 资金变化</span><b>${esc(m.label)}</b><span class="sub">${esc(m.note)}</span></div><div class="e" style="--tone:var(--${sign(b.direction??b.sign)})"><span class="sub">02 / 个股涨跌分布</span><b>${b.ready?`上涨 ${up.toFixed(0)}% · 下跌 ${down.toFixed(0)}%`:'涨跌分布待更新'}</b>${b.ready?`<div class="track" role="img" aria-label="上涨${up.toFixed(1)}%，下跌${down.toFixed(1)}%"><span style="width:${up}%;background:var(--red)"></span><span style="width:${100-up-down}%"></span><span style="width:${down}%;background:var(--green)"></span></div>`:''}<span class="sub">${esc(b.stamp||'尚未获取')} · ${b.ready?b.total+'只':'暂停确认'}</span></div><div class="e" style="--tone:var(--${sign(i.sign)})"><span class="sub">03 / 指数关键位置</span><b>${esc(i.label)}</b><span class="sub">${esc(i.note)}</span></div></div>`;
if(s.ready&&s.windows[1].ready&&s.windows[1].net<0){root.querySelector('#mw-status .hero .sub').textContent+=' · 20日累计仍流出，中期修复未完成';}period('#mw-seven',s.windows[0]);period('#mw-twenty',s.windows[1]);root.querySelector('#mw-next').textContent=s.display_mode==='saved_close'?s.display_note:!s.ready?(s.display_note||'后台自动重试，已有完整窗口保留展示。'):s.tone==='green'?'解除观察：卖压收敛、上涨家数回升、指数收回整理区。':s.tone==='red'?'失效观察：资金转弱、上涨扩散消失、指数跌回整理区。':'加强条件：资金与涨跌分布同向，指数关键位置得到确认。';root.querySelector('#mw-events').innerHTML='<b>最近状态变化</b>'+s.events.slice(0,3).map(e=>`<div>${esc(e.time)}　<span style="color:var(--${['red','green','yellow'].includes(e.tone)?e.tone:'yellow'})">${esc(e.label)}</span></div>`).join('');root.querySelector('#mw-source').textContent=s.source+'；最近尝试 '+(s.last_attempt||'正在准备')+(s.errors.length?'；'+s.errors.join(' / '):'');}
const drawOriginal=draw;draw=function(){drawOriginal();placeSentiment();};
draw();new ResizeObserver(()=>{for(const [id,n] of [['#mw-seven',0],['#mw-twenty',1]])if(state.windows[n].ready)plot(root.querySelector(id+' .chart'),state.windows[n].rows);}).observe(root);
setInterval(async()=>{try{const r=await fetch('/api/market-warning');if(!r.ok)return;state=await r.json();draw();}catch(e){}},60000);
})();
</script>
"""

def render(state):
    payload=json.dumps(state,ensure_ascii=False).replace('<','\\u003c')
    return '<style>'+CSS+'</style>'+SHELL+SCRIPT.replace('__STATE__',payload)
