"""SQLite persistence for alerts, seen news and one-off scheduler keys."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = DATA_DIR / "qihuo.db"

_lock = threading.Lock()
_conn = sqlite3.connect(DB_PATH, check_same_thread=False)
_conn.row_factory = sqlite3.Row
_conn.execute("PRAGMA journal_mode=WAL")
_conn.execute("PRAGMA busy_timeout=3000")
_conn.executescript(
    """
    CREATE TABLE IF NOT EXISTS alerts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT NOT NULL,
        kind TEXT NOT NULL,
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        direction TEXT DEFAULT '',
        strength INTEGER DEFAULT 0,
        payload TEXT DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS seen_news (
        id TEXT PRIMARY KEY,
        ts TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sent_keys (
        key TEXT PRIMARY KEY,
        ts TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS etf_shares (
        code TEXT NOT NULL,
        date TEXT NOT NULL,
        shares REAL NOT NULL,
        ts TEXT NOT NULL,
        PRIMARY KEY (code, date)
    );
    CREATE TABLE IF NOT EXISTS exchange_daily (
        market TEXT NOT NULL,
        symbol TEXT NOT NULL,
        date TEXT NOT NULL,
        open REAL, high REAL, low REAL, close REAL,
        volume REAL, open_interest REAL, turnover REAL,
        settle REAL, pre_settle REAL, variety TEXT,
        PRIMARY KEY (symbol, date)
    );
    CREATE TABLE IF NOT EXISTS continuous_daily (
        code TEXT NOT NULL,
        date TEXT NOT NULL,
        close_adj REAL NOT NULL,
        ret REAL NOT NULL,
        open_interest REAL,
        volume REAL,
        contract TEXT,
        PRIMARY KEY (code, date)
    );
    CREATE TABLE IF NOT EXISTS carry_daily (
        code TEXT NOT NULL,
        date TEXT NOT NULL,
        carry REAL,
        near_contract TEXT,
        far_contract TEXT,
        months REAL,
        PRIMARY KEY (code, date)
    );
    CREATE TABLE IF NOT EXISTS paper_targets (
        date TEXT NOT NULL,
        code TEXT NOT NULL,
        weight REAL NOT NULL,
        gross REAL,
        mode TEXT,
        created_at TEXT,
        PRIMARY KEY (date, code)
    );
    CREATE INDEX IF NOT EXISTS idx_alerts_id ON alerts(id);
    """
)
_conn.commit()


def is_news_seen(news_id: str) -> bool:
    with _lock:
        row = _conn.execute("SELECT 1 FROM seen_news WHERE id = ?", (str(news_id),)).fetchone()
    return row is not None


def mark_news_seen(ids):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _lock:
        _conn.executemany(
            "INSERT OR IGNORE INTO seen_news(id, ts) VALUES(?, ?)",
            [(str(i), now) for i in ids if i],
        )
        _conn.commit()


def mark_once(key: str) -> bool:
    """Return True only the first time this key is seen (used for close reminders)."""
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _lock:
        try:
            _conn.execute("INSERT INTO sent_keys(key, ts) VALUES(?, ?)", (key, now))
            _conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False


def save_alert(kind, title, content, direction="", strength=0, payload=None) -> int:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    blob = json.dumps(payload, ensure_ascii=False, default=str) if payload else ""
    with _lock:
        cur = _conn.execute(
            "INSERT INTO alerts(ts, kind, title, content, direction, strength, payload) VALUES(?,?,?,?,?,?,?)",
            (ts, kind, title, content, direction, int(strength or 0), blob),
        )
        _conn.commit()
        return int(cur.lastrowid)


def list_alerts(limit=50):
    with _lock:
        rows = _conn.execute(
            "SELECT id, ts, kind, title, content, direction, strength, payload "
            "FROM alerts ORDER BY id DESC LIMIT ?",
            (max(1, min(200, int(limit))),),
        ).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        try:
            item["payload"] = json.loads(item["payload"]) if item["payload"] else None
        except (TypeError, ValueError):
            item["payload"] = None
        out.append(item)
    return out


def latest_alert_id() -> int:
    with _lock:
        row = _conn.execute("SELECT COALESCE(MAX(id), 0) AS m FROM alerts").fetchone()
    return int(row["m"] if row else 0)


def latest_continuous_date():
    """Latest stored trading date in the adjusted continuous series."""
    with _lock:
        row = _conn.execute("SELECT MAX(date) AS d FROM continuous_daily").fetchone()
    return row["d"] if row and row["d"] else None


def latest_paper_date():
    with _lock:
        row = _conn.execute("SELECT MAX(date) AS d FROM paper_targets").fetchone()
    return row["d"] if row and row["d"] else None


def count_alerts_after(after_id=0) -> int:
    """Count alerts newer than a client-local read cursor.

    The cursor is stored only in the browser.  This endpoint does not persist
    who read what, so two browsers keep independent read states.
    """
    try:
        after = max(0, int(after_id))
    except (TypeError, ValueError):
        after = 0
    with _lock:
        row = _conn.execute(
            "SELECT COUNT(*) AS n FROM alerts WHERE id > ?", (after,)
        ).fetchone()
    return int(row["n"] if row else 0)


def recent_news(minutes=90, limit=100):
    """Recent news alert contents, used for event de-duplication."""
    cutoff = datetime.now() - timedelta(minutes=minutes)
    with _lock:
        rows = _conn.execute(
            "SELECT content, ts FROM alerts WHERE kind = 'news' ORDER BY id DESC LIMIT ?",
            (max(1, min(300, int(limit))),),
        ).fetchall()
    out = []
    for row in rows:
        try:
            ts = datetime.strptime(row["ts"], "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            continue
        if ts >= cutoff:
            out.append(row["content"])
    return out


def upsert_etf_shares(code: str, date: str, shares: float):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _lock:
        _conn.execute(
            "INSERT OR REPLACE INTO etf_shares(code, date, shares, ts) VALUES(?, ?, ?, ?)",
            (code, date, float(shares), now),
        )
        _conn.commit()


def get_etf_share_history(code: str, limit=10):
    with _lock:
        rows = _conn.execute(
            "SELECT date, shares FROM etf_shares WHERE code = ? ORDER BY date DESC LIMIT ?",
            (code, max(1, min(120, int(limit)))),
        ).fetchall()
    return [{"date": r["date"], "shares": float(r["shares"])} for r in rows]


def prune(keep_alerts=800, keep_news_days=30):
    with _lock:
        _conn.execute(
            "DELETE FROM alerts WHERE id NOT IN (SELECT id FROM alerts ORDER BY id DESC LIMIT ?)",
            (keep_alerts,),
        )
        _conn.execute(
            "DELETE FROM seen_news WHERE ts < datetime('now', ?)",
            (f"-{keep_news_days} days",),
        )
        _conn.execute(
            "DELETE FROM sent_keys WHERE ts < datetime('now', ?)",
            (f"-{keep_news_days} days",),
        )
        _conn.commit()


def save_exchange_rows(rows):
    if not rows:
        return
    with _lock:
        _conn.executemany(
            "INSERT OR REPLACE INTO exchange_daily(market,symbol,date,open,high,low,close,volume,open_interest,turnover,settle,pre_settle,variety) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(r.get("market"), r.get("symbol"), r.get("date"), r.get("open"), r.get("high"),
              r.get("low"), r.get("close"), r.get("volume"), r.get("open_interest"),
              r.get("turnover"), r.get("settle"), r.get("pre_settle"), r.get("variety"))
             for r in rows],
        )
        _conn.commit()


def clear_continuous(code):
    with _lock:
        _conn.execute("DELETE FROM continuous_daily WHERE code = ?", (code,))
        _conn.commit()


def save_continuous_rows(code, rows):
    if not rows:
        return
    with _lock:
        _conn.executemany(
            "INSERT OR REPLACE INTO continuous_daily(code,date,close_adj,ret,open_interest,volume,contract) "
            "VALUES(?,?,?,?,?,?,?)",
            [(code, r["date"], r["close_adj"], r["ret"], r.get("open_interest"),
              r.get("volume"), r.get("contract")) for r in rows],
        )
        _conn.commit()


def get_continuous(code, limit=10000):
    with _lock:
        rows = _conn.execute(
            "SELECT date, close_adj, ret, open_interest, volume, contract FROM continuous_daily "
            "WHERE code = ? ORDER BY date ASC LIMIT ?",
            (code, int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


def save_carry_rows(code, rows):
    if not rows:
        return
    with _lock:
        _conn.executemany(
            "INSERT OR REPLACE INTO carry_daily(code,date,carry,near_contract,far_contract,months) VALUES(?,?,?,?,?,?)",
            [(code, r["date"], r.get("carry"), r.get("near_contract"),
              r.get("far_contract"), r.get("months")) for r in rows],
        )
        _conn.commit()


def clear_carry(code):
    with _lock:
        _conn.execute("DELETE FROM carry_daily WHERE code = ?", (code,))
        _conn.commit()


def get_carry(code, limit=10000):
    with _lock:
        rows = _conn.execute(
            "SELECT date, carry, near_contract, far_contract, months FROM carry_daily "
            "WHERE code = ? ORDER BY date ASC LIMIT ?",
            (code, int(limit)),
        ).fetchall()
    return [dict(r) for r in rows]


def save_paper_targets(date, weights, gross=0.0, mode="xs_mom"):
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _lock:
        _conn.execute("DELETE FROM paper_targets WHERE date = ?", (date,))
        _conn.executemany(
            "INSERT INTO paper_targets(date,code,weight,gross,mode,created_at) VALUES(?,?,?,?,?,?)",
            [(date, str(code), float(w), float(gross), mode, now) for code, w in weights.items()],
        )
        _conn.commit()


def get_paper_targets(limit=2000):
    with _lock:
        rows = _conn.execute(
            "SELECT date, code, weight, gross, mode, created_at FROM paper_targets ORDER BY date ASC LIMIT ?",
            (int(limit),),
        ).fetchall()
    return [dict(r) for r in rows]
