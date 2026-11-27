"""Shared price confirmation and minute-noise thresholds (initial, unbacktested)."""
def noise(price, minute_atr=0):
    return max(.02,abs(float(price or 0))*.001,abs(float(minute_atr or 0))*.2)
def meaningful(open_price, close, minute_atr=0):
    return abs(float(close)-float(open_price))>=noise(close,minute_atr)
def buffer(level, daily_atr=0):return max(.01,float(level)*.001,float(daily_atr or 0)*.15)
def upward(level, daily_atr, price, evidence, rising):
    return (level>0 and evidence.get('available') and evidence.get('volume_ratio',0)>=1.2 and rising
            and evidence.get('close',0)>=level+buffer(level,daily_atr)
            and price>=level+buffer(level,daily_atr)
            and evidence.get('close',0)>evidence.get('open',0)
            and meaningful(evidence.get('open',0),evidence.get('close',0),evidence.get('atr',0)))
