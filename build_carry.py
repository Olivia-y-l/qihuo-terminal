"""Build annualized near/far carry from the exchange all-contract table."""
from __future__ import annotations

import math
import re
import sqlite3
from pathlib import Path

import pandas as pd

from app import store

DB = Path(__file__).resolve().parent / "data" / "qihuo.db"
TARGET_CODES = {
    "IM0": "IM", "IF0": "IF", "IC0": "IC", "IH0": "IH",
    "SC0": "SC", "RB0": "RB", "CU0": "CU", "AU0": "AU",
    "AG0": "AG", "AL0": "AL", "ZN0": "ZN", "HC0": "HC",
    "FU0": "FU", "BU0": "BU",
}


def expiry_month(symbol):
    m = re.search(r"(\d{2})(\d{2})$", str(symbol))
    if not m:
        return None
    yy, mm = int(m.group(1)), int(m.group(2))
    if mm < 1 or mm > 12:
        return None
    return (2000 + yy) * 12 + mm


def build():
    conn = sqlite3.connect(DB)
    for code, variety in TARGET_CODES.items():
        df = pd.read_sql_query(
            "SELECT symbol,date,close,open_interest,volume FROM exchange_daily WHERE variety=?",
            conn, params=(variety,),
        )
        if df.empty:
            print(code, "no data")
            continue
        for col in ("close", "open_interest", "volume"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df = df.dropna(subset=["close"])
        df = df[df["close"] > 0]
        df["contract_month"] = df["symbol"].map(expiry_month)
        df = df.dropna(subset=["contract_month"])
        rows = []
        for date, group in df.groupby("date"):
            group = group.sort_values(["open_interest", "volume"], ascending=False)
            near = group.iloc[0]
            later = group[group["contract_month"] > near["contract_month"]]
            if later.empty:
                continue
            far = later.sort_values(["open_interest", "volume"], ascending=False).iloc[0]
            months = float(far["contract_month"] - near["contract_month"])
            if months <= 0:
                continue
            carry = math.log(float(near["close"]) / float(far["close"])) * 12.0 / months
            rows.append({
                "date": date, "carry": round(carry, 6),
                "near_contract": near["symbol"], "far_contract": far["symbol"],
                "months": months,
            })
        store.clear_carry(code)
        store.save_carry_rows(code, rows)
        if rows:
            sample = rows[len(rows) // 2]
            print(f"{code}: {len(rows)} days {rows[0]['date']} -> {rows[-1]['date']} "
                  f"sample {sample['date']} {sample['near_contract']}/{sample['far_contract']} "
                  f"months={sample['months']:.0f} carry={sample['carry']:+.4f}")
        else:
            print(code, "no carry rows")
    conn.close()


if __name__ == "__main__":
    build()
