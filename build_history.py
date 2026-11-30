"""Build an exchange-grade all-contract dataset and a return-linked
roll-adjusted continuous series for the eight research contracts.

CFFEX: direct official daily CSV (fast, parallel).
SHFE/INE: AKShare exchange daily endpoint.
DCE is not needed for IM/IF/IC/IH/SC/RB/CU/AU.

Run:
  python build_history.py --start 2017-01-01 --end 2026-10-29
"""
from __future__ import annotations

import argparse
import io
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests

from app import store

ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "qihuo.db"

TARGET_CODES = {
    "IM0": "IM", "IF0": "IF", "IC0": "IC", "IH0": "IH",
    "SC0": "SC", "RB0": "RB", "CU0": "CU", "AU0": "AU",
    "AG0": "AG", "AL0": "AL", "ZN0": "ZN", "HC0": "HC",
    "FU0": "FU", "BU0": "BU",
}
CFFEX_VARIETIES = {"IF", "IC", "IH", "IM"}
SHFE_VARIETIES = {"RB", "CU", "AU", "SC", "AG", "AL", "ZN", "HC", "FU", "BU"}
INE_VARIETIES = {"SC"}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126 Safari/537.36"


def _num(v):
    try:
        if pd.isna(v):
            return None
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _iso_date(v):
    s = str(v).strip()
    if re.fullmatch(r"\d{8}", s):
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return s[:10]


def _save(rows):
    if rows:
        store.save_exchange_rows(rows)


def fetch_cffex_day(d):
    ymd = d.strftime("%Y%m%d")
    url = f"http://www.cffex.com.cn/sj/hqsj/rtj/{ymd[:6]}/{ymd[6:]}/{ymd}_1.csv"
    try:
        resp = requests.get(url, headers={"User-Agent": UA}, timeout=10)
        if resp.status_code != 200 or not resp.content:
            return []
        resp.encoding = "gbk"
        df = pd.read_csv(io.StringIO(resp.text), encoding="gbk")
        df.columns = [str(c).strip() for c in df.columns]
        if "合约代码" not in df.columns:
            return []
        out = []
        for _, row in df.iterrows():
            sym = str(row.get("合约代码", "")).strip()
            if not sym or sym in ("小计", "合计"):
                continue
            m = re.match(r"^([A-Za-z]+)\d+", sym)
            if not m or m.group(1).upper() not in CFFEX_VARIETIES:
                continue
            out.append({
                "market": "CFFEX", "symbol": sym, "date": d.isoformat(),
                "open": _num(row.get("今开盘")), "high": _num(row.get("最高价")),
                "low": _num(row.get("最低价")), "close": _num(row.get("今收盘")),
                "volume": _num(row.get("成交量")), "open_interest": _num(row.get("持仓量")),
                "turnover": _num(row.get("成交金额")), "settle": _num(row.get("今结算")),
                "pre_settle": _num(row.get("前结算")), "variety": m.group(1).upper(),
            })
        return out
    except Exception:
        return []


def fetch_cffex(start, end, workers=6):
    dates = list(pd.bdate_range(start, end).date)
    print(f"CFFEX: {len(dates)} weekdays -> direct CSV, workers={workers}", flush=True)
    rows = []
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fetch_cffex_day, d): d for d in dates}
        for fut in as_completed(futures):
            rows.extend(fut.result())
            done += 1
            if done % 100 == 0:
                _save(rows)
                rows = []
                print(f"  CFFEX {done}/{len(dates)} days", flush=True)
    _save(rows)
    print("CFFEX done", flush=True)


def _normalize_czce(symbol, day):
    """CZCE uses 3-digit YMM codes; turn them into YYMM using the trade date."""
    m = re.match(r"^([A-Za-z]+)(\d{3})$", str(symbol))
    if not m:
        return symbol
    prefix, digits = m.group(1).upper(), m.group(2)
    year_digit, month = int(digits[0]), int(digits[1:])
    if month < 1 or month > 12:
        return symbol
    candidates = [y for y in range(day.year - 1, day.year + 3) if y % 10 == year_digit]
    if not candidates:
        return symbol
    year = min(candidates, key=lambda y: abs(y - day.year))
    return f"{prefix}{year % 100:02d}{month:02d}"


def fetch_akshare_market(market, start, end, varieties):
    import akshare as ak

    rows = []
    cur = start
    while cur <= end:
        year_end = min(end, date(cur.year, 12, 31))
        try:
            df = ak.get_futures_daily(start_date=cur.strftime("%Y%m%d"),
                                      end_date=year_end.strftime("%Y%m%d"),
                                      market=market)
        except Exception as exc:
            print(f"  {market} {cur.year} failed: {str(exc)[:100]}", flush=True)
            cur = year_end + timedelta(days=1)
            continue
        if df is not None and not df.empty:
            for _, row in df.iterrows():
                sym = str(row.get("symbol", "")).strip()
                raw_date = _iso_date(row.get("date"))
                if market == "CZCE":
                    try:
                        sym = _normalize_czce(sym, datetime.strptime(raw_date, "%Y-%m-%d").date())
                    except Exception:
                        pass
                variety = str(row.get("variety", "")).strip().upper()
                if not sym or (variety and variety not in varieties):
                    continue
                rows.append({
                    "market": market, "symbol": sym, "date": raw_date,
                    "open": _num(row.get("open")), "high": _num(row.get("high")),
                    "low": _num(row.get("low")), "close": _num(row.get("close")),
                    "volume": _num(row.get("volume")), "open_interest": _num(row.get("open_interest")),
                    "turnover": _num(row.get("turnover")), "settle": _num(row.get("settle")),
                    "pre_settle": _num(row.get("pre_settle")), "variety": variety,
                })
            _save(rows)
            rows = []
        print(f"  {market} {cur.year}: {0 if df is None else len(df)} rows", flush=True)
        cur = year_end + timedelta(days=1)


def build_continuous():
    conn = sqlite3.connect(DB)
    for code, variety in TARGET_CODES.items():
        raw = pd.read_sql_query(
            "SELECT symbol,date,close,open_interest,volume,pre_settle FROM exchange_daily WHERE variety=?",
            conn, params=(variety,),
        )
        if raw.empty:
            print(f"{code}: no raw rows", flush=True)
            continue
        raw = raw.dropna(subset=["close"])
        raw = raw[raw["close"] > 0].copy()
        raw["open_interest"] = pd.to_numeric(raw["open_interest"], errors="coerce").fillna(0)
        raw["volume"] = pd.to_numeric(raw["volume"], errors="coerce").fillna(0)
        raw["pre_settle"] = pd.to_numeric(raw["pre_settle"], errors="coerce")
        raw["date"] = raw["date"].astype(str)
        raw = raw.sort_values(["symbol", "date"])
        raw["prev_close"] = raw.groupby("symbol")["close"].shift(1)
        # Dominant contract by open interest; volume is the tie-breaker.
        main = raw.sort_values(["date", "open_interest", "volume"],
                               ascending=[True, False, False]).drop_duplicates("date", keep="first")
        main = main.sort_values("date").reset_index(drop=True)
        if main.empty:
            continue
        rows = []
        equity = 1.0
        for _, r in main.iterrows():
            close = float(r["close"])
            prev = r["prev_close"]
            if pd.notna(prev) and float(prev) > 0:
                ret = close / float(prev) - 1.0
            elif pd.notna(r["pre_settle"]) and float(r["pre_settle"]) > 0:
                ret = close / float(r["pre_settle"]) - 1.0
            else:
                ret = 0.0
            if abs(ret) > 0.5:  # data glitch / bad row
                ret = 0.0
            equity *= (1.0 + ret)
            rows.append({
                "date": r["date"], "close_adj": round(equity, 6), "ret": round(ret, 8),
                "open_interest": float(r["open_interest"]), "volume": float(r["volume"]),
                "contract": r["symbol"],
            })
        store.clear_continuous(code)
        store.save_continuous_rows(code, rows)
        print(f"{code}: {len(rows)} days {rows[0]['date']} -> {rows[-1]['date']}", flush=True)
        # A small audit against the raw exchange row.
        for row in rows[::max(1, len(rows)//3)][:3]:
            check = raw[(raw["date"] == row["date"]) & (raw["symbol"] == row["contract"])]
            if not check.empty:
                print(f"  audit {code} {row['date']} {row['contract']} close={check.iloc[0]['close']} oi={check.iloc[0]['open_interest']}", flush=True)
    conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2017-01-01")
    ap.add_argument("--end", default=datetime.now().strftime("%Y-%m-%d"))
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--skip-fetch", action="store_true")
    ap.add_argument("--skip-cffex", action="store_true")
    args = ap.parse_args()
    start = datetime.strptime(args.start, "%Y-%m-%d").date()
    end = datetime.strptime(args.end, "%Y-%m-%d").date()

    t0 = time.time()
    if not args.skip_fetch:
        if not args.skip_cffex:
            fetch_cffex(start, end, args.workers)
        fetch_akshare_market("SHFE", start, end, SHFE_VARIETIES)
        fetch_akshare_market("INE", max(start, date(2018, 3, 26)), end, INE_VARIETIES)
    build_continuous()
    print(f"done in {round(time.time() - t0, 1)}s", flush=True)


if __name__ == "__main__":
    main()
