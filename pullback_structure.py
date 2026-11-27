"""Causal daily support for watchlist pullback plans."""
VERSION = 4


def support(bars, trend, ma20):
    empty = dict(price=0, source='待形成', anchor_date='', version=VERSION)
    if trend not in ('上升','整理','修复') or len(bars) < 25:
        return empty
    # Only recent, volume-confirmed breaks of an actual narrow 20-day platform.
    for i in range(len(bars)-1, max(20,len(bars)-20)-1, -1):
        prior=bars[i-20:i]
        high=max(b[3] for b in prior)
        low=min(b[4] for b in prior)
        volume=sum(b[5] for b in prior)/20
        if high/low > 1.16 or volume<=0:
            continue
        if bars[i-1][2]<=high and bars[i][2]>high and bars[i][5]>=volume*1.2:
            if any(b[2]<high for b in bars[i+1:]):
                continue
            return dict(price=round(high,2),source='前平台',anchor_date=bars[i][0],version=VERSION)
    # A confirmed ordinary pivot is usable; no higher-low requirement.
    for i in range(len(bars)-3,max(2,len(bars)-20)-1,-1):
        low=bars[i][4]
        if low < min(b[4] for b in bars[i-2:i]) and low <= min(b[4] for b in bars[i+1:i+3]):
            if any(b[2]<low for b in bars[i+1:]):
                continue
            return dict(price=round(low,2),source='确认前低',anchor_date=bars[i+2][0],version=VERSION)
    return empty
