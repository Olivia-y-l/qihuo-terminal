"""Paper tracking from stored daily target weights."""
from __future__ import annotations

import math
from bisect import bisect_right

from . import store


def snapshot(cost_bps=5.0):
    rows = store.get_paper_targets(5000)
    if not rows:
        return {"ok": True, "days": 0, "pending": 0, "note": "还没有记录目标仓位。运行一次「策略研究」后开始跟踪。"}
    by_date = {}
    modes_by_date = {}
    codes = set()
    for row in rows:
        by_date.setdefault(row["date"], {})[row["code"]] = float(row["weight"])
        modes_by_date.setdefault(row["date"], row.get("mode") or "xs_mom")
        codes.add(row["code"])

    returns_by_code = {}
    all_dates = set()
    for code in codes:
        history = store.get_continuous(code)
        mapping = {r["date"]: float(r["ret"]) for r in history}
        returns_by_code[code] = mapping
        all_dates.update(mapping.keys())
    all_dates = sorted(all_dates)
    if not all_dates:
        return {"ok": True, "days": 0, "pending": 0, "note": "还没有可结算的连续合约数据。"}

    equity = 1.0
    curve = []
    daily = []
    prev_weights = {}
    pending = 0
    start = None
    for target_date in sorted(by_date):
        idx = bisect_right(all_dates, target_date)
        if idx >= len(all_dates):
            pending += 1
            continue
        next_date = all_dates[idx]
        weights = by_date[target_date]
        gross_ret = sum(w * returns_by_code.get(code, {}).get(next_date, 0.0)
                        for code, w in weights.items())
        turnover = sum(abs(w - prev_weights.get(code, 0.0))
                       for code, w in weights.items())
        turnover += sum(abs(w) for code, w in prev_weights.items() if code not in weights)
        net_ret = gross_ret - turnover * cost_bps / 10000.0
        equity *= 1 + net_ret
        daily.append(net_ret)
        curve.append({"date": next_date, "value": round(equity, 6)})
        if start is None:
            start = target_date
        prev_weights = weights

    if not daily:
        latest_date = max(by_date)
        return {
            "ok": True, "days": 0, "pending": pending,
            "mode": modes_by_date.get(latest_date),
            "latest": {"date": latest_date, "weights": by_date[latest_date]},
            "note": "已记录目标仓位，等待下一交易日数据结算。",
        }

    series = daily
    mean = sum(series) / len(series)
    var = sum((x - mean) ** 2 for x in series) / max(1, len(series) - 1)
    vol = math.sqrt(var) * math.sqrt(252)
    years = len(series) / 252
    ann_ret = equity ** (1 / years) - 1 if years > 0 else 0.0
    peak = 1.0
    max_dd = 0.0
    for point in curve:
        peak = max(peak, point["value"])
        max_dd = min(max_dd, point["value"] / peak - 1)
    return {
        "ok": True,
        "start": start,
        "last": curve[-1]["date"],
        "days": len(series),
        "pending": pending,
        "cum_return_pct": round((equity - 1) * 100, 2),
        "ann_return_pct": round(ann_ret * 100, 2),
        "ann_vol_pct": round(vol * 100, 2),
        "sharpe": round(ann_ret / vol, 2) if vol > 0 else None,
        "max_drawdown_pct": round(max_dd * 100, 2),
        "equity": curve,
        "mode": modes_by_date.get(max(by_date)),
        "latest": {"date": max(by_date), "weights": by_date[max(by_date)]},
        "note": "纸面模拟：目标权重在下一交易日生效，收益按复权连续合约计算；含单边成本，不含滑点/保证金，不构成投资建议。",
    }
