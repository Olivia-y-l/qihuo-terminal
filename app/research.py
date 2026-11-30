"""Long-history portfolio research.

The default strategy is cross-sectional 12-month momentum.  It ranks the
liquid CFFEX/SHFE/INE contracts by risk-adjusted 220/240/260-day return,
goes long the strongest and short the weakest (with half risk on the short
leg), smooths the score, caps single-name weight, and targets 10% annual
portfolio volatility with a shrunk 90-day covariance matrix.  Signals use
data through close t and are applied to t+1.  Costs are charged on turnover.

The older time-series momentum / carry modes are kept for comparison.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import datasource, store

DEFAULT_SYMBOLS = ["IM0", "IF0", "IC0", "IH0", "SC0", "RB0", "CU0", "AU0"]
XS_HORIZONS = (220, 240, 260)
XS_SHORT_SCALE = 0.5
XS_SMOOTH = 5
XS_MAX_WEIGHT = 0.30
XS_COV_WINDOW = 90
XS_SHRINK = 0.35
MODES = ("xs_mom", "momentum", "carry", "combo", "filter", "ensemble")


def _load(symbols):
    closes = {}
    sources = {}
    carry_map = {}
    for code in symbols:
        try:
            adjusted = store.get_continuous(code)
            if len(adjusted) >= 250:
                frame = pd.DataFrame(adjusted)
                frame["d"] = pd.to_datetime(frame["date"])
                frame = frame.drop_duplicates("d").set_index("d").sort_index()
                closes[code] = frame["close_adj"].astype(float)
                sources[code] = "exchange_roll_adjusted"
                carry_rows = store.get_carry(code)
                if carry_rows:
                    cframe = pd.DataFrame(carry_rows)
                    cframe["d"] = pd.to_datetime(cframe["date"])
                    cframe = cframe.drop_duplicates("d").set_index("d").sort_index()
                    carry_map[code] = cframe["carry"].astype(float)
                continue
            rows = datasource.get_kline(code, 5000)
            frame = pd.DataFrame(rows)
            frame["d"] = pd.to_datetime(frame["d"])
            frame = frame.drop_duplicates("d").set_index("d").sort_index()
            closes[code] = frame["c"].astype(float)
            sources[code] = "sina_main_continuous"
        except Exception:
            continue
    if not closes:
        raise ValueError("没有可用的历史数据")
    close = pd.DataFrame(closes).sort_index()
    carry = pd.DataFrame(carry_map).sort_index().reindex(close.index) if carry_map else pd.DataFrame(index=close.index)
    if all(v == "exchange_roll_adjusted" for v in sources.values()):
        source = "exchange_roll_adjusted"
    elif any(v == "exchange_roll_adjusted" for v in sources.values()):
        source = "mixed"
    else:
        source = "sina_main_continuous"
    return close, close.pct_change(fill_method=None), carry, source


def _metrics(returns):
    if returns is None or len(returns) < 20:
        return None
    equity = (1 + returns).cumprod()
    years = len(returns) / 252
    ann_ret = float(equity.iloc[-1] ** (1 / years) - 1) if years > 0 else 0.0
    ann_vol = float(returns.std() * math.sqrt(252))
    sharpe = ann_ret / ann_vol if ann_vol > 0 else None
    drawdown = equity / equity.cummax() - 1
    max_dd = float(drawdown.min())
    calmar = ann_ret / abs(max_dd) if max_dd < 0 else None
    return {
        "days": int(len(returns)),
        "ann_return_pct": round(ann_ret * 100, 2),
        "ann_vol_pct": round(ann_vol * 100, 2),
        "sharpe": round(sharpe, 2) if sharpe is not None else None,
        "max_drawdown_pct": round(max_dd * 100, 2),
        "calmar": round(calmar, 2) if calmar is not None else None,
        "win_rate_pct": round(float((returns > 0).mean() * 100), 1),
        "total_return_pct": round(float(equity.iloc[-1] - 1) * 100, 2),
    }


def _zscore_xs(frame, clip=2.5):
    mean = frame.mean(axis=1, skipna=True)
    std = frame.std(axis=1, skipna=True).replace(0, np.nan)
    return frame.sub(mean, axis=0).div(std, axis=0).clip(-clip, clip)


def _xs_scores(close, vol, horizons, short_scale=XS_SHORT_SCALE, smooth=XS_SMOOTH):
    logp = np.log(close.where(close > 0))
    parts = []
    for lb in horizons:
        raw = logp - logp.shift(lb)
        z = raw / (vol * math.sqrt(lb / 252.0)).replace(0, np.nan)
        parts.append(_zscore_xs(z))
    score = sum(parts) / len(parts)
    # Commodity short leg is deliberately half-sized: short squeezes and
    # roll costs are worse than on the long side, and the long leg has been
    # the more persistent source of return.
    score = score.clip(lower=0) + float(short_scale) * score.clip(upper=0)
    if smooth and smooth > 1:
        score = score.ewm(span=smooth, adjust=False, min_periods=1).mean()
    return score


def _cap_weights(weights, cap_frac):
    """Cap each name at cap_frac of gross and redistribute the excess."""
    if not cap_frac or cap_frac <= 0:
        return weights
    w = weights.copy()
    for _ in range(12):
        gross = w.abs().sum(axis=1)
        cap = gross * cap_frac
        over = w.abs().sub(cap, axis=0).clip(lower=0)
        if float(over.to_numpy().sum()) < 1e-12:
            break
        w = w.clip(-cap, cap, axis=0)
        free = w.abs().lt(cap - 1e-12, axis=0)
        denom = w.abs().where(free).sum(axis=1).replace(0, np.nan)
        add = (w.abs().where(free).div(denom, axis=0)
               .mul(over.sum(axis=1).fillna(0.0), axis=0).fillna(0.0))
        w = w + np.sign(w).fillna(0.0) * add
    return w


def _cov_target(weights, ret, window=XS_COV_WINDOW, shrink=XS_SHRINK,
                target_vol=0.10, max_leverage=2.0):
    """Scale weights to an ex-ante volatility target with a shrunk covariance."""
    R = ret.fillna(0.0)
    cov = R.rolling(window, min_periods=max(20, window // 2)).cov()
    out = pd.DataFrame(np.nan, index=weights.index, columns=weights.columns)
    for d in weights.index:
        w = weights.loc[d].dropna()
        if w.empty or float(w.abs().sum()) < 1e-9:
            continue
        try:
            c = cov.loc[d].reindex(index=w.index, columns=w.index)
            c = c.fillna(0.0).to_numpy(dtype=float)
            c = (1.0 - shrink) * c + shrink * np.diag(np.diag(c))
            c = c + np.eye(len(w)) * 1e-10
            vec = w.to_numpy(dtype=float)
            var = float(vec @ c @ vec)
            if not np.isfinite(var) or var <= 0:
                continue
            sig_ann = math.sqrt(var) * math.sqrt(252.0)
            k = min(target_vol / sig_ann,
                    max_leverage / max(float(np.abs(vec).sum()), 1e-9))
            out.loc[d, w.index] = vec * k
        except Exception:
            continue
    return out


def _risk_contrib(weights, ret, window=XS_COV_WINDOW, shrink=XS_SHRINK):
    d = weights.index[-1]
    w = weights.loc[d].dropna()
    if w.empty:
        return {}, None
    try:
        cov = ret.fillna(0.0).rolling(window, min_periods=max(20, window // 2)).cov()
        c = cov.loc[d].reindex(index=w.index, columns=w.index).fillna(0.0).to_numpy(dtype=float)
        c = (1.0 - shrink) * c + shrink * np.diag(np.diag(c))
        vec = w.to_numpy(dtype=float)
        var = float(vec @ c @ vec)
        if not np.isfinite(var) or var <= 0:
            return {}, None
        rc = vec * (c @ vec) / var
        out = {code: round(float(value), 3) for code, value in zip(w.index, rc)}
        return out, round(float(np.max(np.abs(rc))), 3)
    except Exception:
        return {}, None


def _raw_weights(close, ret, carry, vol, lookback, target_vol, mode):
    if mode == "ensemble":
        parts = []
        for lb in (20, 40, 60, 120):
            part, _ = _raw_weights(close, ret, carry, vol, lb, target_vol, "combo")
            parts.append(part)
        avg = sum(parts) / len(parts)
        return avg, avg.notna()
    mom = close.pct_change(lookback, fill_method=None)
    mom_signal = np.sign(mom)
    carry_signal = np.sign(carry)
    if mode == "carry":
        signal = carry_signal
        active = carry_signal.notna() & vol.notna()
    elif mode == "combo":
        signal = mom_signal.where(carry_signal.isna(), 0.5 * mom_signal + 0.5 * carry_signal)
        active = signal.notna() & vol.notna()
    elif mode == "filter":
        agree = carry_signal.isna() | (carry_signal == mom_signal)
        signal = mom_signal.where(agree, 0.0)
        active = signal.notna() & vol.notna()
    else:
        signal = mom_signal
        active = mom_signal.notna() & vol.notna()
    n_active = active.sum(axis=1)
    size = target_vol / np.sqrt(n_active.clip(lower=1))
    raw = signal.mul(size, axis=0).div(vol)
    return raw.where(active), active


def run(symbols=None, lookback=60, vol_window=20, target_vol=10.0,
        cost_bps=5.0, max_leverage=2.0, split=0.7, mode="xs_mom",
        xs_horizons=None, short_scale=XS_SHORT_SCALE, include_weights=False):
    codes = [c for c in (symbols or DEFAULT_SYMBOLS) if c in datasource.BY_CODE][:12]
    if not codes:
        codes = DEFAULT_SYMBOLS
    lookback = max(5, min(250, int(lookback)))
    vol_window = max(5, min(120, int(vol_window)))
    target_vol = max(1.0, min(40.0, float(target_vol))) / 100.0
    cost_bps = max(0.0, min(100.0, float(cost_bps)))
    max_leverage = max(0.1, min(5.0, float(max_leverage)))
    split = max(0.5, min(0.9, float(split)))
    if mode not in MODES:
        mode = "xs_mom"
    horizons = [int(x) for x in (xs_horizons or XS_HORIZONS) if 40 <= int(x) <= 400][:6]
    if not horizons:
        horizons = list(XS_HORIZONS)

    close, ret, carry, source = _load(codes)
    vol = ret.rolling(vol_window).std() * math.sqrt(252)
    vol = vol.clip(lower=0.05)

    if mode == "xs_mom":
        score = _xs_scores(close, vol, horizons, short_scale=short_scale)
        active = score.notna() & vol.notna() & ret.notna()
        raw = (score / vol).where(active)
        gross = raw.abs().sum(axis=1).replace(0, np.nan)
        w0 = raw.div(gross, axis=0)
        w0 = _cap_weights(w0, XS_MAX_WEIGHT)
        weights = _cov_target(w0, ret, target_vol=target_vol,
                              max_leverage=max_leverage)
    else:
        raw, active = _raw_weights(close, ret, carry, vol, lookback, target_vol, mode)
        gross = raw.abs().sum(axis=1)
        scale = (max_leverage / gross.replace(0, np.nan)).clip(upper=1.0).fillna(1.0)
        weights = raw.mul(scale, axis=0)

    held = weights.shift(1)
    gross_ret = (held.fillna(0.0) * ret.fillna(0.0)).sum(axis=1)
    turnover = (held.fillna(0.0) - held.fillna(0.0).shift(1).fillna(0.0)).abs().sum(axis=1)
    net = (gross_ret - turnover * cost_bps / 10000.0).dropna()
    # Remove the warm-up stretch where every weight is NaN.  Otherwise the
    # headline CAGR would be diluted by months of artificial zero returns.
    position = weights.abs().sum(axis=1)
    valid_pos = position[position > 1e-12]
    if len(valid_pos):
        net = net.loc[net.index > valid_pos.index[0]]
    if len(net) < 60:
        raise ValueError("有效交易日不足，无法完成策略回测")

    latest_row = weights.iloc[-1].dropna()
    latest_weights = {
        code: round(float(value), 4)
        for code, value in latest_row.items()
        if abs(float(value)) > 1e-6
    }
    latest = {
        "date": close.index[-1].strftime("%Y-%m-%d"),
        "weights": latest_weights,
        "gross": round(float(sum(abs(v) for v in latest_weights.values())), 3),
    }
    if mode == "xs_mom":
        rc, max_rc = _risk_contrib(weights, ret)
        latest["risk_contrib"] = rc
        latest["max_risk_contrib"] = max_rc
        latest["net_exposure"] = round(
            float(sum(v for v in latest_weights.values())), 3)

    cutoff = int(len(net) * split)
    train = net.iloc[:cutoff]
    test = net.iloc[cutoff:]
    yearly = {}
    for year, series in net.groupby(net.index.year):
        yearly[str(year)] = round(float((1 + series).prod() - 1) * 100, 2)

    equity = (1 + net).cumprod()
    points = []
    step = max(1, len(equity) // 500)
    for i in range(0, len(equity), step):
        points.append({"date": equity.index[i].strftime("%Y-%m-%d"),
                       "value": round(float(equity.iloc[i]), 4)})
    if not points or points[-1]["date"] != equity.index[-1].strftime("%Y-%m-%d"):
        points.append({"date": equity.index[-1].strftime("%Y-%m-%d"),
                       "value": round(float(equity.iloc[-1]), 4)})

    exposure = held.abs().sum(axis=1).dropna()
    if mode == "xs_mom":
        note = (
            "横截面 12 个月风险调整动量：220/240/260 日分数等权，做多最强、做空最弱，"
            "空头风险减半；5 日 EMA 平滑；单品种名义权重上限 30%；90 日收缩协方差目标 "
            "10% 年化波动；信号次日生效，成本按单边 bps×换手扣除。"
        )
    else:
        note = (
            "固定参数研究基线；方向信号（动量/carry/组合/过滤）、20 日波动率倒数仓位，"
            "目标组合波动，信号次日生效；成本按单边 bps×换手扣除。"
        )
    payload = {
        "params": {
            "symbols": codes, "lookback": lookback, "vol_window": vol_window,
            "target_vol_pct": round(target_vol * 100, 1), "cost_bps": cost_bps,
            "max_leverage": max_leverage, "split": split, "mode": mode,
            "horizons": horizons if mode == "xs_mom" else ([20, 40, 60, 120] if mode == "ensemble" else [lookback]),
            "short_scale": short_scale if mode == "xs_mom" else None,
            "max_weight": XS_MAX_WEIGHT if mode == "xs_mom" else None,
            "smoothing": XS_SMOOTH if mode == "xs_mom" else None,
        },
        "data": {
            "first": close.index[0].strftime("%Y-%m-%d"),
            "last": close.index[-1].strftime("%Y-%m-%d"),
            "days": int(len(close)),
            "backtest_days": int(len(net)),
            "source": source,
        },
        "metrics": {
            "all": _metrics(net),
            "train": _metrics(train),
            "test": _metrics(test),
        },
        "yearly": yearly,
        "latest": latest,
        "equity": points,
        "avg_exposure": round(float(exposure.mean()), 2) if len(exposure) else None,
        "avg_turnover": round(float(turnover.mean()), 2) if len(turnover) else None,
        "note": note,
        "data_note": ("交易所全合约日线，按持仓量选主力，按合约自身收益拼接换月复权。" if source == "exchange_roll_adjusted"
                       else "部分合约使用新浪主力连续、未复权；结果仅用于研究。"),
    }
    if include_weights:
        history = {}
        for d, row in weights.iterrows():
            vals = {
                code: round(float(value), 4)
                for code, value in row.dropna().items()
                if abs(float(value)) > 1e-6
            }
            if vals:
                history[d.strftime("%Y-%m-%d")] = vals
        payload["weight_history"] = history
    return payload


def robustness(symbols=None, cost_bps=5.0, split=0.7, mode="xs_mom"):
    """Parameter-robustness table: same logic, different horizons/parameters."""
    rows = []
    source = None
    if mode == "xs_mom":
        variants = [
            ("220/240/260", [220, 240, 260]),
            ("180/240/300", [180, 240, 300]),
            ("200/240/280", [200, 240, 280]),
            ("单 240", [240]),
        ]
        for label, horizons in variants:
            try:
                d = run(symbols=symbols, cost_bps=cost_bps, split=split,
                        mode="xs_mom", xs_horizons=horizons)
                source = d["data"].get("source")
                rows.append({"lookback": label, "all": d["metrics"]["all"],
                             "test": d["metrics"]["test"]})
            except Exception as exc:
                rows.append({"lookback": label, "error": str(exc)[:120]})
        note = ("横截面动量的回看期敏感度；第一行是默认的 220/240/260，"
                "后三行是邻近参数。没有按最佳参数挑选，必须同时看样本外和回撤。"
                "数据源：" + ("交易所全合约拼接/换月复权。" if source == "exchange_roll_adjusted"
                              else "部分/全部新浪主力连续未复权。"))
    elif mode == "ensemble":
        d = run(symbols=symbols, cost_bps=cost_bps, split=split, mode="ensemble")
        source = d["data"].get("source")
        rows.append({"lookback": "20/40/60/120", "all": d["metrics"]["all"], "test": d["metrics"]["test"]})
        note = "多周期组合固定为 20/40/60/120，不做单参数挑选；只看样本外。数据源：" + (
            "交易所全合约拼接/换月复权。" if source == "exchange_roll_adjusted" else "部分/全部新浪主力连续未复权。")
    else:
        for lookback in (20, 40, 60, 120):
            try:
                d = run(symbols=symbols, lookback=lookback, cost_bps=cost_bps,
                        split=split, mode=mode)
                source = d["data"].get("source")
                rows.append({
                    "lookback": lookback,
                    "all": d["metrics"]["all"],
                    "test": d["metrics"]["test"],
                })
            except Exception as exc:
                rows.append({"lookback": lookback, "error": str(exc)[:120]})
        source_text = "交易所全合约拼接/换月复权" if source == "exchange_roll_adjusted" else "部分/全部新浪主力连续未复权"
        note = f"不同回看期的固定参数结果；只看样本外，不要按样本内挑参数。数据源：{source_text}。"
    return {
        "params": {"symbols": symbols or DEFAULT_SYMBOLS, "cost_bps": cost_bps,
                   "split": split, "mode": mode},
        "source": source,
        "lookbacks": rows,
        "note": note,
    }
