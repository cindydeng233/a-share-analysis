"""One scanner for all three opportunities; cached bootstrap and bounded quote refresh."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import copy
import json
import threading
import time
from bisect import bisect_right

import strategy_engine as engine
from strategy_store import record

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "data" / "opportunities_v2.json"
SCREEN_MODE = "merged_setup_top3_reversal_top3_bottom_volume_top3_v1"
DISPLAY_STRATEGIES = {
    "setup": "整理蓄势突破",
    "reversal": "低位反转",
    "bottom_volume": "底部三倍放量",
}
DISPLAY_LIMITS = {"setup": 5, "reversal": 5, "bottom_volume": 5}
_lock = threading.RLock()
_wake = threading.Event()
_state = {"picks": [], "running": False, "scanned": 0, "failed": 0, "universe_size": 0, "message": "准备扫描", "updated_at": ""}
_quotes = {}


def universe():
    try:
        rows = json.loads((ROOT / "data" / "main_board_universe_cache.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [r for r in rows if str(r.get("code", "")).startswith(("600", "601", "603", "605", "000", "001", "002", "003"))
            and len(str(r.get("code", ""))) == 6
            and not any(tag in str(r.get("name", "")).upper() for tag in ("ST", "退", "停"))]


def _one(item, network=False):
    code = item["code"]
    cache = ROOT / "data" / "research_kline_cache" / f"{code}.json"
    try:
        rows = json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    # research_kline_cache is written by the Baidu research adapter in shares.
    rows = [list(r[:5]) + [float(r[5])/100.0] for r in rows if len(r) >= 6]
    closed = engine.closed_rows(rows)
    live_cache = ROOT / "data" / "opportunity_bars" / f"{code}.json"
    try:
        saved = engine.closed_rows(json.loads(live_cache.read_text(encoding="utf-8")))
        if saved and (not closed or saved[-1][0] > closed[-1][0]):
            closed = saved
    except (OSError, ValueError):
        pass
    if network and (not closed or closed[-1][0] != engine.expected_bar_date()):
        import swing_points
        # Reuse established adapters; keep research history untouched.
        closed = engine.closed_rows(swing_points._fetch(code))
        if closed:
            live_cache.parent.mkdir(parents=True, exist_ok=True)
            live_cache.write_text(json.dumps(closed), encoding="utf-8")
    if len(closed) < 120:
        return [], "", False, None
    series = engine.prepare(closed)
    candidates = engine.candidates_at(series)
    f = engine.features(series)
    from swing_points import _to_weekly, weekly_stage_from_rows
    weekly = weekly_stage_from_rows(_to_weekly(closed)) if candidates else {}
    return [dict(c, code=code, name=item.get("name", code), weekly_stage=weekly.get("stage","数据不足"), weekly_stage_code=weekly.get("stage_code",0), weekly_asof=weekly.get("weekly_asof",""), weekly_stage_version=weekly.get("stage_version"), weekly_stage_reason=weekly.get("stage_reason","")) for c in candidates], closed[-1][0], True, f


def scan(network=False):
    with _lock:
        if _state["running"]:
            return
        _state.update(running=True, scanned=0, failed=0)
        old = copy.deepcopy(_state["picks"])
    try:
        rows = universe()
        picks, dates, returns = [], {}, {}
        good = failed = 0
        with _lock:
            _state.update(universe_size=len(rows), message="更新日线并扫描" if network else "读取本地历史并扫描")
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = [pool.submit(_one, r, network) for r in rows]
            for count, future in enumerate(as_completed(futures), 1):
                try:
                    selected, day, ok, f = future.result()
                except Exception:
                    selected, day, ok, f = [], "", False, None
                picks.extend(selected)
                good += int(ok)
                failed += int(not ok)
                if day:
                    dates[day] = dates.get(day, 0) + 1
                if f:
                    returns.setdefault(day, []).append(f["return20"])
                with _lock:
                    _state.update(scanned=count, failed=failed)
        # 底部三倍放量沿用独立扫描器的规则与轮换缓存，统一映射为机会池字段。
        try:
            from bottom_volume import scan_bottom_volume, scan_status as bottom_scan_status
            bottom_items = scan_bottom_volume(limit=12, active=network)
        except Exception:
            bottom_items = []
            bottom_scan_status = None
        from concept_tags import fetch_concept_tags
        bottom_tags = fetch_concept_tags([item['code'] for item in bottom_items], active=network)
        for item in bottom_items:
            item = dict(item)
            item["sector_tags"] = bottom_tags.get(item["code"], {}).get("tags", [])
            stage = item.get("buy_state") or "等待买点"
            tone = str(item.get("tone", ""))
            if tone == "broken" or stage == "已破位":
                continue
            support = item.get("pullback_support") or item.get("box_high") or item.get("signal_low") or 0
            trigger = item.get("signal_high") or item.get("box_high") or 0
            stop = item.get("stop") or item.get("signal_low") or item.get("box_low") or 0
            item.update({
                "strategy": "bottom_volume",
                "strategy_name": DISPLAY_STRATEGIES["bottom_volume"],
                "stage": stage,
                "reason": item.get("risk_note") or item.get("entry_note") or "底部三倍放量，等待回踩或突破确认",
                "score": float(item.get("score", 0) or 0),
                "support": float(support or 0),
                "pressure": float(item.get("box_high", 0) or 0),
                "trigger": float(trigger or 0),
                "stop": float(stop or 0),
                "bar_date": item.get("signal_date", item.get("latest_date", "")),
                "price": float(item.get("price", item.get("latest_close", 0)) or 0),
                "return20": 0.0,
                "weekly_stage": stage,
                "weekly_stage_code": 0,
                "setup_tags": [f"放量 {float(item.get('volume_ratio', 0) or 0):.1f} 倍"],
                "setup_reasons": [item.get("entry_note") or "成交量达到前5日均量约3倍"],
            })
            picks.append(item)
        previous = {(p["code"], p["strategy"]): p for p in old}
        current = {(p["code"], p["strategy"]) for p in picks}
        for values in returns.values():
            values.sort()
        for p in picks:
            before = previous.get((p["code"], p["strategy"]))
            p["first_seen"] = before.get("first_seen", p.get("bar_date", "")) if before else p.get("bar_date", "")
            peers = returns.get(p.get("bar_date", ""), [])
            p["relative_percentile"] = round(100*bisect_right(peers,p.get("return20", 0))/len(peers),1) if peers else None
            p["comparison_count"] = len(peers)
            state_label = p.get("stage", "等待买点") if p.get("strategy") == "bottom_volume" else engine.candidate_state(p)["stage"]
            record(p["code"], p["strategy_name"], state_label, p)
        for key, p in previous.items():
            if key not in current:
                record(p["code"], p["strategy_name"], "移出观察池", {"reason": "结构不再符合或本轮数据不可用", "previous": p})
        picks.sort(key=lambda p: (p["strategy"], -p["score"], p["code"]))
        with _lock:
            _state.update(picks=picks, dates=dates, ok=good, failed=failed, version=engine.VERSION,
                          running=False, screen_mode=SCREEN_MODE,
                          updated_at=datetime.now().isoformat(timespec="seconds"),
                          message=f"完成 {len(rows)} 只；有效 {good}；数据不足/失败 {failed}；候选 {len(picks)} 条")
            STATE.parent.mkdir(parents=True, exist_ok=True)
            temp = STATE.with_suffix(".tmp")
            temp.write_text(json.dumps(_state, ensure_ascii=False), encoding="utf-8")
            temp.replace(STATE)
    except Exception as exc:
        with _lock:
            _state["message"] = f"扫描未完成：{type(exc).__name__}"
    finally:
        with _lock:
            _state["running"] = False


def refresh_quotes():
    from live_quotes import fetch_realtime_quotes
    with _lock:
        # Round-robin, at most 80 names per minute; all candidates eventually covered.
        import bottom_volume_schedule
        visible = list(dict.fromkeys([p["code"] for p in bottom_volume_schedule.display(None)] + [p["code"] for p in top_opportunities(_state["picks"])]))
        codes = list(dict.fromkeys(p["code"] for p in _state["picks"] if p["code"] not in visible))
        offset = int(_state.get("quote_offset", 0)) % max(1, len(codes))
        rotated = (codes + codes)[offset:offset+min(max(0, 80-len(visible)), len(codes))]
        chosen = visible + rotated
        _state["quote_offset"] = (offset + len(rotated)) % max(1, len(codes))
    if chosen:
        quotes = fetch_realtime_quotes(chosen)
        with _lock:
            _quotes.update(quotes)
        for p in snapshot()["picks"]:
            if p["code"] in quotes:
                record(p["code"], p["strategy_name"], p["stage"], p)


def merge_opportunities(picks):
    """Union original setups before ranking; preserve tags without adding scores."""
    grouped = {}
    names = {'trend':'趋势整理', 'platform':'平台蓄势'}
    for original in picks:
        key = original.get('strategy')
        pool = 'setup' if key in ('trend','platform','setup') else key
        if pool not in DISPLAY_STRATEGIES:
            continue
        identity = (pool, original['code'])
        tags = set(original.get('setup_tags', []))
        if key in names: tags.add(names[key])
        reasons = list(original.get('setup_reasons', [original.get('reason','')]))
        if identity not in grouped:
            grouped[identity] = dict(original, strategy=pool, strategy_name=DISPLAY_STRATEGIES[pool], setup_tags=sorted(tags), setup_reasons=reasons)
        else:
            old = grouped[identity]
            all_tags = set(old['setup_tags']) | tags
            all_reasons = list(dict.fromkeys(old['setup_reasons'] + reasons))
            if (str(original.get('bar_date','')),original.get('score',0)) > (str(old.get('bar_date','')),old.get('score',0)):
                old = dict(original, strategy=pool, strategy_name=DISPLAY_STRATEGIES[pool])
                grouped[identity] = old
            old.update(setup_tags=sorted(all_tags), setup_reasons=all_reasons)
    for item in grouped.values():
        item['reason'] = '；'.join(dict.fromkeys(item['setup_reasons']))
    return list(grouped.values())


def top_opportunities(picks):
    merged = merge_opportunities(picks)
    selected = []
    for key, limit in DISPLAY_LIMITS.items():
        candidates = [p for p in merged if p['strategy']==key]
        if key == 'bottom_volume':
            from bottom_volume_daily_view import rank
            ranked = sorted(candidates, key=rank)
        else:
            ranked = sorted(candidates,
                            key=lambda p: (-p.get('score',0), -(p.get('relative_percentile') or 0), p['code']))
        selected.extend(ranked[:limit])
    return selected


def snapshot():
    with _lock:
        result = copy.deepcopy(_state)
        quotes = dict(_quotes)
    import bottom_volume_schedule as schedule
    import bottom_volume_resonance
    result['picks'] = [p for p in result['picks'] if p.get('strategy') != 'bottom_volume'] + bottom_volume_resonance.display()
    from bottom_volume_daily_view import rank as daily_rank
    trial_codes = {p['code'] for p in sorted((p for p in result['picks'] if p.get('strategy')=='bottom_volume'),key=daily_rank)[:5]}
    now = datetime.now()
    active = now.weekday() < 5 and "09:25" <= now.strftime("%H:%M") <= "15:00"
    normalized = []
    for p in result["picks"]:
        # 底部三倍放量使用独立扫描器字段，不经过依赖 close/strategy_features 的普通候选状态转换。
        if p.get("strategy") == "bottom_volume":
            item = dict(p)
            if active and p.get("code") in quotes:
                quote = quotes[p["code"]]
                item["price"] = quote.get("price", item.get("price", item.get("latest_close", 0)))
                item["quote_updated_at"] = quote.get("updated_at", item.get("quote_updated_at", ""))
            from bottom_volume_daily_view import enrich
            normalized.append(enrich(item, quotes.get(p["code"]), live_check=p['code'] in trial_codes))
        else:
            current=engine.candidate_state(p, quotes.get(p["code"]) if active else None, now)
            import display_last_good
            if display_last_good.closed(now) and display_last_good.missing(current) and not display_last_good.missing(p):
                # Saved scanner output is a real previous result, not a recomputation at a fake time.
                current=dict(p, actionable=False, display_cached=True,
                             display_asof=result.get('updated_at') or p.get('bar_date'),
                             display_note='休市展示 · 保留最近日线扫描 '+str(p.get('bar_date','')))
                q=quotes.get(p['code'],{})
                if q.get('price') and q.get('updated_at'):
                    current.update(price=q['price'],quote_updated_at=q['updated_at'])
                current['reason']=str(p.get('reason',''))+'；'+current['display_note']
            normalized.append(current)
    import display_last_good
    normalized = [display_last_good.preserve('pick:'+p['strategy']+':'+p['code'],p) for p in normalized]
    result['picks'] = merge_opportunities(normalized)
    result['candidate_counts'] = {key: sum(p['strategy'] == key for p in result['picks'])
                                  for key in DISPLAY_STRATEGIES}
    result['bottom_entry_pool'] = [p for p in result['picks'] if p['strategy']=='bottom_volume']
    result['picks'] = top_opportunities(result['picks'])
    result['display_limit_per_strategy'] = dict(DISPLAY_LIMITS)
    result['screen_mode'] = SCREEN_MODE
    return result


def request_scan():
    _wake.set()


def _worker():
    scan(False)
    attempted = ""
    crowd_day = ''
    while True:
        now = datetime.now()
        if now.weekday() < 5 and '15:05' <= now.strftime('%H:%M') <= '15:30' and crowd_day != now.strftime('%Y%m%d'):
            try:
                from sector_theme import fetch_theme_sectors
                fetch_theme_sectors(active=True)
                crowd_day = now.strftime('%Y%m%d')
            except Exception:
                pass
        target = engine.expected_bar_date(now)
        if _wake.is_set() or attempted != target:
            _wake.clear()
            scan(True)
            attempted = target
        _wake.wait(60)


def _quote_worker():
    # Full-market daily scans may take minutes; live quotes must not wait for them.
    while True:
        now = datetime.now()
        if engine.is_trading_day(now) and "09:25" <= now.strftime("%H:%M") <= "15:00":
            try:
                refresh_quotes()
            except Exception:
                pass
        time.sleep(60)


def start_background():
    try:
        saved = json.loads(STATE.read_text(encoding="utf-8"))
        if saved.get("version") == engine.VERSION and saved.get("screen_mode") in (SCREEN_MODE, "three_pools_top3_weekly_v4", "merged_setup_top5_reversal_top3_v5"):
            _state.update(saved, running=False)
    except (OSError, ValueError):
        pass
    threading.Thread(target=_quote_worker, name="opportunity-quotes", daemon=True).start()
    threading.Thread(target=_worker, name="opportunity-scan", daemon=True).start()

