"""Read-only defaults fetched when a strategy trade form is opened."""
import re
from datetime import datetime, timedelta, timezone
from live_quotes import fetch_realtime_quotes


def snapshot(query):
    today = datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d')
    code = query.get('code', [''])[0]
    if not code and query.get('id'):
        import triple_volume_holdings
        import opportunity_holdings
        source = opportunity_holdings if query.get('strategy', [''])[0] == 'opportunity' else triple_volume_holdings
        code = next((x['code'] for x in source._read()['lots'] if x['id'] == query['id'][0]), '')
    quote = fetch_realtime_quotes([code]).get(code, {}) if re.fullmatch(r'\d{6}', code) else {}
    return {'date': today, 'price': quote.get('price'), 'updated_at': quote.get('updated_at', '')}


SCRIPT = """<script>
if(!window.strategyTradeDefaults){
 window.strategyTradeDefaults=true;
 const selector='form[action="/api/triple-holdings/add"],form[action="/api/triple-holdings/sell"],form[action="/api/opportunity-holdings/add"],form[action="/api/opportunity-holdings/sell"]';
 function prepare(f){
  if(!f||!f.matches(selector))return;
  const p=f.elements.price,d=f.elements.date;
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());
  const part=t=>parts.find(x=>x.type===t).value;
  d.value=part('year')+'-'+part('month')+'-'+part('day');d.max=d.value;
  p.value='';p.dispatchEvent(new Event('input',{bubbles:true}));
  let note=f.querySelector('[data-default-note]');
  if(!note){note=document.createElement('small');note.dataset.defaultNote='';p.parentElement.append(note);}
  note.textContent='正在获取最新报价…';
  const token={};f._quoteRequest=token;
  let edited=false;p.addEventListener('input',()=>{edited=true;},{once:true});
  const q=new URLSearchParams({code:f.elements.code?.value||'',id:f.elements.id?.value||'',strategy:f.action.includes('opportunity')?'opportunity':'triple'});
  fetch('/api/trade-form-defaults?'+q,{cache:'no-store',signal:AbortSignal.timeout(12000)}).then(r=>{if(!r.ok)throw Error();return r.json();}).then(data=>{
   if(f._quoteRequest!==token)return;
   if(!edited&&Number(data.price)>0){p.value=data.price;p.dispatchEvent(new Event('input',{bubbles:true}));}
   note.textContent=Number(data.price)>0?'报价时间：'+(data.updated_at||'未知')+'；可按实际成交修改':'报价暂不可用，请填写实际成交价';
  }).catch(()=>{if(f._quoteRequest===token)note.textContent='报价获取失败，请填写实际成交价';});
 }
 document.addEventListener('click',e=>{
  const button=e.target.closest('.tv-add button');
  if(button&&!button.closest('dialog'))prepare(button.closest('.tv-add').querySelector('form'));
 },true);
 document.addEventListener('toggle',e=>{
  if(e.target.tagName==='DETAILS'&&e.target.open)prepare(Array.from(e.target.children).find(x=>x.tagName==='FORM'));
 },true);
}
</script>"""
