"""Background alert engine: Jin10 polling, market-close reminders, SSE hub and webhooks."""
from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime

import httpx

from . import config, datasource, etf, impact, llm, store

log = logging.getLogger("qihuo.alerts")

MAJOR = ["IM0", "IF0", "IC0", "IH0", "SC0", "RB0"]
SESSIONS = [
    {"name": "上午", "warn": "11:25", "close": "11:30"},
    {"name": "下午", "warn": "14:55", "close": "15:00"},
    {"name": "夜盘", "warn": "22:55", "close": "23:00"},
]


class AlertHub:
    def __init__(self):
        self._queues = set()

    def subscribe(self):
        q = asyncio.Queue(maxsize=100)
        self._queues.add(q)
        return q

    def unsubscribe(self, q):
        self._queues.discard(q)

    async def publish(self, event):
        for q in list(self._queues):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass


hub = AlertHub()
_state = {"task": None, "running": False, "primed": False}


def _ts():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _title(text):
    text = (text or "").strip()
    m = re.match(r"^【([^】]{2,80})】", text)
    if m:
        return m.group(1).strip()
    # Long market wraps often start with "亚股1." / "1."; use the first
    # sentence as the list title instead of hard-cutting at 36 characters.
    text = re.sub(r"^\s*(?:亚股|欧股|美股|港股|国内新闻|国际新闻)\s*\d+\s*[.、]\s*", "", text)
    text = re.sub(r"^\s*\d+\s*[.、]\s*", "", text)
    text = text.replace(chr(10), "。")
    first = re.split(r"[。；;！!？?]", text, maxsplit=1)[0].strip()
    return (first or text)[:60].strip()


_PUNCT = re.compile(r"[^\w\u4e00-\u9fff]+")


def _shingles(text, n=2):
    clean = _PUNCT.sub("", text or "")[:400]
    return {clean[i:i + n] for i in range(max(0, len(clean) - n + 1))}


def _is_duplicate_news(text):
    """Same-event flashes often share most 2-character shingles."""
    current = _shingles(text)
    if len(current) < 6:
        return False
    for old in store.recent_news(90):
        other = _shingles(old)
        if not other:
            continue
        union = len(current | other)
        if union and len(current & other) / union >= 0.55:
            return True
    return False


def _pct(q):
    prev = q.get("prev_settle") or q.get("prev_close") or 0
    return (q["last"] / prev - 1) * 100 if prev else 0.0


def quote_summary():
    quotes = datasource.get_quotes(MAJOR)
    lines = []
    for code in MAJOR:
        q = quotes.get(code)
        if not q:
            continue
        inst = datasource.BY_CODE[code]
        lines.append(f'{inst["short"]} {q["last"]:,.2f} {_pct(q):+.2f}%')
    return lines


def _webhook_body(kind, title, content):
    s = config.load_settings()["alerts"]
    text = f"【{title}】\n{content}"[:1800]
    typ = s.get("webhook_type", "")
    if "飞书" in typ:
        return {"msg_type": "text", "content": {"text": text}}
    if "通用" in typ or "自定义" in typ:
        return {"title": title, "content": content, "kind": kind, "ts": _ts()}
    # 企业微信 / 钉钉 都是 msgtype=text
    return {"msgtype": "text", "text": {"content": text}}


def push_webhook(kind, title, content):
    s = config.load_settings()["alerts"]
    url = s.get("webhook_url") or ""
    if not url:
        return {"ok": False, "error": "未配置 Webhook URL"}
    body = _webhook_body(kind, title, content)
    last_error = "请求失败"
    for attempt in range(3):
        try:
            with httpx.Client(timeout=8) as cli:
                resp = cli.post(url, json=body)
            if resp.status_code >= 500 or resp.status_code == 429:
                last_error = f"HTTP {resp.status_code}"
            elif resp.status_code >= 300:
                return {"ok": False, "error": f"HTTP {resp.status_code}"}
            else:
                try:
                    data = resp.json()
                    if isinstance(data, dict):
                        code = data.get("errcode", data.get("code"))
                        if code not in (None, 0):
                            return {"ok": False, "error": f"Webhook 返回 {code}: {data.get('errmsg', '')}"}
                except Exception:
                    pass
                return {"ok": True}
        except Exception as exc:
            last_error = str(exc)[:160]
        if attempt < 2:
            time.sleep(1.2 * (attempt + 1))
    log.warning("webhook push failed after retries: %s", last_error)
    return {"ok": False, "error": last_error}


def test_webhook():
    return push_webhook("test", "测试消息", "期货研判终端 Webhook 连接正常。")


async def publish_alert(kind, title, content, direction="", strength=0, payload=None):
    alert_id = await asyncio.to_thread(
        store.save_alert, kind, title, content, direction, strength, payload
    )
    event = {
        "id": alert_id, "ts": _ts(), "kind": kind, "title": title,
        "content": content, "direction": direction, "strength": strength,
        "payload": payload,
    }
    await hub.publish(event)
    if config.load_settings()["alerts"].get("webhook_url"):
        asyncio.create_task(asyncio.to_thread(push_webhook, kind, title, content))
    return event


async def analyze_and_alert(text, source="金十数据"):
    s = config.load_settings()["alerts"]
    res = await asyncio.to_thread(llm.analyze_news, text, bool(s.get("auto_llm", True)))
    items = res.get("items") or []
    if not items:
        return None
    max_strength = max(int(i.get("strength") or 0) for i in items)
    if max_strength < int(s.get("min_strength", 3)):
        return None
    enriched = await asyncio.to_thread(impact.enrich, items, text)
    enriched = [i for i in enriched if i.get("ok")]
    if not enriched:
        return None
    enriched.sort(key=lambda x: (x.get("strength") or 0), reverse=True)
    top = enriched[0]
    res["items"] = enriched
    res["impact_strength"] = max_strength
    res["text"] = text
    res["source"] = source
    res["generated_at"] = _ts()
    res["sources"] = [
        {"name": "金十数据 · 快讯", "link": "https://www.jin10.com/"},
        {"name": "新浪财经 · 期货行情", "link": "https://finance.sina.com.cn/futures/"},
    ]
    res["disclaimer"] = "消息面判读由模型生成，可能误判反讽与条件句；交易请以盘面与官方原文为准。"
    return await publish_alert(
        "news", _title(text), text, top.get("direction", "中性"),
        max_strength, res,
    )


async def poll_news():
    items = await asyncio.to_thread(datasource.get_news, 30)
    if not items:
        return
    unseen = [i for i in items if not store.is_news_seen(i["id"])]
    if not unseen:
        return
    if not _state["primed"]:
        # Do not spam the 30 backlog items on first start; start from the next new one.
        store.mark_news_seen([i["id"] for i in unseen])
        _state["primed"] = True
        return

    analyzed = 0
    for n in unseen:
        store.mark_news_seen([n["id"]])
        if analyzed >= 2:
            continue
        probe = llm._rule_analyze(n["content"])
        if not probe.get("items"):
            continue
        if _is_duplicate_news(n["content"]):
            continue
        try:
            event = await analyze_and_alert(n["content"], n.get("source") or "金十数据")
            if event:
                analyzed += 1
        except Exception:
            log.exception("auto news analysis failed")


def _close_message(session, kind):
    lines = quote_summary()
    body = "\n".join(lines) if lines else "行情暂不可用。"
    etf_line = etf.close_line()
    if etf_line:
        body += "\n" + etf_line
    if kind == "warn":
        title = f"收盘提示 · {session['name']}距收盘 5 分钟"
        body += "\n\n检查持仓、条件单和资金占用；夜盘与次日风险请提前安排。"
    else:
        title = f"收盘提示 · {session['name']}已收盘"
        body += "\n\n今日行情已定盘，夜盘/次日开盘请留意隔夜外盘与突发消息。"
    return title, body, {"session": session["name"], "type": kind, "quotes": lines}


async def poll_etf():
    now = datetime.now()
    if not etf.is_trading(now):
        return
    if now.strftime("%Y-%m-%d") in (config.load_settings()["alerts"].get("holidays") or []):
        return
    minutes = now.hour * 60 + now.minute
    # Skip the noisy first half hour; the pace estimate needs some volume.
    if minutes < 10 * 60 or minutes > 14 * 60 + 55:
        return
    sensitivity = config.load_settings()["alerts"].get("etf_sensitivity", "保守")
    data = await asyncio.to_thread(etf.get_monitor, now, sensitivity)
    if data["signal"] not in ("疑似国家队批量进场", "宽基 ETF 同步放量", "单只 ETF 异常放量"):
        return
    if data["max_score"] < 55:
        return
    # One ETF alert per 30-minute bucket, at most.
    key = f"etf:{now.date()}:{now.hour}:{now.minute // 30}"
    if not store.mark_once(key):
        return
    if data.get("national_team"):
        title = "国家队信号 · 疑似国家队批量进场"
    else:
        title = f"ETF 资金异动 · {data['signal']}"
    content = data["summary"] + "\n" + data["share_note"] + "\n" + data["disclaimer"]
    await publish_alert("etf", title, content, payload=data)


async def check_close():
    now = datetime.now()
    if now.weekday() >= 5:
        return
    if now.strftime("%Y-%m-%d") in (config.load_settings()["alerts"].get("holidays") or []):
        return
    for session in SESSIONS:
        for kind, target in (("warn", session["warn"]), ("close", session["close"])):
            hh, mm = map(int, target.split(":"))
            at = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
            delta = (now - at).total_seconds()
            # A 2-minute window catches a pass of the scheduler without duplicate sends.
            if 0 <= delta < 120:
                key = f"close:{now.date()}:{session['name']}:{kind}"
                if not store.mark_once(key):
                    continue
                title, body, payload = _close_message(session, kind)
                await publish_alert("close", title, body, payload=payload)


async def _loop():
    await asyncio.sleep(6)
    while _state["running"]:
        interval = 45
        try:
            s = config.load_settings()["alerts"]
            interval = max(15, min(300, int(s.get("poll_seconds", 45))))
            if s.get("close_enabled", True):
                await check_close()
            if s.get("etf_enabled", True):
                await poll_etf()
            if s.get("news_enabled", True):
                await poll_news()
            now = datetime.now()
            minutes = now.hour * 60 + now.minute
            if now.weekday() < 5 and 15 * 60 + 30 <= minutes <= 15 * 60 + 45:
                key = f"data-update-attempt:{now.date()}"
                if store.mark_once(key):
                    try:
                        from . import updater
                        await asyncio.to_thread(updater.update_daily, now.date())
                    except Exception:
                        log.exception("daily data update failed")
            await asyncio.to_thread(store.prune)
        except Exception:
            log.exception("alert scheduler iteration failed")
        await asyncio.sleep(interval)


def start():
    if _state["task"] and not _state["task"].done():
        return
    _state["running"] = True
    _state["task"] = asyncio.create_task(_loop())


async def stop():
    _state["running"] = False
    task = _state["task"]
    if task:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass
    _state["task"] = None


async def ingest(text, source="外部接入"):
    return await analyze_and_alert(text, source)


async def send_test_close():
    title, body, payload = _close_message({"name": "下午"}, "warn")
    return await publish_alert("close", f"测试 · {title}", body, payload=payload)


async def build_test_etf():
    sensitivity = config.load_settings()["alerts"].get("etf_sensitivity", "保守")
    d = await asyncio.to_thread(etf.get_monitor, None, sensitivity)
    return {
        "id": 0, "ts": _ts(), "kind": "etf",
        "title": f"ETF 资金监控 · {d['signal']}",
        "content": f"{d['summary']}\n{d['disclaimer']}",
        "direction": "", "strength": 0, "payload": d,
    }
