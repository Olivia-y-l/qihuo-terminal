"""Daily close update and catch-up of missed exchange sessions.

The scheduler normally calls ``update_daily`` once per trading day.  If the
machine was off for several days, ``catch_up`` fills every missing weekday
from the last stored continuous date before rebuilding continuous/carry and
re-running the strategy.
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta

from app import research, store

log = logging.getLogger("qihuo.updater")
_update_lock = threading.Lock()


def _previous_weekday(d):
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _last_completed_day(now=None):
    now = now or datetime.now()
    d = now.date()
    d = _previous_weekday(d)
    # Before the close, the current session is not final yet.
    if now.hour * 60 + now.minute < 15 * 60 + 30:
        d = _previous_weekday(d - timedelta(days=1))
    return d


def _weekdays(start, end):
    cur = start
    out = []
    while cur <= end:
        if cur.weekday() < 5:
            out.append(cur)
        cur += timedelta(days=1)
    return out


def _persist_research_targets(result):
    """Save latest target and fill any gaps inside the existing paper window."""
    latest = result.get("latest") or {}
    latest_date = latest.get("date")
    history = result.get("weight_history") or {}
    existing = {r["date"] for r in store.get_paper_targets(10000)}
    saved = []
    if not existing:
        # Fresh paper book: start at the latest signal, do not fabricate history.
        if latest.get("weights"):
            store.save_paper_targets(latest_date, latest["weights"],
                                     latest.get("gross", 0), "xs_mom")
            saved.append(latest_date)
        return latest, saved
    first_paper = min(existing)
    for d in sorted(history):
        if d < first_paper or (latest_date and d > latest_date) or d in existing:
            continue
        weights = history[d]
        gross = round(sum(abs(v) for v in weights.values()), 3)
        store.save_paper_targets(d, weights, gross, "xs_mom")
        saved.append(d)
    return latest, saved


def catch_up(target_date=None):
    """Fill all missing weekdays through target_date.

    Returns a machine-readable status.  A lock prevents the startup task,
    the 15:30 scheduler and a manual button from fetching concurrently.
    """
    if not _update_lock.acquire(blocking=False):
        return {"ok": False, "reason": "已有数据更新任务在运行"}
    try:
        today = datetime.now().date()
        target = target_date or _last_completed_day()
        if isinstance(target, datetime):
            target = target.date()
        if target > today:
            target = today
        target = _previous_weekday(target)

        last_text = store.latest_continuous_date()
        if not last_text:
            return {"ok": False, "reason": "没有连续合约基准，请先运行 build_history.py"}
        last = date.fromisoformat(str(last_text)[:10])
        if last >= target:
            result = research.run(mode="xs_mom", include_weights=True)
            _, saved = _persist_research_targets(result)
            return {"ok": True, "updated": False, "reason": "数据已是最新",
                    "last_data": last.isoformat(), "target": target.isoformat(),
                    "targets_saved": saved}

        start = last + timedelta(days=1)
        missing = _weekdays(start, target)
        if not missing:
            return {"ok": True, "updated": False, "reason": "没有需要补的交易日",
                    "last_data": last.isoformat(), "target": target.isoformat()}

        import build_carry
        import build_history

        log.info("catch-up %s -> %s (%s weekdays)", start, target, len(missing))
        build_history.fetch_cffex(start, target, workers=4)
        build_history.fetch_akshare_market("SHFE", start, target,
                                           build_history.SHFE_VARIETIES)
        build_history.fetch_akshare_market("INE", start, target,
                                           build_history.INE_VARIETIES)
        build_history.build_continuous()
        build_carry.build()

        new_last = store.latest_continuous_date()
        result = research.run(mode="xs_mom", include_weights=True)
        latest, saved = _persist_research_targets(result)
        advanced = bool(new_last and new_last != last_text)
        return {
            "ok": True,
            "updated": advanced,
            "from": start.isoformat(),
            "to": target.isoformat(),
            "weekdays": len(missing),
            "last_data": new_last,
            "targets_saved": saved,
            "latest": latest,
        }
    except Exception as exc:
        log.exception("data catch-up failed")
        return {"ok": False, "error": str(exc)[:300]}
    finally:
        _update_lock.release()


def update_daily(day=None):
    """Backward-compatible entry point used by the scheduler/manual button."""
    return catch_up(target_date=day)
