"""Compact, self-refreshing 233 UI; DOM APIs keep provider strings inert."""
def section():
    return r'''<section id="core-233" class="card section-anchor core233">
<style>
.core233{font-size:14px;color:#334155}.core233 h2{display:flex;align-items:center;gap:12px}.core233 .c233-tag{font-size:12px;font-weight:500;color:#64748b;border:1px solid #cbd5e1;border-radius:12px;padding:2px 9px}.core233 .c233-meta{color:#64748b;font-size:13px;line-height:1.8}.core233 .c233-toolbar{display:flex;justify-content:space-between;align-items:center;gap:12px;margin:15px 0 10px}.core233 button{font-family:inherit;cursor:pointer}.core233 .c233-more{background:white;color:#475569;border:1px solid #cbd5e1;padding:5px 12px;border-radius:6px}.core233 .c233-cards{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:8px}.core233 .c233-sector{display:flex;flex-direction:column;text-align:left;gap:5px;background:#f8fafc;border:1px solid #e2e8f0;padding:11px;border-radius:9px;color:#334155;font-size:14px;min-width:0}.core233 .c233-sector[aria-pressed=true]{border-color:#475569;box-shadow:inset 0 0 0 1px #475569;background:#f1f5f9}.core233 .c233-sector:focus-visible{outline:3px solid #94a3b8;outline-offset:2px}.core233 .c233-sector small{font-size:12px}.core233 .c233-up{color:#dc2626}.core233 .c233-down{color:#15803d}.core233 .c233-wait{color:#b58900}.core233 .c233-muted{color:#64748b}.core233 .c233-summary{padding:12px 0;line-height:1.8}.core233 .c233-scroll{overflow-x:auto}.core233 table{width:100%;min-width:720px;table-layout:fixed;border-collapse:collapse;font-size:14px}.core233 th,.core233 td{text-align:left!important;vertical-align:top;padding:7px 10px;border-bottom:1px solid #e2e8f0;line-height:1.7}.core233 th{background:#f8fafc;color:#64748b;font-size:13px}.core233 th:nth-child(1){width:29%}.core233 th:nth-child(2){width:24%}.core233 th:nth-child(3){width:21%}.core233 th:nth-child(4){width:26%}.core233 .c233-prices{font-size:13px;white-space:nowrap}.core233 details{margin-top:5px}.core233 summary{cursor:pointer;color:#64748b;font-size:12px}.core233 .c233-evidence{font-size:12px;line-height:1.8;color:#64748b;white-space:normal}.core233 .c233-checks{display:flex;flex-wrap:wrap;gap:8px 18px;padding:10px 0;font-size:12px;border-top:1px solid #e2e8f0}.core233 .c233-empty{padding:24px;text-align:center;color:#64748b;border:1px dashed #cbd5e1;border-radius:8px}.core233 .c233-error{color:#b58900}.core233 .c233-price-line{white-space:nowrap}.core233 .c233-foot{margin-top:12px;font-size:12px;color:#64748b;line-height:1.7}@media(max-width:1100px){.core233 .c233-cards{grid-template-columns:repeat(3,minmax(0,1fr))}}@media(max-width:600px){.core233 .c233-cards{grid-template-columns:repeat(2,minmax(0,1fr))}}
/* Compact desktop layout: keep the default six sectors and three rows together. */
.core233.card{padding:14px 18px}.core233 h2{margin:0 0 4px;font-size:20px;line-height:1.4;flex-wrap:wrap;gap:6px 12px}.core233 .c233-motto{font-size:13px;font-weight:400;color:#64748b;white-space:nowrap}.core233 .c233-meta{line-height:1.5}.core233 .c233-toolbar{margin:7px 0 5px}.core233 .c233-more{padding:3px 10px}.core233 .c233-sector{display:grid;grid-template-columns:1fr auto;gap:2px 6px;padding:6px 10px;line-height:1.4}.core233 .c233-sector strong{grid-column:1/-1}.core233 .c233-sector small{align-self:center}.core233 .c233-summary{padding:7px 0;line-height:1.5}.core233 th,.core233 td{padding:5px 10px;line-height:1.4}.core233 th{padding-top:5px;padding-bottom:5px}.core233 .c233-prices{line-height:1.4}.core233 .c233-checks{gap:3px 14px;padding:6px 0}.core233 details{margin-top:2px}.core233 .c233-foot{margin-top:5px;line-height:1.5}.core233 .c233-stock-name{cursor:help;text-decoration:underline dotted #94a3b8;text-underline-offset:4px}.core233 .c233-stock-name:focus-visible{outline:2px solid #94a3b8;outline-offset:3px}
.core233 th:nth-child(1){width:17%}.core233 th:nth-child(2){width:21%}.core233 th:nth-child(3){width:27%}.core233 th:nth-child(4){width:25%}.core233 th:nth-child(5){width:10%}.core233 .c233-price-line{white-space:normal}.core233 .c233-stock-name{color:#285a9c;background:transparent;border:0;padding:0;text-align:left;font-size:14px;font-weight:700}.core233 td:last-child{font-variant-numeric:tabular-nums}
</style>
<h2>233核心选股 · 涨停回踩 <span class="c233-tag">初版 · 仅沪深主板</span><span class="c233-motto">先确认板块与核心，再寻找二次启动</span></h2>
<div id="c233-clock" class="c233-meta" aria-live="polite">正在读取233检查状态…</div>
<div class="c233-toolbar"><strong>重点方向</strong><button id="c233-more" class="c233-more" type="button" aria-expanded="false">全部板块</button></div>
<div id="c233-cards" class="c233-cards" aria-label="选择板块"></div>
<div id="c233-summary" class="c233-summary"></div>
<div id="c233-table" class="c233-scroll"></div>
<div id="c233-checks" class="c233-checks"></div>
<details><summary>筛选规则与数据口径</summary><div class="c233-evidence">盘前筛选：仅沪深主板A股，排除创业板、科创板和北交所；至少120根有效日线；近60日至少2次上涨≥7%（股性代理，不冒充历史涨停次数）；近20日阳线平均实体至少为阴线1.2倍，且至少5根阳线、2根阴线；20日日均成交额≥5000万元、20日涨幅为正。按股性、量价、成交活跃度综合排序，每板块最多3只。辨识度使用成交活跃度代理，尚未接入历史龙头、人气榜或因果带动性认证。<br>板块确认：涨幅≥0.8%，上涨家数≥60%，同时间成交活跃度（估算）较过去3个共同交易日≥1.1倍，并有连续有效观察。历史5分钟线自动回补；今天与历史都使用每根OHLC均价×成交量，统一到已完成5分钟时段；共同样本数量及成交额权重覆盖均需≥80%；不是主力净流入判断。核心条件：站上5日线、涨幅强于板块至少1个百分点、15分钟动能增强。买点：已完成15分钟阳线放量≥1.2倍、有效突破、未超参考上沿、上方空间至少为失效距离1.5倍。参数为初版规则，尚未经收益回测验证。<br>涨停回踩：核验历史涨停池，首板/二板、排除一字板、炸板≤1次、换手10%～20%、涨停量≥前5日均量1.5倍、突破前20日平台；低位采用涨停前20日涨幅≤30%的初版代理。回踩2～5个已完成交易日，末期量≤涨停日50%，守住10日线或涨停实体半位及涨停开盘失效价。5分钟承接仅为买入观察；15分钟阳线放量≥1.2倍突破整理高点，叠加233板块核心确认后才评估二次启动。原压力已突破时显示空间待评估，仅观察不升级买入。形态优先展示，每板块最多3只，不满足时保留233常规候选；涨停记录缺失不冒充已确认。<br>9:25后记录竞价方向；10:30检查分歧；13:00开盘后约1分钟观察；14:30检查尾盘。数据延迟会显示待确认，服务停机错过的时点不补写结论。板块为行业与概念混合口径，成分来自数据源；历史覆盖不足时不补足名额。</div><div id="c233-foot" class="c233-foot"></div></details>
<script>
(()=>{
 const root=document.getElementById('core-233');if(!root)return;
 const $=id=>document.getElementById(id);let data=null,expanded=false,detailCode='',selected='';
 try{selected=localStorage.getItem('quant233-sector')||'';expanded=localStorage.getItem('quant233-expanded')==='1'}catch(e){}
 const node=(tag,text,cls)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e};
 const line=(parent,text,cls)=>{const e=node('div',text,cls);parent.append(e);return e};
 const money=v=>Number(v)>0?Number(v).toFixed(2):'待形成';
 const tone=s=>/转弱|失效|下降/.test(s)?'c233-down':/方向确认|核心条件满足|买点确认|二次启动确认|买入|有效突破/.test(s)?'c233-up':'c233-wait';
 function draw(){
  if(!data)return;
  const sectors=[...(data.sectors||[])].sort((a,b)=>Number(b.confirmed||false)-Number(a.confirmed||false)||(Number(b.change)||0)-(Number(a.change)||0));
  if(!sectors.some(s=>s.name===selected))selected=(sectors[0]||{}).name||'';
  const current=sectors.find(s=>s.name===selected)||{};
  $('c233-clock').textContent=`当前阶段：${data.phase||'等待数据'} ｜ 策略检查：${(data.updated_at||'首次加载中').replace('T',' ')} ｜ 下一重点检查：${data.next_check||'—'}${data.display_cached?' ｜ 历史结果，仅供复盘':data.stale?' ｜ 数据待更新':''}`;
  let visible=expanded?sectors:sectors.slice(0,6);if(!expanded&&!visible.some(s=>s.name===selected)){visible=visible.slice(0,5);visible.push(current)}
  const cards=$('c233-cards');cards.replaceChildren();
  for(const s of visible){const button=node('button',undefined,'c233-sector');button.type='button';button.setAttribute('aria-pressed',String(s.name===selected));button.title=s.note||s.source||s.name;button.append(node('strong',s.name));button.append(node('span',s.change===undefined?'—':`${s.change>=0?'+':''}${Number(s.change).toFixed(2)}%`,s.change>0?'c233-up':s.change<0?'c233-down':'c233-wait'));button.append(node('small',s.status||'待确认',tone(s.status||'')));button.onclick=()=>{selected=s.name;try{localStorage.setItem('quant233-sector',selected)}catch(e){}draw()};cards.append(button)}
  $('c233-more').textContent=expanded?'收起板块':'全部板块（20）';$('c233-more').setAttribute('aria-expanded',String(expanded));
  const summary=$('c233-summary');summary.replaceChildren();line(summary,`${selected} ｜ ${current.status||'待确认'} ｜ 上涨占比 ${current.breadth===undefined?'—':current.breadth+'%'} ｜ 成交活跃度（估算） ${current.volume_ratio!=null?current.volume_ratio+'倍':'回补中'}`,tone(current.status||''));
  line(summary,`行情：${(current.quote_at||'待更新').replace('T',' ')} ｜ 有效日线覆盖 ${current.covered||0}/${current.eligible||0} 只 ｜ 符合盘前条件 ${current.pool_count||0} 只`,'c233-meta');
  line(summary,(current.note?current.note+'；':'')+(current.reason||current.error||'等待首次扫描'),'c233-meta');
  if(current.activity){const a=current.activity;line(summary,`对照截止：${a.slot||'等待收线'} ｜ 历史日期：${(a.days||[]).join('、')||'回补中'} ｜ 同口径覆盖：${a.covered||0}/${a.total||0}只（${a.coverage||0}%）`,'c233-meta')}
  if(current.checks)line(summary,Object.entries(current.checks).map(([k,v])=>k+'：'+(v?'已达标':'待满足')).join(' ｜ '),'c233-meta');
  const host=$('c233-table');host.replaceChildren();
  if(!(current.picks||[]).length){host.append(node('div',current.eligible?'当前没有满足筛选条件且日线有效的候选，不凑满名额。':'板块数据待接入或更新，暂不展示候选。','c233-empty'))}
  else{
   const table=node('table'),head=node('thead'),hr=node('tr');['核心股票','入场形态 / 确认','当日操作','参考价格','现价'].forEach(t=>hr.append(node('th',t)));head.append(hr);table.append(head);const body=node('tbody');
   for(const p of current.picks){const row=node('tr'),stock=node('td'),confirm=node('td'),action=node('td'),prices=node('td',undefined,'c233-prices'),last=node('td');
    const shape=p.pullback||{};
    const stockName=node('button',p.name,'c233-stock-name c233-more');stockName.type='button';stockName.setAttribute('aria-expanded',String(detailCode===p.code));stockName.onclick=()=>{detailCode=detailCode===p.code?'':p.code;draw()};stockName.title='点击查看筛选与确认依据';stock.append(stockName);line(stock,p.code+' · 核心候选','c233-muted');
    line(confirm,p.entry_shape||'233常规突破','c233-wait');
    if(shape.anchor_date)line(confirm,`${shape.limit_days===2?'二板':'首板'}后${shape.days}日 · ${shape.anchor_date}`,'c233-meta');
    line(confirm,'核心：'+(p.core_status||'待确认'),tone(p.core_status||''));
    const act=line(action,p.action,tone(p.action));act.title=p.reason;
    line(action,p.buy_status||'待确认',tone(p.buy_status||''));
    const priced=['买入','买入观察'].includes(p.action)&&Number(p.buy_min)>0&&Number(p.buy_max)>=Number(p.buy_min);
    line(action,priced?`买入参考：${money(p.buy_min)}～${money(p.buy_max)}`:(p.reason||'等待条件共振'),'c233-price-line '+(priced?'c233-up':tone(p.action)));
    line(last,money(p.price));line(last,p.change!=null?`${p.change>=0?'+':''}${Number(p.change).toFixed(2)}%`:'—',Number(p.change)>=0?'c233-up':'c233-down');
    for(const [label,key] of [['支撑','support'],['压力','pressure'],['突破','breakout'],['失效','stop']]){const down=key==='support'||key==='stop';const hit=Number(p[key])>0&&Number(p.price)>0&&(down?p.price<=p[key]:p.price>=p[key]);line(prices,`${label} ${money(p[key])}${key==='breakout'&&p.breakout_status?'（'+p.breakout_status+'）':''}`,hit?(down?'c233-down':'c233-up'):'')}
    [stock,confirm,action,prices,last].forEach(c=>row.append(c));body.append(row);
    if(detailCode===p.code){const dr=node('tr'),cell=node('td');cell.colSpan=5;cell.className='c233-evidence';line(cell,p.name+' · 筛选与确认依据');line(cell,p.evidence||'基础筛选依据待更新');line(cell,'板块：'+(current.reason||'待确认')+'；核心：'+(p.core_status||'待确认')+'；买点：'+(p.reason||'待确认'));
     if(shape.anchor_date)line(cell,`涨停日 ${shape.anchor_date}；换手 ${shape.turnover}%；炸板 ${shape.break_times}次；涨停量/前5日均量 ${shape.volume_multiple}倍；回调末期量/涨停量 ${shape.shrink_pct==null?'待形成':shape.shrink_pct+'%'}；10日线 ${money(shape.ma10)}；涨停实体半位 ${money(shape.midpoint)}`);
     for(const [k,v] of Object.entries(shape.checks||{}))line(cell,(v?'✓ ':'○ ')+k,v?'c233-up':'c233-wait');line(cell,shape.reason||'涨停回踩条件未形成');line(cell,'日线截至 '+p.bar_date+'；报价 '+(p.quote_at||'待更新')+'；确认K线 '+(p.signal_at||'待确认'));dr.append(cell);body.append(dr)}
   }table.append(body);host.append(table);
  }
  const checks=$('c233-checks');checks.replaceChildren();for(const c of Object.values(data.checkpoints||{})){const e=node('span',`${c.label} ${c.title} · ${c.status}`,c.status==='已检查'?'c233-muted':'c233-wait');e.title=c.checked_at?`实际检查：${c.checked_at}；${(c.directions||[]).map(s=>s.name+'：'+s.status).join('；')}`:c.reason||'';checks.append(e)}
  $('c233-foot').textContent=(data.error?data.error+' ｜ ':'')+(data.source||'数据首次加载中')+'。'+(data.scope||'')+'。后台目标每分钟更新，取数延迟时顺延，需服务持续运行；收盘展示为复盘候选，不是即时买入提示。';
 }
 $('c233-more').onclick=()=>{expanded=!expanded;try{localStorage.setItem('quant233-expanded',expanded?'1':'0')}catch(e){}draw()};
 async function update(){try{const response=await fetch('/api/233',{cache:'no-store'});if(!response.ok)throw Error();data=await response.json();draw()}catch(e){$('c233-clock').textContent='233更新暂不可用，等待重试';if(data){data.stale=true;for(const s of data.sectors||[]){s.confirmed=false;s.status='待确认';for(const p of s.picks||[])Object.assign(p,{action:'观察',core_status:'待确认',buy_status:'待确认',reason:'更新失败，等待新数据',breakout_status:'',buy_min:0,buy_max:0})}draw();$('c233-clock').textContent+=' ｜ 连接暂不可用'}}}
 update();setInterval(update,15000);
})();
</script></section>'''
