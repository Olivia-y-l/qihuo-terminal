"""Deterministic analysis engine: volatility, technicals, position, sentiment,
composite score, 3-day projection and 20-day probability cone.

All numbers shown in the UI are computed here. The LLM layer never produces
prices or scores; it only reads news and writes commentary.
"""
from __future__ import annotations

import math
from statistics import NormalDist

import numpy as np

_N = NormalDist()

BULLISH_KEYWORDS = {
    "去库": 0.35, "库存下降": 0.35, "库存去化": 0.35, "减产": 0.40, "停产": 0.40,
    "检修": 0.25, "事故": 0.30, "地缘": 0.30, "战争": 0.40, "冲突": 0.30,
    "制裁": 0.35, "出口限制": 0.30, "降准": 0.40, "降息": 0.40, "刺激": 0.30,
    "补库": 0.30, "需求旺盛": 0.30, "供给收缩": 0.35, "限产": 0.35, "罢工": 0.30,
}
BEARISH_KEYWORDS = {
    "累库": 0.35, "库存增加": 0.35, "增产": 0.40, "复产": 0.40, "需求走弱": 0.35,
    "衰退": 0.40, "加息": 0.35, "抛储": 0.40, "进口增加": 0.30, "关税": 0.30,
    "供给宽松": 0.30, "供给恢复": 0.25, "需求下滑": 0.35, "停工": 0.25,
}


def _f(x, nd=2):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return 0.0
    return round(float(x), nd)


def _clip(x, lo, hi):
    return max(lo, min(hi, x))


def _sma(values, n):
    arr = np.asarray(values, dtype=float)
    out = np.full(len(arr), np.nan)
    if len(arr) >= n:
        c = np.cumsum(np.insert(arr, 0, 0.0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def _ema(values, n):
    arr = np.asarray(values, dtype=float)
    out = np.full(len(arr), np.nan)
    if len(arr) == 0:
        return out
    alpha = 2.0 / (n + 1.0)
    out[0] = arr[0]
    for i in range(1, len(arr)):
        out[i] = alpha * arr[i] + (1 - alpha) * out[i - 1]
    return out


def _rsi(closes, n=14):
    arr = np.asarray(closes, dtype=float)
    out = np.full(len(arr), np.nan)
    if len(arr) <= n:
        return out
    delta = np.diff(arr)
    gain = np.where(delta > 0, delta, 0.0)
    loss = np.where(delta < 0, -delta, 0.0)
    ag = gain[:n].mean()
    al = loss[:n].mean()
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(arr)):
        ag = (ag * (n - 1) + gain[i - 1]) / n
        al = (al * (n - 1) + loss[i - 1]) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def _macd(closes, fast=12, slow=26, signal=9):
    dif = _ema(closes, fast) - _ema(closes, slow)
    dea = _ema(dif, signal)
    return dif, dea, dif - dea


def _boll(closes, n=20, k=2.0):
    arr = np.asarray(closes, dtype=float)
    ma = _sma(arr, n)
    std = np.full(len(arr), np.nan)
    for i in range(n - 1, len(arr)):
        std[i] = arr[i - n + 1:i + 1].std()
    return ma, ma + k * std, ma - k * std


def _atr(highs, lows, closes, n=14):
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    c = np.asarray(closes, dtype=float)
    tr = np.maximum(h[1:] - l[1:], np.maximum(abs(h[1:] - c[:-1]), abs(l[1:] - c[:-1])))
    out = np.full(len(c), np.nan)
    if len(tr) < n:
        return out
    a = tr[:n].mean()
    out[n] = a
    for i in range(n + 1, len(c)):
        a = (a * (n - 1) + tr[i - 1]) / n
        out[i] = a
    return out


def _wilder(values, n):
    arr = np.asarray(values, dtype=float)
    out = np.full(len(arr), np.nan)
    if len(arr) < n:
        return out
    out[n - 1] = arr[:n].mean()
    for i in range(n, len(arr)):
        out[i] = (out[i - 1] * (n - 1) + arr[i]) / n
    return out


def _adx(highs, lows, closes, n=14):
    h = np.asarray(highs, dtype=float)
    l = np.asarray(lows, dtype=float)
    c = np.asarray(closes, dtype=float)
    if len(c) < n * 2:
        return 0.0
    up = h[1:] - h[:-1]
    down = l[:-1] - l[1:]
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = np.maximum(h[1:] - l[1:], np.maximum(abs(h[1:] - c[:-1]), abs(l[1:] - c[:-1])))
    atr = _wilder(tr, n)
    safe_atr = np.where(atr == 0, np.nan, atr)
    pdi = 100 * _wilder(plus_dm, n) / safe_atr
    mdi = 100 * _wilder(minus_dm, n) / safe_atr
    denom = pdi + mdi
    dx = 100 * np.abs(pdi - mdi) / np.where(denom == 0, np.nan, denom)
    valid = ~np.isnan(dx)
    if valid.sum() < n:
        return 0.0
    first = int(np.argmax(valid))
    start = first + n - 1
    adx = np.full(len(dx), np.nan)
    adx[start] = np.nanmean(dx[first:start + 1])
    for i in range(start + 1, len(dx)):
        adx[i] = (adx[i - 1] * (n - 1) + dx[i]) / n
    return float(adx[-1]) if not np.isnan(adx[-1]) else 0.0


def _excess_kurtosis(rets):
    """Unbiased (Fisher) excess kurtosis."""
    n = len(rets)
    if n < 8:
        return 0.0
    m = float(np.mean(rets))
    m2 = float(np.mean((rets - m) ** 2))
    if m2 <= 0:
        return 0.0
    m4 = float(np.mean((rets - m) ** 4))
    g2 = m4 / (m2 * m2) - 3.0
    return (n - 1) / ((n - 2) * (n - 3)) * ((n + 1) * g2 + 6.0)


def _t_quantile(p, df):
    """Student-t quantile. scipy when available, Cornish-Fisher otherwise."""
    try:
        from scipy.stats import t as _t
        return float(_t.ppf(p, df))
    except Exception:
        pass
    z = _N.inv_cdf(p)
    if df >= 120:
        return z
    return (z
            + (z ** 3 + z) / (4 * df)
            + (5 * z ** 5 + 16 * z ** 3 + 3 * z) / (96 * df ** 2)
            + (3 * z ** 7 + 19 * z ** 5 + 17 * z ** 3 - 15 * z) / (384 * df ** 3))


def _vol_base(closes, opens):
    """Daily volatility, t degrees of freedom and 90/70% quantiles from 60d returns."""
    rets = np.diff(np.log(closes))
    window = rets[-60:]
    sigma = float(np.std(window, ddof=1))
    kurt = _excess_kurtosis(window)
    df = 40.0 if kurt <= 0.1 else _clip(4 + 6.0 / kurt, 4, 40)
    return sigma, kurt, df, _t_quantile(0.95, df), _t_quantile(0.75, df)


def _band_halfwidths(closes, t, sigma, q90, q75):
    """Blend the t-distribution half-width with the empirical t-day return quantiles.

    The t band alone under-covers the 70% interval on fat-tailed Chinese futures
    returns (about 50% realised coverage). Taking the wider of the two keeps the
    t behaviour in calm regimes and widens it when the realised tails demand it.
    """
    hw90 = q90 * sigma * math.sqrt(t)
    hw70 = q75 * sigma * math.sqrt(t)
    c = closes[-60:] if len(closes) >= 60 + t else closes
    if len(c) > t:
        seg = np.log(np.asarray(c, dtype=float)[t:] / np.asarray(c, dtype=float)[:-t])
        if len(seg) >= 20:
            e05, e15, e85, e95 = np.quantile(seg, [0.05, 0.15, 0.85, 0.95])
            hw90 = max(hw90, abs(float(e05)), abs(float(e95)))
            hw70 = max(hw70, abs(float(e15)), abs(float(e85)))
    return hw90, hw70


def _fmt(x, nd=2):
    if x is None:
        return "-"
    return f"{float(x):,.{nd}f}"


def _sign(x):
    return 1 if x > 0 else (-1 if x < 0 else 0)


def _wilson(hits, n, z=1.96):
    """95% Wilson score interval for a binomial proportion, in percent."""
    if n <= 0:
        return None, None
    p = hits / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return round(max(0.0, center - half) * 100, 1), round(min(1.0, center + half) * 100, 1)


def _label(score):
    if score >= 2:
        return "强烈看多"
    if score >= 1:
        return "看多"
    if score >= 0.3:
        return "中性偏多"
    if score > -0.3:
        return "中性"
    if score > -1:
        return "中性偏空"
    if score > -2:
        return "看空"
    return "强烈看空"


def _trend_word(pct):
    if pct >= 1.0:
        return "强势"
    if pct >= 0.3:
        return "偏强"
    if pct > -0.3:
        return "震荡"
    if pct > -1.0:
        return "偏弱"
    return "弱势"


def _sector_chain(code, all_instruments):
    """Rough supply-chain neighbours used when one leg of a chain is hit."""
    chains = {
        "SC": ["SC", "FU", "BU", "LU", "PG", "EB"],
        "FU": ["FU", "SC", "BU", "LU"],
        "BU": ["BU", "SC", "FU", "LU"],
        "PG": ["PG", "SC", "EB"],
        "RB": ["RB", "HC", "I", "JM", "J"],
        "I": ["I", "RB", "HC", "JM", "J"],
        "JM": ["JM", "J", "I", "RB"],
        "CU": ["CU", "AL", "ZN"],
        "AU": ["AU", "AG"],
        "AG": ["AG", "AU"],
    }
    return chains.get(code, [code])


def _analyze_extra(note):
    note = (note or "").strip()
    if not note:
        return {"contrib": 0.0, "status": "empty", "hits": [],
                "text": "未填写附加因素。可在下方「附加因素」输入盘中见闻（如：某装置意外停车、码头库存下降），系统会识别关键词并折算分数。"}
    hits = []
    score = 0.0
    for kw, w in BULLISH_KEYWORDS.items():
        if kw in note:
            hits.append((kw, w))
            score += w
    for kw, w in BEARISH_KEYWORDS.items():
        if kw in note:
            hits.append((kw, -w))
            score -= w
    if not hits:
        return {"contrib": 0.0, "status": "unrecognized", "hits": [],
                "text": f"你填写的「{note[:40]}」未匹配到可量化关键词，仅作人工参考，不参与打分。"}
    score = _clip(score, -1.0, 1.0)
    detail = "、".join(f"{k}({'多' if v > 0 else '空'})" for k, v in hits)
    return {"contrib": round(score, 2), "status": "ok", "hits": [h[0] for h in hits],
            "text": f"识别到关键词：{detail}，折算贡献 {score:+.2f} 分。"}


def _technical(game):
    closes, highs, lows = game["closes"], game["highs"], game["lows"]
    c = closes[-1]
    ma5, ma20, ma60 = _sma(closes, 5)[-1], _sma(closes, 20)[-1], _sma(closes, 60)[-1]
    dif, dea, hist = _macd(closes)
    rsi = _rsi(closes)[-1]
    bmid, bup, blo = _boll(closes)
    atr = _atr(highs, lows, closes)[-1]
    bup, blo = bup[-1], blo[-1]

    ma_raw = (_sign(c - ma5) + _sign(ma5 - ma20) + _sign(ma20 - ma60)) / 3.0
    macd_scale = max(atr * 0.5, 1e-9) if not math.isnan(atr) else max(c * 0.005, 1e-9)
    macd_raw = _clip(hist[-1] / macd_scale, -1, 1)
    rsi_raw = _clip((rsi - 50) / 22.0, -1, 1) if not math.isnan(rsi) else 0.0
    bpos = (c - blo) / (bup - blo) if bup > blo else 0.5
    boll_raw = _clip((bpos - 0.5) * 2, -1, 1)

    adx_val = _adx(highs, lows, closes)
    regime = "趋势" if adx_val >= 25 else ("震荡" if adx_val < 18 else "过渡")
    damp = 0.75 if regime == "震荡" else 1.0

    total = 3.0 * (0.40 * ma_raw + 0.28 * macd_raw + 0.12 * rsi_raw + 0.20 * boll_raw)
    contrib = _clip(total * 0.35 * damp, -1.0, 1.0)

    reasons = []
    if c > ma5 > ma20 > ma60:
        reasons.append("均线多头排列")
    elif c < ma5 < ma20 < ma60:
        reasons.append("均线空头排列")
    else:
        reasons.append("均线交织")
    macd_desc = "MACD金叉" if dif[-1] > dea[-1] else "MACD死叉"
    if len(hist) >= 3:
        macd_desc += "且走强" if abs(hist[-1]) > abs(hist[-2]) and hist[-1] * hist[-2] > 0 else "走弱"
    reasons.append(macd_desc)
    if not math.isnan(rsi):
        if rsi >= 70:
            reasons.append(f"RSI {rsi:.1f} 超买")
        elif rsi <= 30:
            reasons.append(f"RSI {rsi:.1f} 超卖")
        else:
            reasons.append(f"RSI {rsi:.1f}")
    if bpos >= 1:
        reasons.append("价格站上布林上轨")
    elif bpos <= 0:
        reasons.append("价格跌破布林下轨")
    else:
        reasons.append(f"布林位置 {bpos * 100:.0f}%")

    return {
        "total": _f(total), "contrib": _f(contrib),
        "ma5": _f(ma5), "ma20": _f(ma20), "ma60": _f(ma60),
        "dif": _f(dif[-1]), "dea": _f(dea[-1]), "hist": _f(hist[-1]),
        "rsi": _f(rsi, 1), "boll_upper": _f(bup), "boll_mid": _f(bmid[-1]),
        "boll_lower": _f(blo), "boll_pos": _f(bpos, 3), "atr": _f(atr),
        "adx": _f(adx_val, 1), "regime": regime, "damp": damp,
        "reasons": reasons,
        "text": f"均线: MA5 {_fmt(ma5)} / MA20 {_fmt(ma20)} / MA60 {_fmt(ma60)}；"
                f"{'、'.join(reasons)}；ADX {adx_val:.1f}（{regime}市，趋势因子{'满权' if damp == 1 else '75% 权重'}）。"
                f"综合评分 {total:+.2f}，折算贡献 {contrib:+.2f} 分。",
    }


def _position(game):
    closes, ois, vols = game["closes"], game["ois"], game["vols"]
    c0, c1 = closes[-2], closes[-1]
    oi0, oi1 = ois[-2], ois[-1]
    oi_chg = oi1 - oi0
    oi_base = float(np.mean(ois[-21:-1])) if len(ois) > 21 else max(oi0, 1)
    oi_ratio = oi_chg / max(oi_base, 1)
    vol_ratio = float(np.mean(vols[-5:]) / max(np.mean(vols[-20:]), 1))
    price_up = c1 > c0

    if oi_chg >= 0 and price_up:
        base, desc, direction = 0.8, "增仓上行（多头主动增仓）", "多"
    elif oi_chg >= 0 and not price_up:
        base, desc, direction = -0.8, "增仓下行（空头主动增仓）", "空"
    elif price_up:
        base, desc, direction = 0.4, "减仓上行（空头回补推动，持续性存疑）", "多"
    else:
        base, desc, direction = -0.4, "减仓下行（多头减仓离场）", "空"

    strength = _clip(0.5 + 0.5 * abs(oi_ratio) / 0.005, 0.3, 1.0)
    contrib = _clip(base * strength, -0.85, 0.85)
    flow = "新资金主动增仓" if oi_chg >= 0 and vol_ratio >= 1.1 else (
        "老仓对推动" if oi_chg < 0 else "温和增仓")
    return {
        "contrib": _f(contrib), "oi": int(oi1), "oi_chg": int(oi_chg),
        "oi_ratio": _f(oi_ratio * 100, 2), "vol_ratio": _f(vol_ratio, 2),
        "desc": desc, "direction": direction, "flow": flow,
        "text": f"量仓结构: {desc}。持仓 {int(oi1):,} 手、变动 {int(oi_chg):+,} 手，"
                f"近5日量能为20日均量 {vol_ratio:.2f} 倍 —— {flow}，"
                f"折算贡献 {contrib:+.2f} 分。",
    }


def _sentiment(retail_ratio, tech_total):
    if retail_ratio is None:
        return {"ratio": None, "contrib": 0.0, "status": "missing",
                "text": "散户多空比未接入（公开源不稳定）。可在「高级输入」手动填写，"
                        "或后续接入券商/数据商接口。本项按 0 分处理。"}
    ratio = max(float(retail_ratio), 0.01)
    raw = -0.95 * math.tanh(math.log(ratio))
    factor = max(0.15, 1 - 0.19 * abs(tech_total))
    contrib = raw * factor
    crowd = "极度拥挤做多" if ratio >= 3 else ("偏多" if ratio >= 1.3 else (
        "极度悲观" if ratio <= 0.35 else ("偏空" if ratio < 0.8 else "均衡")))
    direction = "反向" if abs(raw) > 0.15 else "中性"
    return {
        "ratio": _f(ratio, 2), "contrib": _f(contrib), "status": "ok",
        "raw": _f(raw, 2), "factor": _f(factor, 2), "crowd": crowd,
        "text": f"多空比 {ratio:.2f}（散户{crowd}），按反向指标处理，原始分 {raw:+.2f}；"
                f"当前技术面强度 {abs(tech_total):.2f}，反向权重衰减到 {factor * 100:.0f}%，"
                f"实际贡献 {contrib:+.2f} 分。",
    }


def backtest(kline, horizon=3, min_history=65, start_index=None, end_index=None,
             cost_bps=0.0, include_trades=False):
    """Walk-forward check: generate the signal with data up to day i, compare
    with the realised close at i+horizon. No future data is used.

    start_index/end_index restrict signal dates (used for 70/30 in-sample vs
    out-of-sample splits). cost_bps is a round-trip cost in basis points.
    """
    n = len(kline)
    if n < min_history + horizon + 5:
        return None

    lo = max(min_history - 1, int(start_index) if start_index is not None else 0)
    hi = min(n - horizon, int(end_index) if end_index is not None else n - horizon)
    if hi <= lo:
        return None
    cost_pct = max(0.0, float(cost_bps)) / 100.0

    closes_all = np.array([r["c"] for r in kline], dtype=float)
    evals = 0
    signals = 0
    hits = 0
    neutral = 0
    up_moves = 0
    long_n = 0
    long_hits = 0
    short_n = 0
    short_hits = 0
    bull, bear = [], []
    gross_returns = []
    net_returns = []
    trades = []
    cov90, cov70 = [], []
    buckets = {
        "0.3~1.0": {"n": 0, "hits": 0, "sum": 0.0, "long_n": 0, "long_hits": 0, "short_n": 0, "short_hits": 0},
        "1.0~2.0": {"n": 0, "hits": 0, "sum": 0.0, "long_n": 0, "long_hits": 0, "short_n": 0, "short_hits": 0},
        "≥2.0": {"n": 0, "hits": 0, "sum": 0.0, "long_n": 0, "long_hits": 0, "short_n": 0, "short_hits": 0},
    }

    for i in range(lo, hi):
        prefix = kline[:i + 1]
        closes = np.array([r["c"] for r in prefix], dtype=float)
        opens = np.array([r["o"] for r in prefix], dtype=float)
        highs = np.array([r["h"] for r in prefix], dtype=float)
        lows = np.array([r["l"] for r in prefix], dtype=float)
        vols = np.array([r.get("v", 0) or 0 for r in prefix], dtype=float)
        ois = np.array([r.get("p", 0) or 0 for r in prefix], dtype=float)
        game = {"closes": closes, "opens": opens, "highs": highs, "lows": lows,
                "vols": vols, "ois": ois}

        tech = _technical(game)
        pos = _position(game)
        score = _clip(tech["contrib"] + pos["contrib"], -3, 3)
        sigma, _, _, q90, q75 = _vol_base(closes, opens)
        drift = _clip(0.30 * sigma * score, -0.45 * sigma, 0.45 * sigma)
        last = closes[-1]
        fwd_close = closes_all[i + horizon]
        fwd_pct = (fwd_close / last - 1) * 100

        med = last * math.exp(drift * horizon)
        hw90, hw70 = _band_halfwidths(closes, horizon, sigma, q90, q75)
        cov90.append(abs(math.log(fwd_close / med)) <= hw90)
        cov70.append(abs(math.log(fwd_close / med)) <= hw70)
        evals += 1
        if fwd_pct > 0:
            up_moves += 1

        if abs(score) < 0.3:
            neutral += 1
            continue

        signals += 1
        sign = 1 if score > 0 else -1
        hit = fwd_pct * sign > 0
        gross = fwd_pct * sign
        net = gross - cost_pct
        hits += 1 if hit else 0
        gross_returns.append(gross)
        net_returns.append(net)
        if include_trades:
            trades.append({
                "date": kline[i]["d"],
                "direction": "多" if sign > 0 else "空",
                "score": round(score, 2),
                "fwd_pct": round(fwd_pct, 2),
                "net_pct": round(net, 2),
                "hit": bool(hit),
            })
        if sign > 0:
            long_n += 1
            long_hits += 1 if hit else 0
            bull.append(fwd_pct)
        else:
            short_n += 1
            short_hits += 1 if hit else 0
            bear.append(fwd_pct)
        key = "0.3~1.0" if abs(score) < 1 else ("1.0~2.0" if abs(score) < 2 else "≥2.0")
        b = buckets[key]
        b["n"] += 1
        b["hits"] += 1 if hit else 0
        b["sum"] += fwd_pct * sign
        if sign > 0:
            b["long_n"] += 1
            b["long_hits"] += 1 if hit else 0
        else:
            b["short_n"] += 1
            b["short_hits"] += 1 if hit else 0

    if evals == 0:
        return None

    overall_ci_low, overall_ci_high = _wilson(hits, signals)
    bucket_rows = []
    for k, v in buckets.items():
        ci_low, ci_high = _wilson(v["hits"], v["n"])
        long_ci_low, long_ci_high = _wilson(v["long_hits"], v["long_n"])
        short_ci_low, short_ci_high = _wilson(v["short_hits"], v["short_n"])
        bucket_rows.append({
            "range": k, "n": v["n"],
            "hit_rate": round(float(v["hits"] / v["n"] * 100), 1) if v["n"] else None,
            "ci_low": ci_low, "ci_high": ci_high,
            "avg": round(float(v["sum"] / v["n"]), 2) if v["n"] else None,
            "long_n": v["long_n"],
            "long_hit_rate": round(float(v["long_hits"] / v["long_n"] * 100), 1) if v["long_n"] else None,
            "long_ci_low": long_ci_low, "long_ci_high": long_ci_high,
            "short_n": v["short_n"],
            "short_hit_rate": round(float(v["short_hits"] / v["short_n"] * 100), 1) if v["short_n"] else None,
            "short_ci_low": short_ci_low, "short_ci_high": short_ci_high,
        })

    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    for pnl in net_returns:
        equity += pnl
        peak = max(peak, equity)
        max_dd = min(max_dd, equity - peak)

    return {
        "horizon": horizon,
        "samples": evals,
        "n": signals,
        "hits": hits,
        "neutral_n": neutral,
        "hit_rate": round(hits / signals * 100, 1) if signals else None,
        "ci_low": overall_ci_low,
        "ci_high": overall_ci_high,
        "long_n": long_n,
        "short_n": short_n,
        "long_hit_rate": round(long_hits / long_n * 100, 1) if long_n else None,
        "short_hit_rate": round(short_hits / short_n * 100, 1) if short_n else None,
        "avg_bull": round(float(np.mean(bull)), 2) if bull else None,
        "avg_bear": round(float(np.mean(bear)), 2) if bear else None,
        "gross_avg": round(float(np.mean(gross_returns)), 3) if gross_returns else None,
        "net_avg": round(float(np.mean(net_returns)), 3) if net_returns else None,
        "net_win_rate": round(sum(1 for x in net_returns if x > 0) / len(net_returns) * 100, 1) if net_returns else None,
        "max_drawdown_pct": round(-max_dd, 2),
        "cost_bps": round(float(cost_bps), 1),
        "coverage90": round(float(np.mean(cov90)) * 100, 1),
        "coverage70": round(float(np.mean(cov70)) * 100, 1),
        "base_up_rate": round(up_moves / evals * 100, 1),
        "base_down_rate": round((evals - up_moves) / evals * 100, 1),
        "buckets": bucket_rows,
        "first_date": kline[lo]["d"],
        "last_date": kline[hi - 1]["d"],
        "small_sample": signals < 20,
        "trades": trades if include_trades else [],
        "note": "滚动使用当日及之前的数据生成信号；不含散户情绪与附加因素。",
    }


def _calibration_for(backtest_result, score):
    """Empirical T+3 hit rate for the current score bucket, with 95% CI."""
    if not backtest_result or abs(score) < 0.3:
        return None
    key = "0.3~1.0" if abs(score) < 1 else ("1.0~2.0" if abs(score) < 2 else "≥2.0")
    for bucket in backtest_result.get("buckets", []):
        if bucket["range"] != key:
            continue
        if score > 0:
            n, rate = bucket.get("long_n", 0), bucket.get("long_hit_rate")
            ci_low, ci_high = bucket.get("long_ci_low"), bucket.get("long_ci_high")
            direction = "看多"
            base_rate = backtest_result.get("base_up_rate")
        else:
            n, rate = bucket.get("short_n", 0), bucket.get("short_hit_rate")
            ci_low, ci_high = bucket.get("short_ci_low"), bucket.get("short_ci_high")
            direction = "看空"
            base_rate = backtest_result.get("base_down_rate")
        if n and rate is not None:
            return {
                "range": key, "direction": direction,
                "hit_rate": rate, "n": n, "ci_low": ci_low, "ci_high": ci_high,
                "base_rate": base_rate,
                "horizon": backtest_result["horizon"],
            }
    return None


def analyze(instrument, kline, quote=None, retail_ratio=None, note="", news_note="", with_backtest=True, backtest_horizon=3):
    if len(kline) < 65:
        raise ValueError("历史数据不足 65 个交易日，无法分析")

    closes = np.array([r["c"] for r in kline], dtype=float)
    opens = np.array([r["o"] for r in kline], dtype=float)
    highs = np.array([r["h"] for r in kline], dtype=float)
    lows = np.array([r["l"] for r in kline], dtype=float)
    vols = np.array([r.get("v", 0) or 0 for r in kline], dtype=float)
    ois = np.array([r.get("p", 0) or 0 for r in kline], dtype=float)
    game = {"closes": closes, "opens": opens, "highs": highs, "lows": lows,
            "vols": vols, "ois": ois}

    last = float(closes[-1])
    prev = float(closes[-2])
    prev_settle = float(quote["prev_settle"]) if quote and quote.get("prev_settle") else prev
    change_pct = (last / prev_settle - 1) * 100 if prev_settle else 0.0

    rets = np.diff(np.log(closes))
    sigma, kurt, df, q90, q75 = _vol_base(closes, opens)
    sigma5 = sigma * math.sqrt(5)
    gaps = np.abs(np.log(opens[1:] / closes[:-1])) if len(closes) > 1 else np.array([0.0])
    gap_p90 = float(np.percentile(gaps[-60:], 90)) if len(gaps) else 0.0
    amp20 = float(np.mean((highs[-20:] - lows[-20:]) / closes[-20:]))

    vol_state = "高位" if sigma > 0.025 else (
        "中等偏高" if sigma > 0.022 else ("中等" if sigma > 0.012 else "低位"))

    tech = _technical(game)
    pos = _position(game)
    sent = _sentiment(retail_ratio, tech["total"])
    extra = _analyze_extra(note)

    score = _clip(tech["contrib"] + pos["contrib"] + sent["contrib"] + extra["contrib"], -3, 3)
    label = _label(score)

    nonzero = [x for x in (tech["contrib"], pos["contrib"], sent["contrib"], extra["contrib"]) if abs(x) > 0.02]
    aligned = sum(1 for x in nonzero if _sign(x) == _sign(score)) if score != 0 else 0
    agreement = aligned / len(nonzero) if nonzero else 0
    missing = (1 if sent["status"] == "missing" else 0) + (1 if extra["status"] in ("empty", "unrecognized") else 0)
    confidence = int(_clip(50 + 12 * abs(score) + 8 * agreement - 8 * missing, 35, 90))

    drift = _clip(0.30 * sigma * score, -0.45 * sigma, 0.45 * sigma)

    projection = []
    prev_close = last
    hw90_1, _ = _band_halfwidths(closes, 1, sigma, q90, q75)
    for t in range(1, 4):
        close_t = last * math.exp(drift * t)
        open_t = prev_close
        body_hi, body_lo = max(open_t, close_t), min(open_t, close_t)
        hi = body_hi * (1 + amp20 / 2)
        lo = body_lo * (1 - amp20 / 2)
        band_hi = close_t * math.exp(hw90_1)
        band_lo = close_t * math.exp(-hw90_1)
        projection.append({
            "label": f"T+{t}", "open": _f(open_t), "high": _f(min(hi, band_hi)),
            "low": _f(max(lo, band_lo)), "close": _f(close_t),
            "pct": _f((close_t / prev_close - 1) * 100),
            "band90": [_f(band_lo), _f(band_hi)],
        })
        prev_close = close_t

    med3 = last * math.exp(drift * 3)
    hw90_3, _ = _band_halfwidths(closes, 3, sigma, q90, q75)
    stage1_low, stage1_high = med3 * math.exp(-hw90_3), med3 * math.exp(hw90_3)

    cone = {"days": [], "median": [], "p5": [], "p95": [], "p25": [], "p75": []}
    for t in range(0, 21):
        med = last * math.exp(drift * t)
        if t == 0:
            hw90 = hw70 = 0.0
        else:
            hw90, hw70 = _band_halfwidths(closes, t, sigma, q90, q75)
        cone["days"].append("今日" if t == 0 else f"T+{t}")
        cone["median"].append(_f(med))
        cone["p5"].append(_f(med * math.exp(-hw90)))
        cone["p95"].append(_f(med * math.exp(hw90)))
        cone["p25"].append(_f(med * math.exp(-hw70)))
        cone["p75"].append(_f(med * math.exp(hw70)))

    med20 = last * math.exp(drift * 20)
    hw90_20, hw70_20 = _band_halfwidths(closes, 20, sigma, q90, q75)
    p5_20, p95_20 = med20 * math.exp(-hw90_20), med20 * math.exp(hw90_20)
    p25_20, p75_20 = med20 * math.exp(-hw70_20), med20 * math.exp(hw70_20)

    bmid, bup, blo = _boll(closes)
    atr = _atr(highs, lows, closes)[-1]
    levels = {
        "resistance": [], "support": [],
        "boll_upper": _f(bup[-1]), "boll_lower": _f(blo[-1]), "atr": _f(atr),
        "high20": _f(highs[-20:].max()), "low20": _f(lows[-20:].min()),
        "high60": _f(highs[-60:].max()), "low60": _f(lows[-60:].min()),
    }
    candidates_res = [
        (float(bup[-1]), "布林上轨"), (float(highs[-20:].max()), "20日最高"),
        (float(highs[-60:].max()), "60日最高"), (float(p95_20), "90%概率上沿"),
    ]
    candidates_sup = [
        (float(blo[-1]), "布林下轨"), (float(lows[-20:].min()), "20日最低"),
        (float(lows[-60:].min()), "60日最低"), (float(p5_20), "90%概率下沿"),
    ]
    levels["resistance"] = []
    levels["support"] = []
    for p, l in sorted(candidates_res):
        if p > last and all(abs(p - x["price"]) > 1e-6 for x in levels["resistance"]):
            levels["resistance"].append({"price": _f(p), "label": l})
    for p, l in sorted(candidates_sup, reverse=True):
        if p < last and all(abs(p - x["price"]) > 1e-6 for x in levels["support"]):
            levels["support"].append({"price": _f(p), "label": l})

    pivot = (stage1_low + stage1_high) / 2
    center_word = "重心偏上" if pivot > last * 1.003 else ("重心偏下" if pivot < last * 0.997 else "重心居中")

    # 60-day chart series with overlays
    ma5 = _sma(closes, 5)
    ma20 = _sma(closes, 20)
    ma60 = _sma(closes, 60)
    chart = []
    for i in range(max(0, len(kline) - 60), len(kline)):
        chart.append({
            "d": kline[i]["d"], "o": _f(kline[i]["o"]), "h": _f(kline[i]["h"]),
            "l": _f(kline[i]["l"]), "c": _f(kline[i]["c"]),
            "v": int(vols[i]), "p": int(ois[i]),
            "ma5": _f(ma5[i]) if not math.isnan(ma5[i]) else None,
            "ma20": _f(ma20[i]) if not math.isnan(ma20[i]) else None,
            "ma60": _f(ma60[i]) if not math.isnan(ma60[i]) else None,
        })

    reasons = tech["reasons"]
    macd_word = "死叉走弱" if tech["dif"] < tech["dea"] else "金叉走强"
    ma_word = "空头排列" if tech["ma5"] < tech["ma20"] < tech["ma60"] else (
        "多头排列" if tech["ma5"] > tech["ma20"] > tech["ma60"] else "交织")
    sign_word = "净偏空" if score < 0 else ("净偏多" if score > 0 else "多空均衡")

    reasoning = [
        {"n": 1, "title": "波动率底座",
         "text": f"取最近 60 个交易日的对数收益率，1 日标准差 {sigma * 100:.2f}%；"
                 f"样本超额峰度 {kurt:.2f}，反推自由度 v={df:.1f}，用 t 分布修正后 "
                 f"1 日波动 {sigma * 100:.2f}%、5 日 {sigma5 * 100:.2f}%；"
                 f"隔夜跳空 P90 为 {gap_p90 * 100:.2f}%，是日内波动的 {gap_p90 / max(sigma, 1e-9):.2f} 倍。"
                 f"波动率只决定这条路径带有多宽，不产生方向。"},
        {"n": 2, "title": "技术面逐项",
         "text": f"{'震荡' if abs(tech['total']) < 1 else ('偏多' if tech['total'] > 0 else '偏空')}"
                 f"（综合评分 {tech['total']:+.2f}）。均线: MA5 {_fmt(tech['ma5'])} / "
                 f"MA20 {_fmt(tech['ma20'])} / MA60 {_fmt(tech['ma60'])}，"
                 f"{'多头' if tech['total'] > 0 else '空头'}依据: 均线{ma_word}、MACD{macd_word}、"
                 f"{'、'.join(reasons[2:])}；ADX {tech['adx']:.1f}（{tech['regime']}市，"
                 f"趋势因子{'满权' if tech['damp'] == 1 else '75% 权重'}）。折算贡献 {tech['contrib']:+.2f} 分。"},
        {"n": 3, "title": "量仓与资金性质", "text": pos["text"]},
        {"n": 4, "title": "散户情绪", "text": sent["text"]},
        {"n": 5, "title": "附加因素（你填写的内容，本地规则识别）", "text": extra["text"]},
        {"n": 6, "title": "合成打分",
         "text": f"技术面 {tech['contrib']:+.2f}；量仓 {pos['contrib']:+.2f}；"
                 f"散户多空比 {sent['contrib']:+.2f}；附加因素 {extra['contrib']:+.2f}，"
                 f"合计 {score:+.2f}（区间 -3~+3），对应「{label}」。"
                 f"评分按 0.30×σ 的系数映射成日均对数漂移 {drift * 100:+.3f}%"
                 f"（上限 0.45σ = {0.45 * sigma * 100:.2f}%），避免把观点放大成不切实际的斜率。"},
        {"n": 7, "title": "3 个交易日 K 线推演",
         "text": f"以每日收盘中位路径定实体，用近 20 日日内振幅（{amp20 * 100:.2f}%）给出上下影线，"
                 f"并截到当日 90% 概率区间内 —— "
                 + "；".join(f"{p['label']} 开 {_fmt(p['open'])} 高 {_fmt(p['high'])} "
                             f"低 {_fmt(p['low'])} 收 {_fmt(p['close'])}（{p['pct']:+.2f}%）"
                             for p in projection) + "。"},
        {"n": 8, "title": "阶段高低与关键位",
         "text": f"第 1 阶段（T+1~T+3）预计在 {_fmt(stage1_low)} ~ {_fmt(stage1_high)} 之间运行，"
                 f"{center_word}；第 2 阶段（T+4~T+20）的压力位 {_fmt(p75_20)}、支撑位 {_fmt(p25_20)}，"
                 f"跌破支撑则本判断失效。现价上方的技术阻力: "
                 + ("、".join(f"{_fmt(x['price'])}（{x['label']}）" for x in levels["resistance"][:3]) or "上方无明显阻力")
                 + "；下方的技术支撑: "
                 + ("、".join(f"{_fmt(x['price'])}（{x['label']}）" for x in levels["support"][:3]) or "下方无明显支撑") + "。"},
        {"n": 9, "title": "概率分布",
         "text": f"20 个交易日后中位数 {_fmt(med20)}，70% 概率落在 {_fmt(p25_20)} ~ {_fmt(p75_20)}，"
                 f"90% 落在 {_fmt(p5_20)} ~ {_fmt(p95_20)}；中位数相对现价 "
                 f"{(med20 / last - 1) * 100:+.2f}%。概率只描述可能性，不构成收益承诺。"},
    ]

    warnings = []
    if sigma > 0.025:
        warnings.append(f"当前波动率处于高位（{sigma * 100:.2f}%/日），目标位与止损位都要按 ATR 放宽，否则容易被日内噪音打出局。")
    if extra["status"] == "unrecognized" and note:
        warnings.append("附加因素由本地关键词规则识别，遇到反讽、条件句（若…则…）可能误判，重要消息请以原文为准。")
    warnings.append("推演基于历史 60 个交易日的分布，遇到政策/地缘级别剧变会整体失效。")
    if sent["status"] == "missing":
        warnings.append("散户多空比缺失，情绪因子按 0 分处理，综合评分可能低估反向信号。")

    bt = backtest(kline, backtest_horizon) if with_backtest else None
    calib = _calibration_for(bt, score) if bt else None
    if calib:
        cal_text = (f"历史同档{calib['direction']} {calib['horizon']} 日胜率 {calib['hit_rate']:.1f}%"
                    f"（n={calib['n']}，95%CI {calib['ci_low']:.0f}–{calib['ci_high']:.0f}%，"
                    f"同期基准 {calib['base_rate']:.1f}%）")
    else:
        cal_text = "历史同档样本不足，暂不给校准胜率"

    verdict = (f"综合判断「{label}」；信号强度 {confidence}/100（内部一致性）；{cal_text}。"
               f"现价 {_fmt(last)}；未来 3 个交易日预计在 {_fmt(stage1_low)} ~ {_fmt(stage1_high)} "
               f"区间运行，其中枢在 {_fmt(pivot)} 附近；下一阶段（T+4~T+20）压力 {_fmt(p75_20)}、"
               f"支撑 {_fmt(p25_20)}，有效跌破支撑则本判断作废。")

    return {
        "instrument": instrument,
        "asof": kline[-1]["d"],
        "quote": {
            "last": _f(last), "prev_settle": _f(prev_settle),
            "change_pct": _f(change_pct), "high": _f(quote.get("high") if quote else highs[-1]),
            "low": _f(quote.get("low") if quote else lows[-1]),
            "open": _f(quote.get("open") if quote else opens[-1]),
            "volume": int(quote.get("volume") if quote else vols[-1]),
            "open_interest": int(pos["oi"]),
        },
        "volatility": {"sigma_daily": _f(sigma, 4), "sigma_5d": _f(sigma5, 4),
                       "df": _f(df, 1), "kurtosis": _f(kurt, 2),
                       "gap_p90": _f(gap_p90, 4), "gap_ratio": _f(gap_p90 / max(sigma, 1e-9), 2),
                       "amplitude20": _f(amp20, 4), "state": vol_state},
        "technical": tech, "position": pos, "sentiment": sent, "extra": extra,
        "composite": {"score": _f(score, 2), "label": label, "confidence": confidence,
                      "signal_strength": confidence,
                      "drift": _f(drift * 100, 4), "missing": missing,
                      "agreement": _f(agreement, 2)},
        "calibration": calib,
        "projection": {"days": projection,
                       "stage1": {"low": _f(stage1_low), "high": _f(stage1_high),
                                  "pivot": _f(pivot), "note": center_word},
                       "stage2": {"pressure": _f(p75_20), "support": _f(p25_20),
                                  "note": "来自 70% 概率通道 T+20"}},
        "cone": cone,
        "distribution": {"median20": _f(med20), "p25": _f(p25_20), "p75": _f(p75_20),
                         "p5": _f(p5_20), "p95": _f(p95_20),
                         "median_vs_now_pct": _f((med20 / last - 1) * 100)},
        "levels": levels,
        "kline": chart,
        "backtest": bt,
        "reasoning": reasoning,
        "warnings": warnings,
        "verdict": verdict,
        "source_note": "行情：新浪财经（主力连续/日K/持仓量）；快讯：金十数据。概率与推演为统计模拟，不构成投资建议。",
    }


def quick_view(instrument, kline, quote=None):
    """Small helper used by the news scanner to describe one instrument."""
    try:
        a = analyze(instrument, kline, quote=quote)
    except ValueError:
        return None
    last = a["quote"]["last"]
    high20 = a["levels"]["high20"]
    low20 = a["levels"]["low20"]
    pos_pct = (last - low20) / (high20 - low20) * 100 if high20 > low20 else 50
    return {
        "code": instrument["code"], "name": instrument["name"],
        "last": last, "change_pct": a["quote"]["change_pct"],
        "trend": _trend_word(a["quote"]["change_pct"]),
        "label": a["composite"]["label"],
        "tech_score": a["technical"]["total"],
        "position_pct": _f(pos_pct, 1),
        "high20": high20, "low20": low20,
        "oi": a["position"]["oi"], "oi_chg": a["position"]["oi_chg"],
        "vol_ratio": a["position"]["vol_ratio"],
        "position_desc": a["position"]["desc"],
        "boll_upper": a["levels"]["boll_upper"], "boll_lower": a["levels"]["boll_lower"],
        "atr": a["levels"]["atr"],
        "analysis": a,
    }
