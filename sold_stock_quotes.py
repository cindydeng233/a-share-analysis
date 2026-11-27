"""Latest quotes for recorded historical sales, independent of trading decisions."""
import json,threading,time
from pathlib import Path
from live_quotes import fetch_realtime_quotes
FILE=Path(__file__).resolve().parent/'data'/'sold_stock_quotes.json'
_lock=threading.Lock()
_busy=False
_last=0

def read():
    try:return json.loads(FILE.read_text(encoding='utf8'))
    except (ValueError,OSError):return {}

def snapshot():
    global _busy,_last
    with _lock:
        if not _busy and time.time()-_last>=60:
            _busy=True;_last=time.time()
            def work():
                global _busy
                try:
                    codes=set()
                    for name in ('triple_volume_holdings.json','opportunity_holdings.json'):
                        try:
                            data=json.loads((FILE.parent/name).read_text(encoding='utf8'))
                            codes.update(p['code'] for p in data['lots'] if p.get('sales'))
                        except (ValueError,OSError):pass
                    fresh=fetch_realtime_quotes(sorted(codes))
                    saved=read()
                    for code,q in fresh.items():
                        if q.get('updated_at') and q.get('price',0)>0:saved[code]=q
                    tmp=FILE.with_suffix('.tmp');tmp.write_text(json.dumps(saved,ensure_ascii=False),encoding='utf8');tmp.replace(FILE)
                except Exception as exc:print('sold-stock-quotes',type(exc).__name__)
                finally:
                    with _lock:_busy=False
            threading.Thread(target=work,daemon=True,name='sold-stock-quotes').start()
    return read()

SCRIPT="""<script>
if(!window.soldStockQuotePolling){
 window.soldStockQuotePolling=true;
 async function updateSoldQuotes(){
  if(document.hidden)return;
  try{
   const r=await fetch('/api/sold-stock-quotes',{cache:'no-store'});if(!r.ok)return;const data=await r.json();
   document.querySelectorAll('[data-sold-code]').forEach(el=>{
    const q=data[el.dataset.soldCode],base=Number(el.dataset.soldPrice),day=el.dataset.soldDate;
    if(!q||!q.updated_at||!q.price||!base)return;
    const digits=q.updated_at.replace(/\\D/g,'');if(digits.slice(0,8)<day)return;
    const pct=(q.price/base-1)*100;
    if(el.dataset.soldMode){
     el.textContent=el.dataset.soldMode==='price'?q.price.toFixed(2):(pct>=0?'+':'')+pct.toFixed(2)+'%';
     el.title='报价 '+q.updated_at+'；相对清仓加权均价';
     if(el.dataset.soldMode==='percent')el.style.color=pct>0?'#dc2626':pct<0?'#15803d':'#ca8a04';
     return;
    }
    el.textContent=el.dataset.soldLabel+' '+(pct>=0?'+':'')+pct.toFixed(2)+'% · 最新价 '+q.price.toFixed(2)+' · 报价 '+q.updated_at+'（相对卖出价，非持仓收益）';
    el.style.color=pct>0?'#dc2626':pct<0?'#15803d':'#ca8a04';
   });
  }catch(e){}
 }
 updateSoldQuotes();setInterval(updateSoldQuotes,15000);
}
</script>"""
