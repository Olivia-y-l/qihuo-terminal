"""Out-of-sample research lab for the futures portfolio.

This is deliberately separate from app/research.py.  It loads the same
exchange-adjusted continuous series, builds economically motivated signals,
and evaluates them with a strict next-day lag and turnover costs.  The point is
to reject fragile variants, not to search a large parameter grid.

Examples:
  python research_lab.py --table
  python research_lab.py --variants ts_combo,xs_combo,blend --pool 14
"""
from __future__ import annotations

import argparse
import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from app import store

POOLS = {
    "8": ["IM0", "IF0", "IC0", "IH0", "SC0", "RB0", "CU0", "AU0"],
    "14": ["IM0", "IF0", "IC0", "IH0", "SC0", "RB0", "CU0", "AU0",
           "AG0", "AL0", "ZN0", "HC0", "FU0", "BU0"],
    "non_eq": ["SC0", "RB0", "CU0", "AU0", "AG0", "AL0", "ZN0", "HC0", "FU0", "BU0"],
    "no_au": ["IM0", "IF0", "IC0", "IH0", "SC0", "RB0", "CU0"],
    "no_im": ["IF0", "IC0", "IH0", "SC0", "RB0", "CU0", "AU0"],
    "comm4": ["SC0", "RB0", "CU0", "AU0"],
}


def load(pool="14"):
    symbols = POOLS[pool] if isinstance(pool, str) else list(pool)
    closes, carries = {}, {}
    for code in symbols:
        rows = store.get_continuous(code)
        if not rows:
            continue
        f = pd.DataFrame(rows)
        f["d"] = pd.to_datetime(f["date"])
        f = f.drop_duplicates("d").set_index("d").sort_index()
        closes[code] = f["close_adj"].astype(float)
        crows = store.get_carry(code)
        if crows:
            c = pd.DataFrame(crows)
            c["d"] = pd.to_datetime(c["date"])
            c = c.drop_duplicates("d").set_index("d").sort_index()
            carries[code] = c["carry"].astype(float)
    close = pd.DataFrame(closes).sort_index()
    ret = close.pct_change(fill_method=None)
    carry = pd.DataFrame(carries).reindex(close.index).reindex(columns=close.columns)
    return close, ret, carry


def _ann_vol(ret, window=20):
    v = ret.rolling(window).std() * math.sqrt(252.0)
    return v.clip(lower=0.05)


def _zscore_xs(frame, clip=2.5):
    """Cross-sectional z-score, ignoring missing values."""
    mean = frame.mean(axis=1, skipna=True)
    std = frame.std(axis=1, skipna=True).replace(0, np.nan)
    z = frame.sub(mean, axis=0).div(std, axis=0)
    return z.clip(-clip, clip)


def _rank_xs(frame):
    """Cross-sectional rank in [-1, 1], demeaned to a long/short score."""
    pct = frame.rank(axis=1, pct=True, na_option="keep")
    score = 2.0 * pct - 1.0
    return score.sub(score.mean(axis=1, skipna=True), axis=0)


def signals(close, ret, carry, vol):
    """Return a dictionary of daily score panels in roughly [-1, 1]."""
    logp = np.log(close.where(close > 0))
    out = {}

    # Time-series: sign and continuous versions of 20/60/120 day momentum.
    for lb in (20, 60, 120, 240):
        m = logp - logp.shift(lb)
        out[f"ts_mom_sign_{lb}"] = np.sign(m)
        # Normalise by the move a random walk of this horizon would produce.
        z = m / (vol * math.sqrt(lb / 252.0)).replace(0, np.nan)
        out[f"ts_mom_cont_{lb}"] = np.tanh(z / 2.0).clip(-1, 1)

    # 12-1 style: skip the most recent month.
    m12_1 = logp.shift(20) - logp.shift(240)
    out["ts_mom_12_1"] = np.sign(m12_1)
    out["ts_mom_12_1_cont"] = np.tanh(
        m12_1 / (vol * math.sqrt(220 / 252.0)).replace(0, np.nan) / 2.0
    ).clip(-1, 1)

    # Time-series carry: positive backwardation is long.
    out["ts_carry"] = np.sign(carry)
    out["ts_combo_60"] = 0.5 * out["ts_mom_sign_60"].add(0.5 * out["ts_carry"], fill_value=0)
    out["ts_combo_120"] = 0.5 * out["ts_mom_sign_120"].add(0.5 * out["ts_carry"], fill_value=0)
    out["ts_filter_60"] = out["ts_mom_sign_60"].where(
        out["ts_carry"].isna() | (out["ts_carry"] == out["ts_mom_sign_60"]), 0.0
    )

    # Cross-sectional momentum/carry. Rank is robust to units and fat tails.
    for lb in (20, 60, 120, 240):
        m = logp - logp.shift(lb)
        out[f"xs_mom_{lb}"] = _rank_xs(m)
        out[f"xs_mom_z_{lb}"] = _zscore_xs(m / (vol * math.sqrt(lb / 252.0)).replace(0, np.nan))
    out["xs_mom_12_1"] = _rank_xs(logp.shift(20) - logp.shift(240))
    out["xs_mom_z_12_1"] = _zscore_xs(
        (logp.shift(20) - logp.shift(240))
        / (vol * math.sqrt(220 / 252.0)).replace(0, np.nan)
    )
    out["xs_carry"] = _rank_xs(carry)
    out["xs_combo_60"] = 0.5 * out["xs_mom_60"].add(0.5 * out["xs_carry"], fill_value=0)
    out["xs_combo_120"] = 0.5 * out["xs_mom_120"].add(0.5 * out["xs_carry"], fill_value=0)
    out["xs_combo_12_1"] = 0.5 * out["xs_mom_12_1"].add(0.5 * out["xs_carry"], fill_value=0)

    # Multi-horizon versions: average already-normalised scores.
    xs_moms = [out[f"xs_mom_{lb}"] for lb in (20, 60, 120)]
    out["xs_mom_multi"] = sum(xs_moms) / 3.0
    ts_moms = [out[f"ts_mom_sign_{lb}"] for lb in (20, 60, 120)]
    out["ts_mom_multi"] = sum(ts_moms) / 3.0

    # Blend absolute (time-series) and relative (cross-sectional) views.
    out["blend_mom"] = 0.5 * out["ts_mom_multi"].add(0.5 * out["xs_mom_multi"], fill_value=0)
    out["blend_combo"] = 0.5 * out["ts_combo_60"].add(0.5 * out["xs_combo_60"], fill_value=0)
    out["blend_carry"] = 0.5 * out["ts_carry"].add(0.5 * out["xs_carry"], fill_value=0)

    # Exact shape of the current production ensemble: average the raw combo
    # signals over four horizons.  The portfolio() naive mode mirrors its
    # per-asset inverse-vol sizing.
    combo_parts = []
    for lb in (20, 40, 60, 120):
        m = np.sign(logp - logp.shift(lb))
        c = np.sign(carry)
        combo_parts.append(m.where(c.isna(), 0.5 * m + 0.5 * c))
    out["prod_ensemble"] = sum(combo_parts) / len(combo_parts)
    return out


def _risk_cap(w, cov, cap):
    """Cap positive risk contributions while preserving gross exposure.

    w is a one-row vector with gross 1.  cov is the daily covariance matrix.
    Negative-contribution hedges are left alone; scaling a hedge down would
    increase portfolio risk.
    """
    w = w.copy()
    if not cap or cap <= 0:
        return w
    gross = float(np.abs(w).sum())
    if gross <= 0:
        return w
    for _ in range(30):
        var = float(w @ cov @ w)
        if not np.isfinite(var) or var <= 0:
            break
        rc = w * (cov @ w) / var
        over = rc > cap + 1e-12
        if not over.any():
            break
        scale = np.ones_like(w)
        scale[over] = cap / rc[over]
        w = w * scale
        deficit = gross - float(np.abs(w).sum())
        free = (~over) & (np.abs(w) > 1e-12)
        if deficit > 1e-12 and free.any():
            basis = np.abs(w[free])
            basis = basis / basis.sum()
            w[free] = w[free] + np.sign(w[free]) * deficit * basis
        total = float(np.abs(w).sum())
        if total <= 0:
            break
        w = w * (gross / total)
    return w


def _cov_scale(weights, ret, window=90, shrink=0.35, target_vol=0.10,
               max_leverage=2.0, risk_cap=None):
    """Scale weights so their ex-ante volatility is near target.

    Uses a shrunk rolling covariance estimated through the signal date.  The
    result is shifted one day later by the caller, so this is point-in-time.
    Risk contributions can optionally be capped name-by-name.
    """
    R = ret.fillna(0.0)
    cov = R.rolling(window, min_periods=max(20, window // 2)).cov()
    scaled = pd.DataFrame(np.nan, index=weights.index, columns=weights.columns)
    for d in weights.index:
        w = weights.loc[d].dropna()
        if w.empty or float(w.abs().sum()) < 1e-9:
            continue
        try:
            c = cov.loc[d].reindex(index=w.index, columns=w.index)
            c = c.fillna(0.0).to_numpy(dtype=float)
            # Shrink off-diagonal correlations, keep variances.
            diag = np.diag(np.diag(c))
            c = (1.0 - shrink) * c + shrink * diag
            # A small ridge keeps the matrix positive definite.
            c = c + np.eye(len(w)) * 1e-10
            vec = w.to_numpy(dtype=float)
            if risk_cap:
                vec = _risk_cap(vec, c, risk_cap)
            var = float(vec @ c @ vec)
            if not np.isfinite(var) or var <= 0:
                continue
            # Covariance is daily; target_vol is annual.
            sig_ann = math.sqrt(var) * math.sqrt(252.0)
            k = min(target_vol / sig_ann,
                    max_leverage / max(float(np.abs(vec).sum()), 1e-9))
            scaled.loc[d, w.index] = vec * k
        except Exception:
            continue
    return scaled


def _cap_weights(weights, cap_frac):
    """Cap each name at cap_frac of gross and redistribute the excess.

    This is a concentration guard, not an optimiser.  It preserves each row's
    gross exposure and keeps the sign of every position.
    """
    if not cap_frac or cap_frac <= 0:
        return weights
    w = weights.copy()
    for _ in range(12):
        gross = w.abs().sum(axis=1)
        cap = gross * cap_frac
        over = (w.abs().sub(cap, axis=0)).clip(lower=0)
        if float(over.to_numpy().sum()) < 1e-12:
            break
        w = w.clip(-cap, cap, axis=0)
        free = w.abs().lt(cap - 1e-12, axis=0)
        denom = w.abs().where(free).sum(axis=1).replace(0, np.nan)
        add = (w.abs().where(free).div(denom, axis=0)
               .mul(over.sum(axis=1).fillna(0.0), axis=0).fillna(0.0))
        w = w + np.sign(w).fillna(0.0) * add
    return w


def portfolio(score, ret, vol, target_vol=0.10, max_leverage=2.0,
              cost_bps=5.0, rebalance=1, smoothing=1, risk_mode="exante",
              cov_window=90, shrink=0.35, max_weight=None, risk_cap=None):
    """Convert a score panel to net returns.

    score:    desired direction/conviction in roughly [-1, 1]
    risk_mode: "naive" = score/vol sized at target/sqrt(n), no covariance
               "exante" = score/vol normalised gross then covariance-targeted
    rebalance: update weights every N trading days (1 = daily)
    smoothing: EMA span applied to scores before weighting
    """
    s = score.replace([np.inf, -np.inf], np.nan)
    if smoothing and smoothing > 1:
        s = s.ewm(span=smoothing, adjust=False, min_periods=1).mean()
    active = s.notna() & vol.notna() & ret.notna()
    s = s.where(active)
    inv = 1.0 / vol
    raw = s * inv
    if risk_mode == "naive":
        n = active.sum(axis=1)
        # This mirrors the current production sizing.
        w = raw.mul((target_vol / np.sqrt(n.clip(lower=1))), axis=0)
        gross = w.abs().sum(axis=1)
        cap = (max_leverage / gross.replace(0, np.nan)).clip(upper=1.0).fillna(1.0)
        w = w.mul(cap, axis=0)
    else:
        gross = raw.abs().sum(axis=1).replace(0, np.nan)
        w = raw.div(gross, axis=0)
        w = _cap_weights(w, max_weight)
        w = _cov_scale(w, ret, window=cov_window, shrink=shrink,
                       target_vol=target_vol, max_leverage=max_leverage,
                       risk_cap=risk_cap)
    # Hold each target for N days.
    if rebalance and rebalance > 1:
        mask = pd.Series(False, index=w.index)
        mask.iloc[::rebalance] = True
        w = w.where(mask).ffill()
    held = w.shift(1)
    gross_ret = (held.fillna(0.0) * ret.fillna(0.0)).sum(axis=1)
    # Include entries and exits: NaN -> position is a real trade and must be
    # charged.  Treating NaN as zero also keeps turnover finite.
    turnover = (held.fillna(0.0) - held.fillna(0.0).shift(1).fillna(0.0)).abs().sum(axis=1)
    net = (gross_ret - turnover * cost_bps / 10000.0).dropna()
    return net, w, turnover


def metrics(net):
    if net is None or len(net) < 20:
        return None
    eq = (1 + net).cumprod()
    years = len(net) / 252.0
    ann = float(eq.iloc[-1] ** (1 / years) - 1) if years > 0 else 0.0
    vol = float(net.std() * math.sqrt(252))
    dd = float((eq / eq.cummax() - 1).min())
    return {
        "days": int(len(net)),
        "ann_pct": round(ann * 100, 2),
        "vol_pct": round(vol * 100, 2),
        "sharpe": round(ann / vol, 2) if vol > 0 else None,
        "maxdd_pct": round(dd * 100, 2),
        "calmar": round(ann / abs(dd), 2) if dd < 0 else None,
        "win_pct": round(float((net > 0).mean() * 100), 1),
    }


def period(net, start, end):
    return net.loc[(net.index >= pd.Timestamp(start)) & (net.index <= pd.Timestamp(end))]


def evaluate(net, start="2018-04-01"):
    net = net.loc[net.index >= pd.Timestamp(start)]
    if len(net) < 100:
        return {}
    cut1 = pd.Timestamp("2021-12-31")
    cut2 = pd.Timestamp("2023-12-31")
    hold = pd.Timestamp("2024-01-01")
    return {
        "full": metrics(net),
        "design_18_21": metrics(net.loc[:cut1]),
        "valid_22_23": metrics(net.loc[(net.index > cut1) & (net.index <= cut2)]),
        "hold_24_26": metrics(net.loc[net.index >= hold]),
    }


def run_variant(name, pool="14"):
    close, ret, carry = load(pool)
    vol = _ann_vol(ret, 20)
    sig = signals(close, ret, carry, vol)
    if name not in sig:
        raise KeyError(name)
    net, w, turnover = portfolio(sig[name], ret, vol)
    return net, w, turnover


def table(names=None, pool="14"):
    close, ret, carry = load(pool)
    vol = _ann_vol(ret, 20)
    sig = signals(close, ret, carry, vol)
    names = names or list(sig)
    rows = []
    for name in names:
        try:
            net, w, turnover = portfolio(sig[name], ret, vol)
            ev = evaluate(net)
            if not ev:
                continue
            rows.append((name, ev, float(turnover.mean())))
        except Exception as exc:
            print(f"{name}: {exc}")
    print(f"\nPOOL {pool}  ({len(close.columns)} contracts, {close.index[0].date()} -> {close.index[-1].date()})")
    print(f"{'variant':22} {'full':>6} {'18-21':>6} {'22-23':>6} {'24-26':>6} "
          f"{'vol':>5} {'DD':>6} {'turn':>5}")
    for name, ev, turn in rows:
        print(f"{name:22} {ev['full']['sharpe']:>6} "
              f"{ev['design_18_21']['sharpe']:>6} {ev['valid_22_23']['sharpe']:>6} "
              f"{ev['hold_24_26']['sharpe']:>6} {ev['full']['vol_pct']:>5.1f} "
              f"{ev['full']['maxdd_pct']:>6.1f} {turn:>5.2f}")
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", default="14", choices=["8", "14", "non_eq"])
    ap.add_argument("--variants", default="")
    ap.add_argument("--table", action="store_true")
    args = ap.parse_args()
    if args.table:
        table(pool=args.pool)
    else:
        names = [x.strip() for x in args.variants.split(",") if x.strip()]
        for name in names:
            net, w, turn = run_variant(name, args.pool)
            print(name, evaluate(net), "turnover", round(float(turn.mean()), 3))
