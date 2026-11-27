"""Local main-board name search, no network request per keystroke."""
import json
import re
from pathlib import Path
PATH=Path(__file__).resolve().parent/'data/main_board_universe_cache.json'
def normalized(value):return ''.join(str(value).split()).casefold()
def search(query, limit=12):
    q=normalized(query)
    if not q:return []
    try:rows=json.loads(PATH.read_text(encoding='utf-8-sig'))
    except (OSError,ValueError):return []
    matches={}
    for r in rows:
        code=str(r.get('code',''));name=str(r.get('name',''))
        if not re.fullmatch(r'(?:60[0135]|00[0123])\d{3}',code):continue
        if q in normalized(name) or code.startswith(q):matches[code]={'code':code,'name':name}
    return sorted(matches.values(),key=lambda r:(normalized(r['name'])!=q,r['code']!=q,not normalized(r['name']).startswith(q),r['code']))[:limit]
def resolve(name):
    rows=[r for r in search(name,10000) if normalized(r['name'])==normalized(name)]
    if len(rows)!=1:raise ValueError('请输入完整股票名称，或从匹配结果中选择股票；未收录的股票可按代码添加')
    return rows[0]

SCRIPT=r'''<script>
(()=>{
const code=document.getElementById('add-code'),name=document.getElementById('add-name'),status=document.getElementById('name-status');if(!code||!name)return;
let timer,sequence=0,items=[];
const panel=document.createElement('div');panel.className='stock-name-results';panel.hidden=true;panel.setAttribute('aria-label','匹配股票');name.parentNode.insertBefore(panel,name.nextSibling);
name.autocomplete='off';name.setAttribute('aria-controls','stock-name-results');panel.id='stock-name-results';status.setAttribute('aria-live','polite');
function hide(){panel.hidden=true;panel.replaceChildren()}
function choose(item){clearTimeout(timer);sequence++;code.value=item.code;name.value=item.name;name.setCustomValidity('');hide();status.textContent='已选择：'+item.name+'（'+item.code+'）';}
name.addEventListener('input',()=>{clearTimeout(timer);const seq=++sequence;code.value='';name.setCustomValidity('');hide();items=[];const q=name.value.trim();if(!q){status.textContent='';return;}status.textContent='搜索中…';timer=setTimeout(async()=>{try{const response=await fetch('/api/stock-search?q='+encodeURIComponent(q));if(!response.ok)throw Error();const data=await response.json();if(seq!==sequence)return;items=data.items||[];panel.replaceChildren();for(const item of items){const b=document.createElement('button');b.type='button';b.textContent=item.name+'（'+item.code+'）'+(item.exists?' · 已在自选':'');b.onclick=()=>choose(item);panel.append(b);}panel.hidden=!items.length;const exact=items.filter(i=>i.name.replace(/\s/g,'')===q.replace(/\s/g,''));if(exact.length===1){code.value=exact[0].code;status.textContent='已识别：'+exact[0].name+'（'+exact[0].code+'）'+(exact[0].exists?' · 已在自选':'');}else status.textContent=items.length?'请选择对应股票':'未找到主板股票，可改用代码添加';}catch(e){if(seq===sequence)status.textContent='名称搜索暂不可用，可改用代码添加';}},200);});
window.lookupName=function(value){clearTimeout(timer);clearTimeout(window.lookupTimer);const seq=++sequence;hide();name.value='';name.setCustomValidity('');const q=value.trim();if(!/^\d{6}$/.test(q)){status.textContent='';return;}status.textContent='查询中…';timer=setTimeout(async()=>{try{const response=await fetch('/api/lookup?code='+encodeURIComponent(q));if(!response.ok)throw Error();const data=await response.json();if(seq!==sequence||code.value!==q)return;if(data.name)name.value=data.name;status.textContent=data.name?'已识别：'+data.name+(data.exists?' · 已在自选':''):'未找到名称，可手动填写';}catch(e){if(seq===sequence)status.textContent='查询失败，可手动填写';}},200);};
name.form.addEventListener('submit',e=>{if(!code.value.trim()&&!name.value.trim()){e.preventDefault();status.textContent='请输入股票代码或完整名称';name.focus();}else if(!code.value.trim()&&items.length&&!items.some(i=>i.name.replace(/\s/g,'')===name.value.replace(/\s/g,''))){e.preventDefault();status.textContent='请先从匹配结果中选择股票';name.focus();}});
document.addEventListener('click',e=>{if(e.target!==name&&!panel.contains(e.target))hide()});name.addEventListener('keydown',e=>{if(e.key==='Escape')hide();if(e.key==='ArrowDown'&&!panel.hidden){e.preventDefault();panel.querySelector('button')?.focus();}});
})();
</script><style>.add-form{position:relative;flex-wrap:wrap}.stock-name-results{flex:0 0 100%;order:10;display:flex;flex-wrap:wrap;gap:5px;padding:8px;background:#f8fafc;border:1px solid #cbd5e1;border-radius:6px}.stock-name-results[hidden]{display:none}.stock-name-results button{background:white;color:#334155;border:1px solid #cbd5e1;border-radius:5px;padding:6px 10px;text-align:left}.stock-name-results button:hover,.stock-name-results button:focus{background:#eff6ff;border-color:#3b82f6}</style>'''
