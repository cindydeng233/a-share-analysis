"""Stan Weinstein style weekly four-stage classification."""
VERSION = 3

def classify(rows):
    if len(rows) < 35:
        return dict(stage_code=0, stage='数据不足', stage_reason='至少需要35根已完成周K线', stage_version=VERSION)
    c=[r[1] for r in rows]; mean=lambda x: sum(x)/len(x)
    ma=mean(c[-30:]); previous=mean(c[-35:-5]); slope=ma/previous-1 if previous else 0
    highs=[r[2] for r in rows]; lows=[r[3] for r in rows]
    high20=max(highs[-20:]); low20=min(lows[-20:]); width=(high20-low20)/ma if ma else 0
    gain13=c[-1]/c[-14]-1 if c[-14] else 0
    near=abs(c[-1]/ma-1)<=.05 if ma else False
    breakout=c[-1]>=max(highs[-21:-1])
    if c[-1] < ma*.97 and slope < -.003:
        code,label,reason=4,'第四阶段 下跌','股价跌破30周均线且30周均线向下'
    elif near and slope < .003 and width <= .25 and gain13 < .10:
        code,label,reason=1,'第一阶段 筑底','股价在30周均线附近横盘，30周均线基本走平，近20周波动不大'
    elif c[-1] > ma and slope > .003 and (breakout or gain13 >= .12 or c[-1] >= high20*.97):
        code,label,reason=2,'第二阶段 上升','股价站上30周均线且均线向上，接近/突破近20周高点或近13周涨幅转强'
    else:
        code,label,reason=3,'第三阶段 筑顶','股价仍在30周均线附近或上方，但上涨动能转弱或从近20周高点回落'
    return dict(stage_code=code, stage=label, stage_reason=reason, stage_version=VERSION)
