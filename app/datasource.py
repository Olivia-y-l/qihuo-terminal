"""Data sources.

Quotes + daily K-line: Sina Finance (public, GBK encoded).
News flash: Jin10 (public flash API, the same feed shown in the screenshots).
Fallbacks: Eastmoney 7x24 for news, memory cache for quotes/klines.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta

import httpx

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

INSTRUMENTS = [
    {"code": "IM0", "name": "中证1000股指", "short": "IM", "exchange": "中金所", "sector": "股指",
     "aliases": ["中证1000", "IM", "小盘股", "小盘"]},
    {"code": "IF0", "name": "沪深300股指", "short": "IF", "exchange": "中金所", "sector": "股指",
     "aliases": ["沪深300", "IF", "大盘股"]},
    {"code": "IC0", "name": "中证500股指", "short": "IC", "exchange": "中金所", "sector": "股指",
     "aliases": ["中证500", "IC", "中盘股"]},
    {"code": "IH0", "name": "上证50股指", "short": "IH", "exchange": "中金所", "sector": "股指",
     "aliases": ["上证50", "IH", "权重股"]},
    {"code": "SC0", "name": "上海原油", "short": "SC", "exchange": "上期能源", "sector": "能化",
     "aliases": ["原油", "油价", "石油", "布伦特", "WTI", "OPEC", "伊朗", "沙特", "俄油"]},
    {"code": "FU0", "name": "燃油", "short": "FU", "exchange": "上期所", "sector": "能化",
     "aliases": ["燃油", "燃料油"]},
    {"code": "BU0", "name": "沥青", "short": "BU", "exchange": "上期所", "sector": "能化",
     "aliases": ["沥青"]},
    {"code": "LU0", "name": "低硫燃油", "short": "LU", "exchange": "上期能源", "sector": "能化",
     "aliases": ["低硫燃油", "低硫"]},
    {"code": "PG0", "name": "LPG", "short": "PG", "exchange": "大商所", "sector": "能化",
     "aliases": ["LPG", "液化气", "液化石油气"]},
    {"code": "EB0", "name": "苯乙烯", "short": "EB", "exchange": "大商所", "sector": "能化",
     "aliases": ["苯乙烯"]},
    {"code": "TA0", "name": "PTA", "short": "TA", "exchange": "郑商所", "sector": "能化",
     "aliases": ["PTA", "精对苯二甲酸"]},
    {"code": "MA0", "name": "甲醇", "short": "MA", "exchange": "郑商所", "sector": "能化",
     "aliases": ["甲醇"]},
    {"code": "RB0", "name": "螺纹钢", "short": "RB", "exchange": "上期所", "sector": "黑色",
     "aliases": ["螺纹钢", "螺纹", "钢材"]},
    {"code": "HC0", "name": "热卷", "short": "HC", "exchange": "上期所", "sector": "黑色",
     "aliases": ["热卷", "热轧卷板"]},
    {"code": "I0", "name": "铁矿石", "short": "I", "exchange": "大商所", "sector": "黑色",
     "aliases": ["铁矿石", "铁矿", "澳洲矿", "巴西矿"]},
    {"code": "JM0", "name": "焦煤", "short": "JM", "exchange": "大商所", "sector": "黑色",
     "aliases": ["焦煤", "炼焦煤"]},
    {"code": "J0", "name": "焦炭", "short": "J", "exchange": "大商所", "sector": "黑色",
     "aliases": ["焦炭"]},
    {"code": "CU0", "name": "沪铜", "short": "CU", "exchange": "上期所", "sector": "有色",
     "aliases": ["铜", "沪铜", "LME铜"]},
    {"code": "AL0", "name": "沪铝", "short": "AL", "exchange": "上期所", "sector": "有色",
     "aliases": ["铝", "沪铝"]},
    {"code": "ZN0", "name": "沪锌", "short": "ZN", "exchange": "上期所", "sector": "有色",
     "aliases": ["锌", "沪锌"]},
    {"code": "AU0", "name": "沪金", "short": "AU", "exchange": "上期所", "sector": "贵金属",
     "aliases": ["黄金", "沪金", "金价"]},
    {"code": "AG0", "name": "沪银", "short": "AG", "exchange": "上期所", "sector": "贵金属",
     "aliases": ["白银", "沪银", "银价"]},
    {"code": "M0", "name": "豆粕", "short": "M", "exchange": "大商所", "sector": "农产品",
     "aliases": ["豆粕"]},
    {"code": "Y0", "name": "豆油", "short": "Y", "exchange": "大商所", "sector": "农产品",
     "aliases": ["豆油"]},
    {"code": "P0", "name": "棕榈油", "short": "P", "exchange": "大商所", "sector": "农产品",
     "aliases": ["棕榈油", "棕榈"]},
    {"code": "C0", "name": "玉米", "short": "C", "exchange": "大商所", "sector": "农产品",
     "aliases": ["玉米"]},
    {"code": "SR0", "name": "白糖", "short": "SR", "exchange": "郑商所", "sector": "农产品",
     "aliases": ["白糖", "原糖"]},
    {"code": "CF0", "name": "棉花", "short": "CF", "exchange": "郑商所", "sector": "农产品",
     "aliases": ["棉花"]},
]

BY_CODE = {i["code"]: i for i in INSTRUMENTS}

_quote_cache: dict[str, tuple[float, dict]] = {}
_kline_cache: dict[str, tuple[float, list]] = {}
_news_cache: dict[str, tuple[float, list]] = {}
_etf_quote_cache: dict[str, tuple[float, dict]] = {}
_etf_daily_cache: dict[str, tuple[float, list]] = {}
_etf_intraday_cache: dict[str, tuple[float, list]] = {}
_etf_share_cache: dict[str, tuple[float, float]] = {}

QUOTE_TTL = 5.0
KLINE_TTL = 60.0
NEWS_TTL = 30.0
ETF_QUOTE_TTL = 5.0
ETF_DAILY_TTL = 300.0
ETF_INTRADAY_TTL = 21600.0
ETF_SHARE_TTL = 60.0


def _client():
    return httpx.Client(timeout=12, headers={"User-Agent": UA}, follow_redirects=True)


def get_quotes(codes):
    """Return {code: quote dict} using Sina's batch quote endpoint."""
    now = time.time()
    out, todo = {}, []
    for c in codes:
        cached = _quote_cache.get(c)
        if cached and now - cached[0] < QUOTE_TTL:
            out[c] = cached[1]
        else:
            todo.append(c)
    if not todo:
        return out
    url = "https://hq.sinajs.cn/list=" + ",".join("nf_" + c for c in todo)
    try:
        with _client() as cli:
            resp = cli.get(url, headers={"Referer": "https://finance.sina.com.cn"})
        resp.encoding = "gbk"
        for line in resp.text.splitlines():
            m = re.match(r'var hq_str_nf_([A-Za-z0-9]+)="(.*)";?', line.strip())
            if not m:
                continue
            code, payload = m.group(1), m.group(2)
            if not payload:
                continue
            q = _parse_quote(payload)
            if q:
                _quote_cache[code] = (time.time(), q)
                out[code] = q
    except Exception:
        pass
    return out


def _to_float(x, default=None):
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


def _parse_quote(payload):
    parts = payload.split(",")
    if len(parts) < 8:
        return None
    if _to_float(parts[0]) is not None:
        # CFFEX layout: open,high,low,last,volume,amount,oi,settle,...,prev_close,prev_settle,...
        if len(parts) < 15:
            return None
        date_idx = next((i for i, p in enumerate(parts) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p)), None)
        return {
            "open": _to_float(parts[0]), "high": _to_float(parts[1]),
            "low": _to_float(parts[2]), "last": _to_float(parts[3]),
            "volume": int(_to_float(parts[4], 0)), "open_interest": int(_to_float(parts[6], 0)),
            "settle": _to_float(parts[7]), "prev_close": _to_float(parts[13]),
            "prev_settle": _to_float(parts[14]),
            "date": parts[date_idx] if date_idx is not None else "",
            "time": parts[date_idx + 1] if date_idx is not None and date_idx + 1 < len(parts) else "",
        }
    # Commodity layout: name,time,open,high,low,?,bid,ask,last,settle,prev_settle,...,oi,volume,...
    if len(parts) < 15:
        return None
    raw_time = str(parts[1]).strip() if len(parts) > 1 else ""
    time_text = f"{raw_time[:2]}:{raw_time[2:4]}:{raw_time[4:]}" if re.fullmatch(r"\d{6}", raw_time) else ""
    date_idx = next((i for i, p in enumerate(parts) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p)), None)
    return {
        "name": parts[0], "open": _to_float(parts[2]), "high": _to_float(parts[3]),
        "low": _to_float(parts[4]), "last": _to_float(parts[8]),
        "settle": _to_float(parts[9]), "prev_settle": _to_float(parts[10]),
        "open_interest": int(_to_float(parts[13], 0)),
        "volume": int(_to_float(parts[14], 0)),
        "prev_close": _to_float(parts[5]),
        "date": parts[date_idx] if date_idx is not None else "",
        "time": time_text,
    }


def get_kline(code, days=140, force=False):
    """Daily K-line from Sina. Fields: d,o,h,l,c,v(volume),p(open interest),s(settle)."""
    cached = _kline_cache.get(code)
    if cached and not force and time.time() - cached[0] < KLINE_TTL:
        return cached[1][-days:]
    url = ("https://stock.finance.sina.com.cn/futures/api/jsonp.php/var%20_=/"
           f"InnerFuturesNewService.getDailyKLine?symbol={code}")
    with _client() as cli:
        resp = cli.get(url)
    text = resp.text
    start, end = text.find("(["), text.rfind("])")
    if start < 0 or end < 0:
        raise RuntimeError(f"K线接口返回异常: {code}")
    rows = json.loads(text[start + 1:end + 1])
    data = []
    for r in rows:
        try:
            data.append({
                "d": r["d"], "o": float(r["o"]), "h": float(r["h"]),
                "l": float(r["l"]), "c": float(r["c"]),
                "v": float(r.get("v") or 0), "p": float(r.get("p") or 0),
                "s": float(r.get("s") or 0),
            })
        except (KeyError, TypeError, ValueError):
            continue
    if not data:
        raise RuntimeError(f"K线数据为空: {code}")
    _kline_cache[code] = (time.time(), data)
    return data[-days:]


_HTML = re.compile(r"<[^>]+>")


def _clean(text):
    return _HTML.sub("", text or "").replace("&nbsp;", " ").replace("\u200b", "").strip()


def get_news(limit=40, max_time=None):
    """Jin10 flash feed. Public endpoint used by jin10.com web app."""
    key = f"{limit}:{max_time or ''}"
    cached = _news_cache.get(key)
    if cached and time.time() - cached[0] < NEWS_TTL:
        return cached[1]
    params = {"channel": "-8200", "vip": "1"}
    if max_time:
        params["max_time"] = max_time
    headers = {"x-app-id": "bVBF4FyRTn5NJF5n", "x-version": "1.0.0",
               "Referer": "https://www.jin10.com/", "User-Agent": UA}
    items = []
    try:
        with _client() as cli:
            resp = cli.get("https://flash-api.jin10.com/get_flash_list", params=params, headers=headers)
        payload = resp.json()
        for row in payload.get("data") or []:
            data = row.get("data") or {}
            content = _clean(data.get("content") or data.get("title") or "")
            if not content:
                continue
            items.append({
                "id": row.get("id"),
                "time": row.get("time"),
                "content": content,
                "important": int(row.get("important") or 0),
                "source": data.get("source") or "金十数据",
                "link": data.get("source_link") or "",
                "tags": [t.get("name") for t in (row.get("tags") or []) if t.get("name")],
            })
    except Exception:
        items = []

    if not items:
        items = _eastmoney_flash(limit)

    items.sort(key=lambda x: x["time"] or "", reverse=True)
    items = items[:limit]
    _news_cache[key] = (time.time(), items)
    return items


def _eastmoney_flash(limit):
    url = f"https://newsapi.eastmoney.com/kuaixun/v1/getlist_102_ajaxResult_{limit}_1_.html"
    out = []
    try:
        with _client() as cli:
            resp = cli.get(url)
        resp.encoding = "utf-8"
        text = resp.text.strip()
        if text.startswith("var ajaxResult="):
            text = text[len("var ajaxResult="):]
        text = text.strip().rstrip(";")
        payload = json.loads(text)
        for row in payload.get("LivesList") or []:
            content = _clean(row.get("digest") or row.get("title") or "")
            if not content:
                continue
            t = row.get("showtime") or ""
            out.append({
                "id": row.get("id"), "time": t, "content": content,
                "important": 0, "source": "东方财富", "link": row.get("url_w") or "",
                "tags": [],
            })
    except Exception:
        pass
    return out


def get_quote_map(codes):
    return get_quotes(codes)


def _etf_live_window(now=None):
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    minutes = now.hour * 60 + now.minute
    return (9 * 60 + 30 <= minutes < 11 * 60 + 30) or (13 * 60 <= minutes < 15 * 60)


def _tencent_etf_quotes(codes):
    """Tencent fallback with the latest session's close when Sina returns 0."""
    out = {}
    if not codes:
        return out
    url = "https://qt.gtimg.cn/q=" + ",".join(codes)
    try:
        with _client() as cli:
            resp = cli.get(url, headers={"Referer": "https://gu.qq.com/"})
        resp.encoding = "gbk"
        live = _etf_live_window()
        for line in resp.text.splitlines():
            if '="' not in line:
                continue
            code = line.split("=")[0].replace("v_", "")
            try:
                payload = line.split('="', 1)[1].rsplit('";', 1)[0]
                parts = payload.split("~")
                last = _to_float(parts[3])
                prev = _to_float(parts[4])
                if not last or last <= 0:
                    continue
                # Tencent field 57 is 万元 with decimals; field 37 is the
                # rounded 万元 value.  Convert either to yuan.
                amount_wan = _to_float(parts[57]) if len(parts) > 57 else None
                if not amount_wan:
                    amount_wan = _to_float(parts[37]) if len(parts) > 37 else None
                amount = amount_wan * 1e4 if amount_wan else 0.0
                stamp = parts[30] if len(parts) > 30 else ""
                date, tm = "", ""
                if re.fullmatch(r"\d{14}", stamp or ""):
                    date = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}"
                    tm = f"{stamp[8:10]}:{stamp[10:12]}:{stamp[12:14]}"
                q = {
                    "name": parts[1] if len(parts) > 1 else code,
                    "open": _to_float(parts[5]) if len(parts) > 5 else None,
                    "prev_close": prev,
                    "last": last,
                    "high": _to_float(parts[33]) if len(parts) > 33 else None,
                    "low": _to_float(parts[34]) if len(parts) > 34 else None,
                    "volume": _to_float(parts[6], 0) if len(parts) > 6 else 0,
                    "amount": amount,
                    "date": date, "time": tm,
                    "price_type": "delayed" if live else "prev_close",
                    "source": "tencent",
                }
                _etf_quote_cache[code] = (time.time(), q)
                out[code] = q
            except (IndexError, TypeError, ValueError):
                continue
    except Exception:
        pass
    return out


def get_etf_quotes(codes):
    """Realtime ETF quotes (Sina stock-style feed, Tencent fallback)."""
    now = time.time()
    out, todo = {}, []
    for c in codes:
        cached = _etf_quote_cache.get(c)
        if cached and now - cached[0] < ETF_QUOTE_TTL:
            out[c] = cached[1]
        else:
            todo.append(c)
    if not todo:
        return out
    url = "https://hq.sinajs.cn/list=" + ",".join(todo)
    try:
        with _client() as cli:
            resp = cli.get(url, headers={"Referer": "https://finance.sina.com.cn"})
        resp.encoding = "gbk"
        for line in resp.text.splitlines():
            m = re.match(r'var hq_str_([a-z]{2}\d{6})="(.*)";?', line.strip())
            if not m:
                continue
            code, payload = m.group(1), m.group(2)
            parts = payload.split(",")
            if len(parts) < 32:
                continue
            date_idx = next((i for i, p in enumerate(parts) if re.match(r"\d{4}-\d{2}-\d{2}", p)), None)
            if date_idx is None:
                continue
            q = {
                "name": parts[0],
                "open": _to_float(parts[1]),
                "prev_close": _to_float(parts[2]),
                "last": _to_float(parts[3]),
                "high": _to_float(parts[4]),
                "low": _to_float(parts[5]),
                "volume": _to_float(parts[8], 0),
                "amount": _to_float(parts[9], 0),
                "date": parts[date_idx],
                "time": parts[date_idx + 1] if date_idx + 1 < len(parts) else "",
                "price_type": "live",
                "source": "sina",
            }
            if q["last"]:
                _etf_quote_cache[code] = (time.time(), q)
                out[code] = q
    except Exception:
        pass
    missing = [c for c in todo if c not in out]
    if missing:
        out.update(_tencent_etf_quotes(missing))
    return out


def get_etf_daily(code, days=30):
    cached = _etf_daily_cache.get(code)
    if cached and time.time() - cached[0] < ETF_DAILY_TTL:
        return cached[1][-days:]
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           f"CN_MarketData.getKLineData?symbol={code}&scale=240&ma=no&datalen={max(30, days)}")
    rows = []
    try:
        with _client() as cli:
            resp = cli.get(url)
        payload = resp.json()
        if isinstance(payload, list):
            for r in payload:
                try:
                    close = float(r["close"])
                    volume = float(r.get("volume") or 0)
                    rows.append({
                        "d": r["day"], "o": float(r["open"]), "h": float(r["high"]),
                        "l": float(r["low"]), "c": close, "v": volume,
                        "amount": volume * close,
                    })
                except (KeyError, TypeError, ValueError):
                    continue
    except Exception:
        rows = []
    _etf_daily_cache[code] = (time.time(), rows)
    return rows[-days:]


def get_etf_intraday(code, days=5):
    """5-minute ETF bars for building a time-of-day volume profile."""
    cached = _etf_intraday_cache.get(code)
    if cached and time.time() - cached[0] < ETF_INTRADAY_TTL:
        return cached[1]
    url = ("https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
           f"CN_MarketData.getKLineData?symbol={code}&scale=5&ma=no&datalen={max(48, days * 48)}")
    out = []
    try:
        with _client() as cli:
            resp = cli.get(url)
        rows = resp.json()
        if isinstance(rows, list):
            for r in rows:
                try:
                    close = float(r["close"])
                    volume = float(r.get("volume") or 0)
                    out.append({
                        "d": r["day"], "c": close, "v": volume,
                        "amount": volume * close,
                    })
                except (KeyError, TypeError, ValueError):
                    continue
    except Exception:
        out = []
    _etf_intraday_cache[code] = (time.time(), out)
    return out


def get_etf_shares(codes):
    now = time.time()
    out, todo = {}, []
    for c in codes:
        cached = _etf_share_cache.get(c)
        if cached and now - cached[0] < ETF_SHARE_TTL:
            out[c] = cached[1]
        else:
            todo.append(c)
    if not todo:
        return out
    url = "https://qt.gtimg.cn/q=" + ",".join(todo)
    try:
        with _client() as cli:
            resp = cli.get(url, headers={"Referer": "https://gu.qq.com/"})
        resp.encoding = "gbk"
        for line in resp.text.splitlines():
            if '="' not in line:
                continue
            code = line.split("=")[0].replace("v_", "")
            try:
                payload = line.split('="', 1)[1].rsplit('";', 1)[0]
                parts = payload.split("~")
                shares = _to_float(parts[72]) if len(parts) > 72 else None
            except (IndexError, ValueError):
                shares = None
            if shares and shares > 0:
                _etf_share_cache[code] = (time.time(), shares)
                out[code] = shares
    except Exception:
        pass
    return out


def market_status():
    now = datetime.now()
    t = now.hour * 60 + now.minute
    weekday = now.weekday()
    if weekday >= 5:
        return "休市"
    if 9 * 60 + 30 <= t < 11 * 60 + 30 or 13 * 60 <= t < 15 * 60:
        return "交易中"
    if 21 * 60 <= t < 23 * 60:
        return "夜盘"
    return "已收盘"


def _next_weekday(d):
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def get_calendar(days=14):
    """Recurring macro/market events, computed locally. Verify against official sources."""
    now = datetime.now()
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    events = []

    def add(dt, time_str, title, source, stars):
        if today <= dt <= today + timedelta(days=days):
            events.append({"date": dt.strftime("%m-%d"), "weekday": "周" + "一二三四五六日"[dt.weekday()],
                           "time": time_str, "title": title, "source": source, "stars": stars})

    for i in range(1, days + 1):
        d = today + timedelta(days=i)
        if d.weekday() < 5:
            add(d, "15:30 后", "交易所持仓排名（会员多空）", "中金所/上期所/大商所/郑商所", 2)
            break

    # Weekly: EIA Wed, API Tue, CFTC Fri (report lands early next day Beijing time)
    for i in range(days + 1):
        d = _next_weekday(today + timedelta(days=i))
        if d.weekday() == 2:
            add(d, "23:30（冬令时）", "EIA 原油库存周报", "美国能源信息署", 3)
        if d.weekday() == 1:
            add(d, "次日 04:30", "API 原油库存（EIA 前瞻）", "美国石油协会", 1)
        if d.weekday() == 4:
            add(d, "次日 04:30", "CFTC 持仓报告（基金净持仓）", "美国商品期货交易委员会", 2)

    # Monthly: PMI last day, LPR 20th, non-farm first Friday
    for month_offset in (0, 1):
        y, m = today.year, today.month + month_offset
        if m > 12:
            y, m = y + 1, m - 12
        last = (datetime(y + (m == 12), 1 if m == 12 else m + 1, 1) - timedelta(days=1))
        add(last, "09:30", "中国官方制造业 PMI", "国家统计局", 4)
        add(datetime(y, m, 20), "09:15", "中国 LPR 报价", "全国银行间同业拆借中心", 3)
        first = datetime(y, m, 1)
        while first.weekday() != 4:
            first += timedelta(days=1)
        add(first, "20:30（冬令时 21:30）", "美国非农就业报告", "美国劳工部", 4)

    events.sort(key=lambda e: (e["date"], e["time"]))
    return events[:12]
