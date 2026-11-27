import json,csv
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
plt.rcParams['font.sans-serif']=['Microsoft YaHei'];plt.rcParams['axes.unicode_minus']=False
r=json.loads(Path('reports/base-platform-20261014.json').read_text(encoding='utf8'))
b=json.loads(Path('reports/base-platform-bars.json').read_text(encoding='utf8'))
selected=[x for x in r['items'] if x['week_volume']>=1.3 and x['current_week_volume']>=1.3 and 0<=x['distance']<=8][:6]
fig=plt.figure(figsize=(16,15),layout='constrained');outer=fig.add_gridspec(3,2)
for index,p in enumerate(selected):
 gs=outer[index//2,index%2].subgridspec(2,1,height_ratios=[3,1],hspace=.03);ax=fig.add_subplot(gs[0]);vol=fig.add_subplot(gs[1],sharex=ax)
 allrows=b[p['code']];rows=allrows[-100:];start=len(allrows)-len(rows)
 for j,row in enumerate(rows):
  dt,o,c,h,l,v=row[:6];color='#d63838' if c>=o else '#16865a'
  ax.vlines(j,l,h,color=color,lw=.65);ax.add_patch(Rectangle((j-.32,min(o,c)),.64,max(abs(c-o),.012),facecolor=color,edgecolor=color,lw=.5));vol.bar(j,v/10000,color=color,width=.7)
 for n,color in [(5,'#8b5cf6'),(10,'#eab308'),(20,'#2563eb'),(60,'#111827')]:
  vals=[sum(x[2] for x in allrows[max(0,i-n+1):i+1])/len(allrows[max(0,i-n+1):i+1]) for i in range(start,len(allrows))];ax.plot(vals,color=color,lw=.8,label=f'MA{n}')
 signal=next(i for i,x in enumerate(rows) if x[0]==p['signal']);ax.axvspan(max(0,signal-60),signal,alpha=.07,color='#2563eb');ax.axhline(p['box_high'],ls='--',lw=.8,color='#d97706');ax.axvline(signal,ls=':',lw=.8,color='#dc2626')
 ax.set_title(f"{p['name']} {p['code']} | 收盘 {p['close']:.2f} | 平台上沿 {p['box_high']:.2f}\n突破日量 {p['day_volume']:.2f}倍 · 上周日均量 {p['week_volume']:.2f}倍 · 距平台 {p['distance']:+.1f}%",fontsize=11)
 ax.legend(loc='upper left',ncol=4,fontsize=7);ax.grid(alpha=.15);ax.tick_params(labelbottom=False);vol.set_ylabel('万手',fontsize=8);vol.set_xticks([0,25,50,75,99],[rows[i][0][4:6]+'-'+rows[i][0][6:] for i in [0,25,50,75,99]],fontsize=8)
fig.suptitle('沪深主板：低位平台＋均线粘合＋日周放量｜截至2026-10-14\n平台本地日线快照；虚线为突破前60日最高收盘价，非盘中最高价；本周未收完',fontsize=15)
fig.savefig('reports/base-platform-20261014.png',dpi=150);plt.close(fig)
with open('reports/base-platform-20261014.csv','w',encoding='utf-8-sig',newline='') as f:
 w=csv.DictWriter(f,fieldnames=list(r['items'][0]));w.writeheader();w.writerows(r['items'])
