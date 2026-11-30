"""Multi-contract, in-sample/out-of-sample backtest with costs."""
from __future__ import annotations

from . import datasource, engine

DEFAULT_SYMBOLS = ["IM0", "IF0", "IC0", "IH0", "SC0", "RB0", "CU0", "AU0"]


def _summary(result):
    if not result:
        return None
    keys = (
        "n", "hits", "hit_rate", "ci_low", "ci_high", "net_avg", "gross_avg",
        "net_win_rate", "max_drawdown_pct", "coverage90", "coverage70",
        "long_hit_rate", "short_hit_rate", "base_up_rate", "base_down_rate",
        "small_sample", "first_date", "last_date",
    )
    return {k: result.get(k) for k in keys}


def _aggregate(parts, include_drawdown=False, trades=None):
    parts = [p for p in parts if p and p.get("n")]
    if not parts:
        return None
    total = sum(p["n"] for p in parts)
    hits = sum(int(p.get("hits") or 0) for p in parts)

    def wavg(key):
        vals = [(p.get(key), p["n"]) for p in parts if p.get(key) is not None]
        if not vals:
            return None
        return round(sum(v * n for v, n in vals) / sum(n for _, n in vals), 3)

    ci_low, ci_high = engine._wilson(hits, total)
    out = {
        "n": total,
        "hits": hits,
        "hit_rate": round(hits / total * 100, 1) if total else None,
        "ci_low": ci_low, "ci_high": ci_high,
        "net_avg": wavg("net_avg"),
        "gross_avg": wavg("gross_avg"),
        "net_win_rate": wavg("net_win_rate"),
        "coverage90": wavg("coverage90"),
        "coverage70": wavg("coverage70"),
        "long_hit_rate": wavg("long_hit_rate"),
        "short_hit_rate": wavg("short_hit_rate"),
        "base_up_rate": wavg("base_up_rate"),
        "base_down_rate": wavg("base_down_rate"),
    }
    if include_drawdown and trades:
        trades = sorted(trades, key=lambda t: t["date"])
        equity = 0.0
        peak = 0.0
        max_dd = 0.0
        curve = []
        for t in trades:
            equity += float(t.get("net_pct") or 0)
            peak = max(peak, equity)
            max_dd = min(max_dd, equity - peak)
            curve.append({"date": t["date"], "cum_pct": round(equity, 3)})
        out["max_drawdown_pct"] = round(-max_dd, 2)
        out["equity"] = curve
    return out


def run(symbols, horizon=3, split=0.7, cost_bps=10.0):
    codes = [s for s in symbols if s in datasource.BY_CODE][:12]
    if not codes:
        codes = DEFAULT_SYMBOLS
    split = max(0.5, min(0.9, float(split)))
    horizon = max(1, min(20, int(horizon)))
    cost_bps = max(0.0, min(100.0, float(cost_bps)))

    per_symbol = []
    test_trades = []
    for code in codes:
        inst = datasource.BY_CODE[code]
        try:
            kline = datasource.get_kline(code, 220)
            n = len(kline)
            split_idx = int(n * split)
            train = engine.backtest(
                kline, horizon=horizon, start_index=64,
                end_index=max(65, split_idx - horizon), cost_bps=cost_bps,
                include_trades=False,
            )
            test = engine.backtest(
                kline, horizon=horizon, start_index=split_idx,
                end_index=n - horizon, cost_bps=cost_bps, include_trades=True,
            )
            if test and test.get("trades"):
                for t in test["trades"]:
                    test_trades.append({**t, "code": code, "name": inst["name"]})
            per_symbol.append({
                "code": code, "name": inst["name"], "short": inst["short"],
                "rows": n,
                "train": _summary(train),
                "test": _summary(test),
            })
        except Exception as exc:
            per_symbol.append({
                "code": code, "name": inst["name"], "short": inst["short"],
                "rows": 0, "error": str(exc)[:120],
                "train": None, "test": None,
            })

    train_parts = [p["train"] for p in per_symbol if p.get("train")]
    test_parts = [p["test"] for p in per_symbol if p.get("test")]
    return {
        "params": {"symbols": codes, "horizon": horizon, "split": split, "cost_bps": cost_bps},
        "per_symbol": per_symbol,
        "aggregate": {
            "train": _aggregate(train_parts),
            "test": _aggregate(test_parts, include_drawdown=True, trades=test_trades),
        },
        "note": (
            "样本外=后 30%，信号只用当日及之前数据；净期望按每笔等权、扣除双边成本（bps）计算，"
            "单位是百分比，不是复利；最大回撤由样本外交易按日期累加得到。"
        ),
    }
