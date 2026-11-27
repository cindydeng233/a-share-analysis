"""基于日线的慢速波段买卖点。

信号只使用已收盘日线，避免 5 分钟价格抖动导致页面动作频繁跳变。
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from urllib.parse import quote
from urllib.request import Request, urlopen

import requests
from requests.adapters import HTTPAdapter

_CACHE: dict[str, tuple[float, dict]] = {}
_CACHE_SECONDS = 300
CLOSED_BAR_CUTOFF = "15:05"  # 交易日该时刻之后，当天K线已定型，可以参与信号判断
_FETCH_CACHE: dict[tuple[str, str], tuple[float, list[list]]] = {}
_FETCH_CACHE_SECONDS = 300  # 同一只股票同一周期短时间内只抓一次，避免多个板块重复压数据源
_MIN_WEEK_BARS = 40         # 周线至少要有这么多根才够算 30 周均线与周线 MACD
_FETCH_CACHE_MAX = 600      # 缓存条数上限；一轮全市场扫描有 3000 只，不设上限会白占几百兆内存
# 复用连接：全市场扫描要打几千次接口，每次重新握手会白等 0.2~0.3 秒。
_HTTP = requests.Session()
_HTTP.mount("https://", HTTPAdapter(pool_connections=32, pool_maxsize=32))


def _today_bar_closed() -> bool:
    """交易日收盘后当天K线才算定型；盘中和周末都不算。

    盘中最后一根是未收盘K线，拿它算MACD/布林会因为价格跳动而反复变信号；
    但收盘后（15:05 起）当天数据已经定型，继续剔除就等于让所有信号永远滞后一天。
    """
    moment = datetime.now()
    if moment.weekday() >= 5:
        return False
    return moment.strftime("%H:%M") >= CLOSED_BAR_CUTOFF


def _market(code: str) -> str:
    return "sh" if str(code).zfill(6).startswith("6") else "sz"


def _to_weekly(daily: list[list]) -> list[list]:
    """把日线按自然周合成周线。

    备用源没有周线接口，用日线聚合，避免为了周线再引一个数据源；
    列序与主源保持一致：日期、开、收、高、低、量（日期取当周首个交易日）。
    """
    groups: list[list] = []
    for row in daily:
        try:
            moment = datetime.strptime(str(row[0])[:10].replace("-", ""), "%Y%m%d")
            row = [row[0], *map(float, row[1:6])]
        except (TypeError, ValueError):
            continue
        key = moment.isocalendar()[:2]
        if groups and groups[-1][0] == key:
            week = groups[-1][1]
            week[2] = row[2]
            week[3] = max(week[3], row[3])
            week[4] = min(week[4], row[4])
            week[5] += row[5]
        else:
            groups.append([key, [row[0], row[1], row[2], row[3], row[4], row[5]]])
    return [item[1] for item in groups]


def _fetch_sina(code: str, period: str = "day") -> list[list]:
    """新浪公开 K 线备用源，返回统一列序“日期、开、收、高、低、量”。

    同花顺备用源只回溯约 140 个交易日、且当天收盘后常要滞后一天才更新，
    对“当天有没有买点”这种以最新一根K线为核心的判断影响很大，
    所以再接一个更长、更新更及时的新浪源；周线由日线合成。
    """
    symbol = f"{_market(code)}{str(code).zfill(6)}"
    url = (
        "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
        f"CN_MarketData.getKLineData?symbol={quote(symbol)}&scale=240&ma=no&datalen=520"
    )
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"})
    with urlopen(request, timeout=10) as response:
        payload = json.loads(response.read().decode("utf-8", errors="ignore"))
    daily: list[list] = []
    for row in payload or []:
        try:
            daily.append([
                str(row.get("day"))[:10],
                float(row["open"]),
                float(row["close"]),
                float(row["high"]),
                float(row["low"]),
                float(row["volume"]) / 100.0,  # 股 -> 手，与腾讯日线统一
            ])
        except (KeyError, TypeError, ValueError):
            continue
    if period == "week":
        return _to_weekly(daily)
    return daily


def _fetch_baidu(code: str, period: str = "day") -> list[list]:
    """百度股市通公开 K 线备用源，返回统一列序“日期、开、收、高、低、量”。

    一次请求约 2000 根日线且当天收盘后即更新，比新浪更不容易被限流；
    字段顺序靠响应里的 keys 动态定位，避免接口改列序后指标算错。
    """
    url = (
        "https://finance.pae.baidu.com/selfselect/getstockquotation"
        "?all=1&isIndex=false&isBk=false&isBlock=false&isFutures=false&isStock=true&newFormat=1"
        f"&group=quotation_kline_ab&finClientType=pc&code={quote(str(code).zfill(6))}"
        f"&start_time={(datetime.now() - timedelta(days=600)).strftime('%Y-%m-%d')}&ktype=1"
    )
    # 百度只认浏览器式的请求头，urllib 会被 403；同项目 youzi_tracker 也走 requests。
    response = _HTTP.get(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        "Accept": "application/vnd.finance-web.v1+json",
        "Origin": "https://gushitong.baidu.com",
        "Referer": "https://gushitong.baidu.com/",
    }, timeout=10)
    response.raise_for_status()
    payload = response.json()
    market = ((payload.get("Result") or {}).get("newMarketData") or {})
    keys = list(market.get("keys") or [])
    index = {name: position for position, name in enumerate(keys)}
    daily: list[list] = []
    for raw in str(market.get("marketData") or "").split(";"):
        fields = raw.split(",")
        if len(fields) < 7:
            continue
        try:
            daily.append([
                str(fields[index["time"]])[:10],
                float(fields[index["open"]]),
                float(fields[index["close"]]),
                float(fields[index["high"]]),
                float(fields[index["low"]]),
                float(fields[index["volume"]]) / 100.0,  # 股 -> 手
            ])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    if period == "week":
        return _to_weekly(daily)
    return daily


def _fetch_raw(code: str, period: str = "day") -> list[list]:
    symbol = f"{_market(code)}{str(code).zfill(6)}"
    count = 320 if period == "day" else 160
    url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={quote(symbol)},{period},,,{count},qfq"
    request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
    try:
        with urlopen(request, timeout=8) as response:
            node = (json.loads(response.read().decode("utf-8", errors="ignore")).get("data") or {}).get(symbol, {})
    except Exception:
        node = {}
    key = "qfqweek" if period == "week" else "qfqday"
    fallback = "week" if period == "week" else "day"
    rows = node.get(key, []) or node.get(fallback, []) or []
    if rows:
        return rows

    # 腾讯 K 线被限流/返回 501 时，依次尝试百度、新浪公开 K 线（都带当天数据、历史更长）。
    for backup in (_fetch_baidu, _fetch_sina):
        try:
            rows = backup(code, period)
        except Exception:
            rows = []
        if rows:
            return rows

    # 以上都不可用时，回落到同花顺公开 K 线。
    # 同花顺字段为日期、开、高、低、收、量；转换为本模块统一的
    # 日期、开、收、高、低、量，避免后续指标列错位。
    ths_period = "11" if period == "week" else "01"
    ths_url = f"https://d.10jqka.com.cn/v6/line/hs_{str(code).zfill(6)}/{ths_period}/last.js"
    ths_request = Request(ths_url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://stockpage.10jqka.com.cn/"})
    with urlopen(ths_request, timeout=10) as response:
        text = response.read().decode("utf-8", errors="ignore")
    start, end = text.find("({"), text.rfind(")")
    if start < 0 or end <= start:
        raise ValueError("同花顺 K 线返回格式异常")
    payload = json.loads(text[start + 1:end])
    converted = []
    for raw in str(payload.get("data") or "").split(";"):
        fields = raw.split(",")
        if len(fields) < 6:
            continue
        try:
            converted.append([fields[0], fields[1], fields[4], fields[2], fields[3], float(fields[5]) / 100.0])
        except (IndexError, TypeError):
            continue
    return converted


def _prune_fetch_cache() -> None:
    """先清过期条目，再按最早抓取时间淘汰，保证缓存不会随着扫描无限膨胀。"""
    now = time.time()
    for key in [k for k, v in list(_FETCH_CACHE.items()) if now - v[0] >= _FETCH_CACHE_SECONDS]:
        _FETCH_CACHE.pop(key, None)
    overflow = len(_FETCH_CACHE) - _FETCH_CACHE_MAX
    if overflow <= 0:
        return
    for key, _ in sorted(_FETCH_CACHE.items(), key=lambda item: item[1][0])[:overflow]:
        _FETCH_CACHE.pop(key, None)


def _fetch(code: str, period: str = "day") -> list[list]:
    """带短缓存的 K 线抓取入口。

    多个板块（自选、底背离、今日买点）会在同一轮里抓同一只股票，
    缓存 5 分钟可以显著降低被数据源限流的概率；取数失败不写缓存，下次继续重试。
    """
    key = (str(code).zfill(6), period)
    cached = _FETCH_CACHE.get(key)
    if cached and time.time() - cached[0] < _FETCH_CACHE_SECONDS:
        return cached[1]
    if period == "week":
        # 日线已经足够长，直接按自然周合成周线，全市场扫描就少打一半接口。
        weekly = _to_weekly(_fetch(code, "day"))
        if len(weekly) >= _MIN_WEEK_BARS:
            _prune_fetch_cache()
            _FETCH_CACHE[key] = (time.time(), weekly)
            return weekly
    rows = _fetch_raw(code, period)
    if rows:
        _prune_fetch_cache()
        _FETCH_CACHE[key] = (time.time(), rows)
    return rows


def _ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    alpha = 2 / (period + 1)
    out = [values[0]]
    for value in values[1:]:
        out.append(alpha * value + (1 - alpha) * out[-1])
    return out


def _divergence_pivots(prices: list[float], window: int = 2) -> tuple[list[int], list[int]]:
    """定位已确认的局部低点/高点下标，供背离判定复用。"""
    lows: list[int] = []
    highs: list[int] = []
    if len(prices) < window * 2 + 5:
        return lows, highs
    for index in range(window, len(prices) - window):
        price = prices[index]
        if price <= min(prices[index - window:index]) and price <= min(prices[index + 1:index + window + 1]):
            lows.append(index)
        if price >= max(prices[index - window:index]) and price >= max(prices[index + 1:index + window + 1]):
            highs.append(index)
    return lows, highs


def _divergence_detail(prices: list[float], oscillator: list[float], window: int = 2) -> dict:
    """识别 MACD 底/顶背离，并给出两个枢轴之间的间隔和距今天数。

    间隔过短的“背离”接近噪声，距今天数过大则说明信号已经陈旧，
    调用方可以据此决定是降权还是排除。
    """
    detail = {"bullish": False, "bearish": False, "bullish_gap": 0, "bullish_age": 0, "bearish_gap": 0, "bearish_age": 0}
    if len(prices) != len(oscillator) or len(prices) < window * 2 + 5:
        return detail
    lows, highs = _divergence_pivots(prices, window)
    if len(lows) >= 2:
        first, second = lows[-2], lows[-1]
        if prices[second] < prices[first] * 0.99 and oscillator[second] > oscillator[first]:
            detail["bullish"] = True
            detail["bullish_gap"] = second - first
            detail["bullish_age"] = len(prices) - 1 - second
    if len(highs) >= 2:
        first, second = highs[-2], highs[-1]
        if prices[second] > prices[first] * 1.01 and oscillator[second] < oscillator[first]:
            detail["bearish"] = True
            detail["bearish_gap"] = second - first
            detail["bearish_age"] = len(prices) - 1 - second
    return detail


def _divergence_flags(prices: list[float], oscillator: list[float], window: int = 2) -> tuple[bool, bool]:
    """用已确认的局部高低点识别 MACD 底/顶背离。"""
    detail = _divergence_detail(prices, oscillator, window)
    return detail["bullish"], detail["bearish"]


def _weekly_stage(code: str) -> dict:
    return weekly_stage_from_rows(_fetch(code, "week"))


def weekly_stage_from_rows(raw, now=None) -> dict:
    import math
    from weekly_stages import classify, VERSION as stage_version
    now = now or datetime.now()
    rows = []
    for row in raw:
        try:
            if len(row) >= 6:
                day = datetime.strptime(str(row[0])[:10].replace("-", ""), "%Y%m%d")
                if day.date()>now.date():
                    continue
                if day.isocalendar()[:2] == now.isocalendar()[:2] and not (now.weekday()>4 or (now.weekday()==4 and now.strftime("%H:%M") >= "15:05")):
                    continue
                close, high, low, volume = map(float,(row[2],row[3],row[4],row[5]))
                if not all(math.isfinite(v) for v in (close,high,low,volume)) or low<=0 or not low<=close<=high or volume<0:
                    continue
                rows.append((day.strftime('%Y%m%d'), close, high, low, volume))
        except (TypeError, ValueError):
            continue
    rows=sorted({r[0]:r for r in rows}.values())
    if len(rows) < 35:
        return classify(rows)
    closes, highs, volumes = [r[1] for r in rows], [r[2] for r in rows], [r[4] for r in rows]
    close = closes[-1]; ma30 = sum(closes[-30:]) / 30; prev_ma30 = sum(closes[-35:-5]) / 30
    slope = ma30 / prev_ma30 - 1 if prev_ma30 else 0
    high20, low20 = max(highs[-20:]), min([r[3] for r in rows][-20:])
    range20 = (high20 - low20) / ma30 if ma30 else 0
    gain13 = closes[-1] / closes[-14] - 1 if closes[-14] else 0
    avg_vol = sum(volumes[-21:-1]) / 20; vol_ratio = volumes[-1] / avg_vol if avg_vol else 1
    breakout = close >= max(highs[-21:-1]) and vol_ratio >= 1.5
    near_ma = abs(close / ma30 - 1) <= 0.05 if ma30 else False
    far = close > high20 * 1.08 if high20 else False
    ema12, ema26 = _ema(closes, 12), _ema(closes, 26)
    dif_series = [a - b for a, b in zip(ema12, ema26)]
    dea_series = _ema(dif_series, 9)
    macd_hist = dif_series[-1] - dea_series[-1]
    macd_hist_prev = dif_series[-2] - dea_series[-2] if len(dif_series) > 1 else macd_hist
    boll_window = closes[-20:]
    boll_mid = sum(boll_window) / len(boll_window) if boll_window else 0.0
    variance = sum((value - boll_mid) ** 2 for value in boll_window) / len(boll_window) if boll_window else 0.0
    boll_std = variance ** 0.5
    boll_upper, boll_lower = boll_mid + 2 * boll_std, boll_mid - 2 * boll_std
    macd_golden = len(dif_series) > 1 and dif_series[-2] <= dea_series[-2] and dif_series[-1] > dea_series[-1]
    macd_death = len(dif_series) > 1 and dif_series[-2] >= dea_series[-2] and dif_series[-1] < dea_series[-1]
    weekly_bullish_divergence, weekly_bearish_divergence = _divergence_flags(closes, dif_series)
    stage_info=classify(rows)
    stage_code, stage, reason = stage_info['stage_code'], stage_info['stage'], stage_info['stage_reason']
    if stage_code == 2 and far: reason += "；强势偏高，不追高"
    return {**stage_info, "weekly_asof": rows[-1][0], "stage": stage, "stage_code": stage_code, "stage_reason": reason, "weekly_close": round(close, 2), "ma30_week": round(ma30, 2), "ma30_slope": round(slope * 100, 2), "high20_week": round(high20, 2), "range20_week": round(range20 * 100, 2), "gain13_week": round(gain13 * 100, 2), "volume_ratio_week": round(vol_ratio, 2), "breakout_week": breakout, "far_from_breakout": far, "macd": round(dif_series[-1], 4), "macd_signal": round(dea_series[-1], 4), "macd_hist": round(macd_hist, 4), "macd_hist_prev": round(macd_hist_prev, 4), "macd_golden_cross": macd_golden, "macd_death_cross": macd_death, "macd_bullish_divergence": weekly_bullish_divergence, "macd_bearish_divergence": weekly_bearish_divergence, "boll_mid": round(boll_mid, 2), "boll_upper": round(boll_upper, 2), "boll_lower": round(boll_lower, 2), "boll_position": round((close - boll_lower) / (boll_upper - boll_lower) * 100, 1) if boll_upper > boll_lower else 50.0}


def _weekly_trade_levels(weekly: dict) -> tuple[float, float]:
    """与长线选股一致的周线买卖参考：30周线回踩买入、20周高点压力。"""
    ma30 = float(weekly.get("ma30_week", 0) or 0)
    high20 = float(weekly.get("high20_week", 0) or 0)
    close = float(weekly.get("weekly_close", 0) or 0)
    stage = int(weekly.get("stage_code", 0) or 0)
    if ma30 <= 0:
        return 0.0, 0.0
    if stage == 1:
        buy = ma30 * 1.02
    elif high20 > 0:
        buy = max(ma30 * 1.02, high20 * 0.92)
    else:
        buy = ma30 * 1.02
    if close > 0 and buy >= close:
        buy = close * 0.98
    # 20周高点作为长线压力/分批止盈参考；没有高点时用30周线加15%替代。
    sell = high20 if high20 > 0 else ma30 * 1.15
    return round(max(0.01, buy), 2), round(max(buy + 0.01, sell), 2)


def _five_day_pressure(highs: list[float], closes: list[float], current: float) -> float:
    """近5个已收盘交易日的压力参考，避免直接使用当日盘中最高价。"""
    if not highs or not closes:
        return 0.0
    recent_high = max(highs[-5:])
    recent_low = min(closes[-5:])
    buffer = max((recent_high - recent_low) * 0.10, current * 0.01)
    pressure = recent_high + buffer
    if current > 0:
        pressure = max(pressure, current * 1.01)
    return round(max(0.01, pressure), 2)


def _calculate(code: str, current_price: float = 0.0) -> dict:
    cached = _CACHE.get(code)
    if cached and time.time() - cached[0] < _CACHE_SECONDS:
        result = dict(cached[1])
        # Structural levels are immutable until another daily bar closes.
        return result
    try:
        weekly = _weekly_stage(code)
        rows = _fetch(code)
        parsed = [(str(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])) for r in rows if len(r) >= 6]
        if len(parsed) < 70:
            return {"code": code, "available": False, "reason": "日线数据不足"}
        # 只用已收盘日线；盘中最后一根是今天的未收盘K线，剔除；收盘后保留。
        today = datetime.now().strftime("%Y%m%d")
        last_stamp = parsed[-1][0][:10].replace("-", "")
        closed = parsed[:-1] if (last_stamp == today and not _today_bar_closed()) else parsed
        # 最后一根已收盘K线的日期，调用方用它标注“数据截至哪一天”。
        bar_date = str(closed[-1][0])[:10].replace("-", "")
        closes = [r[2] for r in closed]
        opens = [r[1] for r in closed]
        highs = [r[3] for r in closed]
        lows = [r[4] for r in closed]
        volumes = [r[5] for r in closed]
        close = closes[-1]
        def ma(period: int) -> float:
            # 备用源可能只返回最近 140 根日线，按实际可用长度计算，
            # 避免把缺少的历史数据当成 0 导致均线和价位整体偏移。
            window = closes[-period:]
            return sum(window) / len(window) if window else 0.0
        ma5, ma10, ma20, ma60, ma250 = (ma(p) for p in (5, 10, 20, 60, 250))
        ema12, ema26 = _ema(closes, 12), _ema(closes, 26)
        dif = [a - b for a, b in zip(ema12, ema26)]
        dea = _ema(dif, 9)
        macd_hist = dif[-1] - dea[-1]
        macd_hist_prev = dif[-2] - dea[-2] if len(dif) > 1 else macd_hist
        boll_window = closes[-20:]
        boll_mid = sum(boll_window) / len(boll_window) if boll_window else 0.0
        boll_variance = sum((value - boll_mid) ** 2 for value in boll_window) / len(boll_window) if boll_window else 0.0
        boll_std = boll_variance ** 0.5
        boll_upper, boll_lower = boll_mid + 2 * boll_std, boll_mid - 2 * boll_std
        changes = [b - a for a, b in zip(closes[-15:-1], closes[-14:])]
        gains, losses = sum(max(x, 0) for x in changes), sum(max(-x, 0) for x in changes)
        rsi = 100.0 if losses == 0 and gains > 0 else (50.0 if losses == 0 else 100 - 100 / (1 + gains / losses))
        avg_volume = sum(volumes[-21:-1]) / 20
        volume_ratio = volumes[-1] / avg_volume if avg_volume else 1.0
        prior_high20 = max(highs[-21:-1])
        prior_low20 = min(lows[-21:-1])
        golden = dif[-2] <= dea[-2] and dif[-1] > dea[-1]
        death = dif[-2] >= dea[-2] and dif[-1] < dea[-1]
        divergence = _divergence_detail(closes, dif)
        bullish_divergence, bearish_divergence = divergence["bullish"], divergence["bearish"]
        daily_breakout = close > prior_high20 and volume_ratio >= 1.5
        daily_macd_rising = len(dif) >= 3 and dif[-1] > dif[-3] and macd_hist > macd_hist_prev
        daily_near_low = close <= prior_low20 * 1.05 if prior_low20 > 0 else False
        daily_potential_bottom = daily_near_low and daily_macd_rising
        trend_up = close > ma60 and ma20 >= ma60
        trend_down = close < ma60 and ma20 < ma60
        bullish_alignment = ma5 > ma10 > ma20 > ma60
        bearish_alignment = ma5 < ma10 < ma20 < ma60
        pullback_ma = trend_up and abs(close / ma20 - 1) <= 0.02 and volume_ratio <= 0.8
        buy = trend_up and ((golden and dif[-1] >= 0) or (close > prior_high20 and volume_ratio >= 1.5) or pullback_ma)
        sell = trend_down or (death and close < ma20) or (close < ma20 and volume_ratio >= 1.3)
        if buy and not sell:
            signal, action, reason = "buy", "波段买入确认", "日线趋势向上，MACD/突破/回踩至少一项确认"
        elif sell:
            signal, action, reason = "sell", "波段卖出/减仓", "日线趋势转弱或 MACD 死叉并跌破短期均线"
        else:
            signal, action = "", ("波段持有" if trend_up else "等待确认")
            reason = "等待日线收盘确认，不因盘中波动改变动作"
        support = max(0.01, min(ma20, ma60) if close < ma20 else ma20)
        resistance = max(ma20, ma60, prior_high20)
        reasons = ["均线多头排列" if bullish_alignment else ("均线空头排列" if bearish_alignment else "MA20/MA60观察"), "MACD金叉" if golden else ("MACD死叉" if death else "MACD等待确认")]
        if close > prior_high20 and volume_ratio >= 1.5:
            reasons.append("放量突破20日高点")
        if pullback_ma:
            reasons.append("缩量回踩MA20")
        # 企稳三件事（止跌/缩量/承接），口径与自选持仓板块说明一致；只使用已收盘日线。
        def stabilize_at(index: int) -> dict:
            rng = highs[index] - lows[index]
            shadow = min(opens[index], closes[index]) - lows[index]
            hold = lows[index] >= min(lows[index - 1], lows[index - 2]) and closes[index] >= closes[index - 1]
            window = volumes[index - 5:index]
            vol_bench = sum(window) / len(window) if window else 0.0
            shrink = bool(vol_bench) and volumes[index] <= vol_bench
            absorb = closes[index] > opens[index] or (rng > 0 and shadow / rng >= 1 / 3)
            missing = [name for name, ok in (("止跌", hold), ("缩量", shrink), ("承接", absorb)) if not ok]
            return {"score": 3 - len(missing), "missing": missing, "low": round(lows[index], 2)}

        latest_stabilize = stabilize_at(-1)
        stabilize_confirmed = False
        stabilize_day = None
        # 确认口径：企稳日之后每根已收盘K线的收盘价都不跌破企稳日最低价，且最新收盘站上5日线。
        for offset in (2, 3, 4):
            candidate = stabilize_at(-offset)
            from stabilization import passed
            if not passed(candidate["score"], candidate["missing"]):
                continue
            after_closes = closes[-offset + 1:]
            if after_closes and close > ma5 and all(value >= lows[-offset] for value in after_closes):
                stabilize_confirmed = True
                stabilize_day = {
                    "date": str(closed[-offset][0])[:10].replace("-", ""),
                    "low": candidate["low"],
                    "score": candidate["score"],
                    # 记录企稳日当天止跌/缩量/承接的达标情况，页面直接展示三条明细。
                    "missing": list(candidate["missing"]),
                }
                break

        weekly_buy, weekly_sell = _weekly_trade_levels(weekly)
        five_day_pressure = round(max(highs[-5:]), 2)
        result = {"code": code, "available": True, **weekly, "latest": round(close, 2), "support": round(support, 2), "resistance": round(resistance, 2), "buy_point": round(support, 2), "sell_point": round(resistance, 2), "weekly_buy_point": weekly_buy, "weekly_sell_point": weekly_sell, "ma5": round(ma5, 2), "ma10": round(ma10, 2), "ma20": round(ma20, 2), "ma60": round(ma60, 2), "ma250": round(ma250, 2), "macd": round(dif[-1], 4), "macd_signal": round(dea[-1], 4), "macd_hist": round(macd_hist, 4), "macd_hist_prev": round(macd_hist_prev, 4), "macd_golden_cross": golden, "macd_death_cross": death, "macd_bullish_divergence": bullish_divergence, "macd_bearish_divergence": bearish_divergence, "macd_bullish_divergence_gap": divergence["bullish_gap"], "macd_bullish_divergence_age": divergence["bullish_age"], "daily_prior_high20": round(prior_high20, 2), "daily_prior_low20": round(prior_low20, 2), "daily_breakout": daily_breakout, "daily_macd_rising": daily_macd_rising, "daily_near_low": daily_near_low, "daily_potential_bottom": daily_potential_bottom, "boll_mid": round(boll_mid, 2), "boll_upper": round(boll_upper, 2), "boll_lower": round(boll_lower, 2), "boll_position": round((close - boll_lower) / (boll_upper - boll_lower) * 100, 1) if boll_upper > boll_lower else 50.0, "rsi": round(rsi, 1), "volume_ratio": round(volume_ratio, 2), "stabilize_score": latest_stabilize["score"], "stabilize_missing": latest_stabilize["missing"], "stabilize_confirmed": stabilize_confirmed, "stabilize_day": stabilize_day, "signal": signal, "action": action, "reason": reason, "signal_reasons": reasons, "bar_date": bar_date, "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        from ma5_trend import calculate as calculate_ma5_trend
        result["ma5_trend"] = calculate_ma5_trend(closed)
        from position_trend import calculate as calculate_position_trend
        result["position_trend"] = calculate_position_trend(closed)
        from daily_divergence import calculate as calculate_divergence
        result["daily_divergence"] = calculate_divergence(closed)
        from wave_focus import calculate as calculate_focus
        result['wave_focus'] = calculate_focus(closed)
        result["five_day_pressure"] = five_day_pressure
        from strategy_engine import prepare, features
        result["strategy_features"] = features(prepare(closed))
        result['stabilize_version'] = 2
        _CACHE[code] = (time.time(), result)
        return result
    except Exception:
        return {"code": code, "available": False, "reason": "日线数据源暂不可用"}


def fetch_swing_signals(stocks: list, max_workers: int = 8) -> dict[str, dict]:
    if not stocks:
        return {}
    results = {}
    with ThreadPoolExecutor(max_workers=min(max_workers, len(stocks))) as pool:
        futures = {pool.submit(_calculate, stock.code, getattr(stock, "price", 0.0)): stock.code for stock in stocks}
        try:
            for future in as_completed(futures, timeout=25):
                code = futures[future]
                try:
                    results[code] = future.result()
                except Exception:
                    results[code] = {"code": code, "available": False, "reason": "日线数据请求超时"}
        except TimeoutError:
            for future, code in futures.items():
                if code not in results:
                    results[code] = {"code": code, "available": False, "reason": "日线数据请求超时"}
    return results
