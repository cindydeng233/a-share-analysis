"""Transactional daily plans and append-only state transitions."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from functools import wraps
import copy
import threading
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "data" / "strategy.sqlite3"
_memory_lock = threading.RLock()
_plans_cache = {}
_states_cache = {}


def cached_plan(fn):
    @wraps(fn)
    def wrapped(code, day, proposed, holding=False):
        key = (str(DB_PATH),code,day,proposed.get("version"),holding)
        with _memory_lock:
            if key not in _plans_cache:
                if len(_plans_cache) > 1000:
                    _plans_cache.clear()
                _plans_cache[key] = fn(code,day,proposed,holding)
            return copy.deepcopy(_plans_cache[key])
    return wrapped


@contextmanager
def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=15)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS plans (code TEXT, day TEXT, payload TEXT, PRIMARY KEY(code,day))")
    db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, time TEXT, code TEXT, category TEXT, state TEXT, payload TEXT)")
    try:
        with db:
            yield db
    finally:
        db.close()


@cached_plan
def daily_plan(code, day, proposed, holding=False):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT payload FROM plans WHERE code=? AND day=?", (code, day)).fetchone()
        if row:
            existing = json.loads(row[0])
            if existing.get("version") == proposed.get("version"):
                return existing
            if holding:
                proposed = dict(proposed, stop=max(proposed["stop"], existing.get("stop",0)))
            db.execute("DELETE FROM plans WHERE code=? AND day=?", (code,day))
        previous = db.execute("SELECT payload FROM plans WHERE code=? AND day<? ORDER BY day DESC LIMIT 1", (code, day)).fetchone()
        plan = dict(proposed, code=code, day=day, holding=holding, created_at=datetime.now().isoformat(timespec="seconds"))
        if previous and holding:
            old = json.loads(previous[0])
            if old.get("holding"):
                plan["stop"] = max(plan["stop"], old.get("stop", 0))
        db.execute("INSERT OR IGNORE INTO plans VALUES (?,?,?)", (code, day, json.dumps(plan, ensure_ascii=False)))
        db.execute("INSERT INTO events(time,code,category,state,payload) VALUES (?,?,?,?,?)",
                   (datetime.now().isoformat(timespec="seconds"),code,"每日计划",day,json.dumps(plan,ensure_ascii=False)))
        return json.loads(db.execute("SELECT payload FROM plans WHERE code=? AND day=?", (code, day)).fetchone()[0])


def record(code, category, state, payload):
    key = (str(DB_PATH),code,category)
    with _memory_lock:
        if _states_cache.get(key) == state:
            return
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT state FROM events WHERE code=? AND category=? ORDER BY id DESC LIMIT 1", (code, category)).fetchone()
            if not previous or previous[0] != state:
                db.execute("INSERT INTO events(time,code,category,state,payload) VALUES (?,?,?,?,?)",
                           (datetime.now().isoformat(timespec="seconds"), code, category, state, json.dumps(payload, ensure_ascii=False)))
        _states_cache[key] = state


def history(limit=100):
    with connect() as db:
        rows = db.execute("SELECT time,code,category,state,payload FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(time=t, code=c, category=k, state=s, payload=json.loads(p)) for t,c,k,s,p in rows]


def reset_plan(code):
    with _memory_lock:
        for key in list(_plans_cache):
            if key[:2] == (str(DB_PATH),code):
                del _plans_cache[key]
        with connect() as db:
            db.execute("DELETE FROM plans WHERE code=?", (code,))
