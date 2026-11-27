"""Offline event study. All cached main-board signals, including failures; not P&L backtest."""
import json, hashlib
from pathlib import Path
from collections import Counter
from datetime import datetime
import bottom_volume as bv
import strategy_engine as engine

ROOT=Path(__file__).resolve().parent

def run():
    records=[];counts=Counter();dates=[];digest=hashlib.sha256()
    for path in sorted((ROOT/'data/research_kline_cache').glob('*.json')):
        code=path.stem
        if not code.startswith(('600','601','603','605','000','001','002','003')):continue
        counts['files']+=1
        try:
            raw=path.read_bytes();digest.update(raw)
            norm=engine.normalize(json.loads(raw))
        except (ValueError,TypeError):counts['invalid_files']+=1;continue
        bars=[(b[0],b[1],b[3],b[4],b[2],b[5]) for b in norm]
        if len(bars)<70:counts['short_files']+=1;continue
        dates.extend([bars[0][0],bars[-1][0]])
        for i in range(60,len(bars)):
            if bars[i][5]<3*sum(b[5] for b in bars[i-5:i])/5:continue
            found=bv._find_signal(bars[:i+1])
            if not found or found[0]!=i:continue
            counts['signals']+=1
            for window in (8,15,20):
                # Walk prefix by prefix, retaining a failure as failure even after recovery.
                stop=bars[i][3];heaviest=bars[i][5];right=False;broken=False;confirm=None
                for j in range(i+1,min(i+window+1,len(bars))):
                    b=bars[j]
                    if b[4]>b[1] and b[5]>heaviest:
                        heaviest=b[5];stop=max(stop,b[3])
                    if not right and b[2]>bars[i][2]:right=True;stop=max(stop,b[3])
                    if b[4]<stop:broken=True;break
                    hit=bv.pullback_confirmation(bars[:j+1],i,found[3],bars[i][3],bars[i][2])
                    if hit[0]:confirm=j;break
                outcome='confirmed' if confirm is not None else 'broken' if broken else 'incomplete' if i+window>=len(bars) else 'unconfirmed'
                r=dict(code=code,signal_day=bars[i][0],window=window,outcome=outcome,confirm_day=bars[confirm][0] if confirm is not None else None)
                # Diagnostic forward path from next open. Not a simulated tradable return.
                for label,start in [('signal',i),('pullback',confirm)]:
                    if start is None or start+1>=len(bars):continue
                    entry=bars[start+1][1]
                    if entry<=0:continue
                    for horizon in (5,10,20):
                        end=start+horizon
                        if end>=len(bars):continue
                        r[f'{label}_{horizon}']=round((bars[end][4]/entry-1)*100,4)
                        r[f'{label}_mae_{horizon}']=round(min(0,min(b[3] for b in bars[start+1:end+1])/entry-1)*100,4)
                records.append(r)
        if counts['files']%500==0:print('files',counts['files'],'signals',counts['signals'],flush=True)
    groups=[]
    for window in (8,15,20):
        rows=[r for r in records if r['window']==window]
        group=dict(window=window,outcomes=dict(Counter(r['outcome'] for r in rows)),metrics={})
        for label in ('signal','pullback'):
            for h in (5,10,20):
                vals=[r[f'{label}_{h}'] for r in rows if f'{label}_{h}' in r]
                group['metrics'][f'{label}_{h}']=dict(n=len(vals),positive=sum(v>0 for v in vals),negative=sum(v<0 for v in vals),flat=sum(v==0 for v in vals),mean=round(sum(vals)/len(vals),3) if vals else None)
        groups.append(group)
    report=dict(created_at=datetime.now().isoformat(),type='event_study_not_trade_backtest',coverage=dict(counts),period=[min(dates),max(dates)] if dates else [],data_sha256=digest.hexdigest(),groups=groups,
                limitations='本地现存主板缓存；含幸存者偏差、复权口径与ST历史身份未核验。信号去重按股票/信号日，允许重叠事件。次日开盘基准仅衡量后续价格路径，不模拟涨跌停成交、成本、T+1退出、止损成交或组合收益。确认组与全信号组的入场日期不同，不能直接将均值差归因于策略优势。无样本外验证。')
    target=ROOT/'reports/bottom_volume_pullback_study.json';target.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    (ROOT/'reports/bottom_volume_pullback_events.jsonl').write_text('\n'.join(json.dumps(r,ensure_ascii=False) for r in records),encoding='utf8')
    print(json.dumps(report,ensure_ascii=False),flush=True)
if __name__=='__main__':run()
