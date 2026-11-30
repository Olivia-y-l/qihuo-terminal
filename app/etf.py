"""Broad-base ETF flow monitor.

A high ETF volume/amount ratio is a useful proxy for large-scale index buying
(often described as "national team" flow), but public quotes cannot identify
the buyer. The UI must say "疑似" and show the raw evidence.
"""
from __future__ import annotations

import time
from datetime import datetime
from statistics import mean

from . import datasource, store

ETFS = [
    {"code": "sh510300", "name": "沪深300ETF华泰柏瑞", "short": "300ETF华泰", "index": "沪深300", "core": True},
    {"code": "sh510310", "name": "沪深300ETF易方达", "short": "300ETF易方达", "index": "沪深300", "core": True},
    {"code": "sh510330", "name": "沪深300ETF华夏", "short": "300ETF华夏", "index": "沪深300", "core": True},
    {"code": "sz159919", "name": "沪深300ETF嘉实", "short": "300ETF嘉实", "index": "沪深300", "core": True},
    {"code": "sh510050", "name": "上证50ETF华夏", "short": "50ETF华夏", "index": "上证50", "core": True},
    {"code": "sh510500", "name": "中证500ETF南方", "short": "500ETF南方", "index": "中证500", "core": True},
    {"code": "sh512500", "name": "中证500ETF华夏", "short": "500ETF华夏", "index": "中证500", "core": True},
    {"code": "sz159915", "name": "创业板ETF易方达", "short": "创业板ETF", "index": "创业板", "core": False},
    {"code": "sh588000", "name": "科创50ETF华夏", "short": "科创50ETF", "index": "科创50", "core": False},
    {"code": "sz159845", "name": "中证1000ETF华夏", "short": "1000ETF华夏", "index": "中证1000", "core": False},
    {"code": "sh512100", "name": "中证1000ETF南方", "short": "1000ETF南方", "index": "中证1000", "core": False},
]


def _f(v, nd=2):
    if v is None:
        return None
    return round(float(v), nd)


_last_share_save = {}
_profile_cache = {}


def _profile_fraction(code, now):
    """Average fraction of the day's amount traded by HH:MM, from 5-min bars."""
    cached = _profile_cache.get(code)
    if cached and time.time() - cached[0] < 21600:
        profile = cached[1]
    else:
        rows = datasource.get_etf_intraday(code, 5)
        today = now.strftime("%Y-%m-%d")
        by_day = {}
        for row in rows:
            day, tm = row["d"][:10], row["d"][11:16]
            if day == today:
                continue
            by_day.setdefault(day, []).append((tm, row["amount"]))
        fractions = {}
        for bars in by_day.values():
            bars.sort()
            total = sum(a for _, a in bars)
            if total <= 0:
                continue
            cumulative = 0.0
            for tm, amount in bars:
                cumulative += amount
                fractions.setdefault(tm, []).append(cumulative / total)
        profile = {tm: mean(vals) for tm, vals in fractions.items() if vals} if len(by_day) >= 2 else {}
        _profile_cache[code] = (time.time(), profile)
    if not profile:
        return None
    target = now.strftime("%H:%M")
    eligible = [tm for tm in profile if tm <= target]
    if not eligible:
        return None
    return profile[max(eligible)]


def _progress(now):
    t = now.hour * 60 + now.minute + now.second / 60
    if t < 9 * 60 + 30:
        return 0.0
    if t < 11 * 60 + 30:
        return (t - (9 * 60 + 30)) / 240
    if t < 13 * 60:
        return 0.5
    if t < 15 * 60:
        return (120 + (t - 13 * 60)) / 240
    return 1.0


def _session(now):
    t = now.hour * 60 + now.minute
    if now.weekday() >= 5:
        return "休市"
    if t < 9 * 60 + 30:
        return "盘前"
    if t < 11 * 60 + 30:
        return "上午"
    if t < 13 * 60:
        return "午间"
    if t < 15 * 60:
        return "下午"
    return "已收盘"


def is_trading(now=None):
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    t = now.hour * 60 + now.minute
    return (9 * 60 + 30 <= t < 11 * 60 + 30) or (13 * 60 <= t < 15 * 60)


def _score(pace, amount, pct, core):
    if pace <= 0:
        return 0.0
    pace_score = min(40.0, max(0.0, (pace - 1) * 35))
    amount_score = min(20.0, amount / 1e8 * 2)
    price_score = 15.0 if pct >= 0.3 else (10.0 if pct > -0.5 else (5.0 if pct > -1.5 else 0.0))
    return round(min(100.0, pace_score + amount_score + price_score + (8 if core else 0)), 1)


def _status(pace, amount):
    if pace >= 2.0 and amount >= 10e8:
        return "显著放量"
    if pace >= 1.4 and amount >= 5e8:
        return "明显放量"
    if pace >= 1.1 and amount >= 3e8:
        return "温和放量"
    return "正常"


def get_monitor(now=None, sensitivity="保守"):
    now = now or datetime.now()
    progress = _progress(now)
    today = now.strftime("%Y-%m-%d")
    quotes = datasource.get_etf_quotes([e["code"] for e in ETFS])
    share_map = datasource.get_etf_shares([e["code"] for e in ETFS])
    rows = []
    intraday_used = 0
    for etf in ETFS:
        q = quotes.get(etf["code"])
        if not q:
            continue
        price_type = q.get("price_type") or "live"
        prev_close_mode = price_type == "prev_close"
        prev = q.get("prev_close") or 0
        pct = None if prev_close_mode else ((q["last"] / prev - 1) * 100 if prev else 0.0)
        daily = datasource.get_etf_daily(etf["code"], 30)
        hist = [r for r in daily if r["d"] != today][-20:]
        avg_amount = mean([r["amount"] for r in hist]) if hist else 0.0
        amount = 0.0 if prev_close_mode else (q.get("amount") or 0.0)
        fraction = _profile_fraction(etf["code"], now)
        if avg_amount and fraction and progress > 0:
            pace = amount / (avg_amount * fraction)
            baseline = "intraday"
            intraday_used += 1
        else:
            pace = amount / (avg_amount * max(progress, 0.08)) if avg_amount and progress > 0 else 0.0
            baseline = "linear"
        ratio = amount / avg_amount if avg_amount else 0.0
        score = 0.0 if prev_close_mode else _score(pace, amount, pct, etf["core"])
        shares = share_map.get(etf["code"])
        prev_shares = None
        share_chg = None
        if shares:
            # In pre-market the share count is still the previous session's
            # figure.  Do not write it under today's date; otherwise the
            # daily share-change series gets a fake zero-change day.
            if not prev_close_mode:
                stamp = (today, shares)
                if _last_share_save.get(etf["code"]) != stamp:
                    try:
                        store.upsert_etf_shares(etf["code"], today, shares)
                        _last_share_save[etf["code"]] = stamp
                    except Exception:
                        pass
            history = store.get_etf_share_history(etf["code"], 10)
            earlier = next((h for h in history if h["date"] < today and h["shares"] > 0), None)
            if earlier:
                prev_shares = earlier["shares"]
                share_chg = (shares / prev_shares - 1) * 100
            if prev_close_mode:
                share_chg = None
        flags = []
        if not prev_close_mode and pct is not None:
            if pct <= -1.5 and pace >= 1.5:
                flags.append("放量下跌")
            elif pct >= 0.5 and pace >= 1.5:
                flags.append("放量上涨")
            if avg_amount and amount > avg_amount and progress < 0.6:
                flags.append("半日量超日均")
        rows.append({
            "code": etf["code"], "name": etf["name"], "short": etf["short"],
            "index": etf["index"], "core": etf["core"],
            "price": _f(q["last"], 3), "pct": _f(pct), "amount": _f(amount, 0),
            "amount_yi": None if prev_close_mode else _f(amount / 1e8, 2),
            "avg_amount_yi": _f(avg_amount / 1e8, 2),
            "pace": _f(pace), "ratio": _f(ratio),
            "baseline": baseline,
            "score": score,
            "status": "盘前·昨收" if prev_close_mode else _status(pace, amount),
            "price_type": price_type, "source": q.get("source") or "sina",
            "shares": shares,
            "shares_yi": _f(shares / 1e8, 2) if shares else None,
            "prev_shares": prev_shares,
            "share_chg_pct": None if prev_close_mode else (_f(share_chg, 2) if share_chg is not None else None),
            "flag": " / ".join(flags),
            "time": q.get("time") or "",
        })

    core = [r for r in rows if r["core"]]
    core_amount = sum(r["amount"] or 0 for r in core)
    core_avg = sum((r["avg_amount_yi"] or 0) * 1e8 for r in core)
    core_pcts = [r["pct"] for r in core if r["pct"] is not None]
    core_pct = mean(core_pcts) if core_pcts else None
    breadth = sum(1 for r in core
                  if (r["pace"] or 0) >= 1.4 and (r["amount"] or 0) >= 5e8
                  and r["pct"] is not None and r["pct"] > -1.0)
    hs300 = [r for r in rows if r["index"] == "沪深300"]
    hs300_amount = sum(r["amount"] or 0 for r in hs300)
    hs300_avg = sum((r["avg_amount_yi"] or 0) * 1e8 for r in hs300)
    hs300_pcts = [r["pct"] for r in hs300 if r["pct"] is not None]
    hs300_pct = mean(hs300_pcts) if hs300_pcts else None
    hs300_shares = sum(r["shares"] or 0 for r in hs300)
    hs_prev = [r["prev_shares"] for r in hs300]
    hs300_share_chg = None
    if hs300 and len(hs_prev) == len(hs300) and all(hs_prev):
        hs300_share_chg = (hs300_shares / sum(hs_prev) - 1) * 100
    max_score = max([r["score"] for r in rows] or [0])
    ratio = core_amount / core_avg if core_avg else 0.0
    hs300_ratio = hs300_amount / hs300_avg if hs300_avg else 0.0
    trading_now = is_trading(now)

    if not rows:
        data_state = "empty"
    elif not trading_now and all(r.get("price_type") == "prev_close" for r in rows):
        data_state = "prev_close"
    elif any(r.get("price_type") != "live" for r in rows):
        data_state = "delayed"
    else:
        data_state = "live" if trading_now else "closed"

    if data_state == "empty":
        signal = "数据未更新"
    elif data_state == "prev_close":
        signal = "盘前/休市"
    elif data_state == "delayed":
        signal = "数据延迟"
    else:
        if sensitivity == "敏感":
            need_breadth, pct_floor, ratio_floor = 2, -1.2, 1.10
        elif sensitivity == "标准":
            need_breadth, pct_floor, ratio_floor = 2, -0.8, 1.15
        else:
            need_breadth, pct_floor, ratio_floor = 3, -0.5, 1.20
        if breadth >= need_breadth and core_pct is not None and core_pct > pct_floor and ratio >= ratio_floor:
            signal = "疑似国家队批量进场"
        elif breadth >= 2:
            signal = "宽基 ETF 同步放量"
        elif max_score >= 75:
            signal = "单只 ETF 异常放量"
        else:
            signal = "正常"
        if signal == "正常" and max_score >= 55:
            signal = "单只放量，未形成批量"

    no_live = data_state in ("prev_close", "empty")
    if data_state == "prev_close":
        summary = "盘前/休市，暂无当日成交；显示最近收盘价与最新份额。"
    elif data_state == "empty":
        summary = "行情源未返回 ETF 数据。"
    else:
        pct_text = "—" if core_pct is None else f"{core_pct:+.2f}%"
        summary = (
            f"核心宽基合计成交 {core_amount / 1e8:.1f} 亿，20 日均额 {core_avg / 1e8:.1f} 亿，"
            f"量能 {ratio:.2f} 倍；{breadth} 只同步放量；平均涨跌 {pct_text}。"
        )
        if data_state == "delayed":
            summary += " 当前包含延迟/备用行情，暂停触发信号。"
    if hs300_shares:
        summary += f" 300ETF 份额 {hs300_shares / 1e8:.1f} 亿份"
        if data_state == "prev_close":
            summary += "（盘前最新记录）"
        elif hs300_share_chg is not None:
            summary += f"（较上次 {hs300_share_chg:+.2f}%）"
        else:
            summary += "（份额首日记录）"
    national_team = signal == "疑似国家队批量进场"
    share_confirm = bool(hs300_share_chg is not None and hs300_share_chg > 0.2)
    if national_team:
        summary += f" 份额确认：{'是' if share_confirm else ('待记录' if hs300_share_chg is None else '否')}。"
    return {
        "as_of": now.strftime("%Y-%m-%d %H:%M:%S"),
        "session": _session(now),
        "is_trading": trading_now,
        "progress_pct": round(progress * 100, 1),
        "data_state": data_state,
        "signal": signal,
        "national_team": national_team,
        "share_confirm": share_confirm,
        "sensitivity": sensitivity,
        "baseline": "none" if no_live or not rows else ("intraday" if intraday_used == len(rows) else ("mixed" if intraday_used else "linear")),
        "max_score": max_score,
        "summary": summary,
        "breadth": breadth,
        "core": {
            "amount_yi": None if no_live else _f(core_amount / 1e8, 2),
            "avg_amount_yi": _f(core_avg / 1e8, 2),
            "ratio": None if no_live else _f(ratio),
            "avg_pct": None if no_live else _f(core_pct),
            "breadth": breadth,
            "hs300_amount_yi": None if no_live else _f(hs300_amount / 1e8, 2),
            "hs300_avg_amount_yi": _f(hs300_avg / 1e8, 2),
            "hs300_ratio": None if no_live else _f(hs300_ratio),
            "hs300_avg_pct": None if no_live else _f(hs300_pct),
            "hs300_shares_yi": _f(hs300_shares / 1e8, 2) if hs300_shares else None,
            "hs300_share_chg_pct": None if data_state == "prev_close" else (_f(hs300_share_chg, 2) if hs300_share_chg is not None else None),
        },
        "rows": rows,
        "share_note": "份额来自腾讯行情，按接入日起逐日记录；首日没有变化对比。",
        "disclaimer": "ETF 放量只能作为资金异动代理，无法确认交易主体；“国家队”是推断，不是事实。",
    }


def close_line(now=None):
    try:
        d = get_monitor(now)
        c = d["core"]
        if c.get("amount_yi") is None or c.get("ratio") is None:
            return "ETF: 暂无当日成交数据。"
        return (f"ETF: 核心宽基合计成交 {c['amount_yi']:.1f} 亿，20 日均额 {c['avg_amount_yi']:.1f} 亿，"
                f"量能 {c['ratio']:.2f} 倍，{c['breadth']} 只同步放量。")
    except Exception:
        return ""
