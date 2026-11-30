"""FastAPI app: dashboard, analysis, news ingest, alerts SSE and background scheduler."""
from __future__ import annotations

import asyncio
import json
import secrets
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import alerts, batch, config, datasource, engine, etf, impact, llm, paper, research, store, updater

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    alerts.start()
    # Fill exchange sessions missed while the machine was off.  This runs in
    # a worker thread so the UI can start immediately.
    asyncio.create_task(asyncio.to_thread(updater.catch_up))
    yield
    await alerts.stop()


app = FastAPI(title="期货 AI 分析工作台", docs_url="/api/docs", redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/meta")
def meta():
    return {
        "instruments": datasource.INSTRUMENTS,
        "market_status": datasource.market_status(),
        "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "settings": config.public_settings(),
        "llm_ready": llm.llm_ready(),
        "data_sources": [
            {"name": "新浪财经", "usage": "行情 / 日K / 持仓量", "status": "live"},
            {"name": "金十数据", "usage": "7x24 快讯 / 自动提醒", "status": "live"},
            {"name": "东方财富", "usage": "快讯备用源", "status": "standby"},
        ],
    }


@app.get("/api/quotes")
def quotes(codes: str = "IM0,IF0,IC0,IH0,SC0,RB0"):
    wanted = [c.strip() for c in codes.split(",") if c.strip() in datasource.BY_CODE][:20]
    raw = datasource.get_quotes(wanted)
    out = []
    for code in wanted:
        q = raw.get(code)
        if not q:
            continue
        prev = q.get("prev_settle") or q.get("prev_close") or 0
        pct = (q["last"] / prev - 1) * 100 if prev else 0
        out.append({
            "code": code, "name": datasource.BY_CODE[code]["name"],
            "short": datasource.BY_CODE[code]["short"],
            "last": q.get("last"), "change_pct": round(pct, 2),
            "date": q.get("date", ""), "time": q.get("time", ""),
        })
    stamps = [f"{i.get('date', '')} {i.get('time', '')}".strip() for i in out if i.get("time")]
    return {"items": out, "quote_time": max(stamps) if stamps else "",
            "source": "sina"}


@app.get("/api/analysis")
def analysis(symbol: str = Query("IM0"), retail: str | None = None, note: str = "",
             horizon: int = Query(3, ge=1, le=20)):
    if symbol not in datasource.BY_CODE:
        raise HTTPException(404, f"未知品种: {symbol}")
    inst = datasource.BY_CODE[symbol]
    ratio = None
    if retail not in (None, ""):
        try:
            ratio = float(retail)
        except ValueError:
            raise HTTPException(400, "散户多空比必须是数字")
    try:
        quote = datasource.get_quotes([symbol]).get(symbol)
        kline = datasource.get_kline(symbol, 150)
        result = engine.analyze(inst, kline, quote=quote, retail_ratio=ratio, note=note,
                                backtest_horizon=horizon)
        result["llm_mode"] = "llm" if llm.llm_ready() else "rules"
        return result
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"数据获取失败: {exc}")


@app.get("/api/research")
def research_run(lookback: int = Query(60, ge=5, le=250),
                 vol_window: int = Query(20, ge=5, le=120),
                 target_vol: float = Query(10.0, ge=1, le=40),
                 cost_bps: float = Query(5.0, ge=0, le=100),
                 split: float = Query(0.7, ge=0.5, le=0.9),
                 mode: str = Query("xs_mom")):
    if mode not in ("xs_mom", "momentum", "carry", "combo", "filter", "ensemble"):
        mode = "xs_mom"
    result = research.run(lookback=lookback, vol_window=vol_window,
                          target_vol=target_vol, cost_bps=cost_bps, split=split, mode=mode)
    latest = result.get("latest") or {}
    # Research experiments with a different vol target or cost must not
    # overwrite the live paper-tracking book.  Only the default mandate
    # (10% vol, 5 bps, 70/30 split, 20-day vol window) does that.
    is_default_mandate = (
        mode == "xs_mom"
        and abs(float(target_vol) - 10.0) < 1e-9
        and abs(float(cost_bps) - 5.0) < 1e-9
        and abs(float(split) - 0.7) < 1e-9
        and int(vol_window) == 20
    )
    if latest.get("weights") and is_default_mandate:
        store.save_paper_targets(latest["date"], latest["weights"],
                                 latest.get("gross", 0), mode)
    return result


@app.get("/api/research/robustness")
def research_robustness(cost_bps: float = Query(5.0, ge=0, le=100),
                        split: float = Query(0.7, ge=0.5, le=0.9),
                        mode: str = Query("xs_mom")):
    if mode not in ("xs_mom", "momentum", "carry", "combo", "filter", "ensemble"):
        mode = "xs_mom"
    return research.robustness(cost_bps=cost_bps, split=split, mode=mode)


@app.get("/api/backtest")
def backtest(symbols: str = "IM0,IF0,IC0,IH0,SC0,RB0,CU0,AU0",
             horizon: int = Query(3, ge=1, le=20),
             split: float = Query(0.7, ge=0.5, le=0.9),
             cost_bps: float = Query(10.0, ge=0, le=100)):
    codes = [s.strip() for s in symbols.split(",") if s.strip() in datasource.BY_CODE][:12]
    return batch.run(codes or batch.DEFAULT_SYMBOLS, horizon=horizon, split=split, cost_bps=cost_bps)


@app.post("/api/data/update")
def data_update():
    return updater.update_daily()


@app.get("/api/paper")
def paper_snapshot(cost_bps: float = Query(5.0, ge=0, le=100)):
    return paper.snapshot(cost_bps=cost_bps)


@app.get("/api/etf")
def etf_monitor():
    sensitivity = config.load_settings()["alerts"].get("etf_sensitivity", "保守")
    return etf.get_monitor(sensitivity=sensitivity)


@app.get("/api/news")
def news(limit: int = Query(30, ge=1, le=60), max_time: str | None = None):
    items = datasource.get_news(limit=limit, max_time=max_time)
    return {
        "items": items,
        "fetched_at": datetime.now().strftime("%H:%M:%S"),
        "source": "金十数据" if items and items[0].get("source") != "东方财富" else "东方财富",
    }


@app.post("/api/news/analyze")
def news_analyze(payload: dict):
    text = str((payload or {}).get("text") or "").strip()
    if not text:
        raise HTTPException(400, "缺少快讯内容")
    result = llm.analyze_news(text)
    if result.get("items"):
        result["items"] = impact.enrich(result["items"], text)
    result["text"] = text
    result["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    result["impact_strength"] = max([i.get("strength", 0) for i in result.get("items", [])] or [0])
    result["sources"] = [
        {"name": "金十数据 · 快讯", "link": "https://www.jin10.com/"},
        {"name": "新浪财经 · 期货行情", "link": "https://finance.sina.com.cn/futures/"},
        {"name": "交易所持仓排名（T日盘后）", "link": "http://www.cffex.com.cn/"},
    ]
    result["disclaimer"] = "消息面判读由模型生成，可能误判反讽与条件句；交易请以盘面与官方原文为准。"
    return result


@app.post("/api/ingest")
async def ingest(payload: dict, x_ingest_token: str = Header(default="")):
    s = config.load_settings()["alerts"]
    token = s.get("ingest_token") or ""
    if not token:
        raise HTTPException(403, "尚未生成接入 Token，请到「设置」页生成")
    if x_ingest_token != token:
        raise HTTPException(403, "接入 Token 不正确")
    text = str((payload or {}).get("text") or "").strip()
    if not text:
        raise HTTPException(400, "缺少 text")
    event = await alerts.ingest(text, str((payload or {}).get("source") or "外部接入"))
    if not event:
        return {"ok": False, "reason": "未识别到直接相关品种，未推送"}
    return {"ok": True, "alert": event}


@app.get("/api/alerts")
def list_alerts(limit: int = Query(50, ge=1, le=200)):
    return {"items": store.list_alerts(limit), "latest_id": store.latest_alert_id()}


@app.get("/api/alerts/unread")
def alerts_unread(after_id: int = Query(0, ge=0)):
    """Unread count for this browser's local read cursor; no shared read state."""
    return {"count": store.count_alerts_after(after_id),
            "latest_id": store.latest_alert_id()}


@app.get("/api/alerts/stream")
async def alerts_stream(request: Request):
    q = alerts.hub.subscribe()

    async def gen():
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(q.get(), timeout=20)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"
        finally:
            alerts.hub.unsubscribe(q)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
    )


@app.post("/api/alerts/token")
def new_ingest_token():
    token = secrets.token_urlsafe(24)
    config.save_settings({"alerts": {"ingest_token": token}})
    return {"token": token}


@app.post("/api/alerts/test-webhook")
def test_webhook():
    return alerts.test_webhook()


@app.post("/api/alerts/test-close")
async def test_close():
    event = await alerts.send_test_close()
    return {"ok": True, "alert": event}


@app.post("/api/alerts/test-etf")
async def test_etf():
    event = await alerts.build_test_etf()
    return {"ok": True, "alert": event}


@app.get("/api/calendar")
def calendar():
    return {"items": datasource.get_calendar(), "note": "按官方发布惯例推算，具体时间以官方公告为准。"}


@app.get("/api/settings")
def get_settings():
    return config.public_settings()


@app.post("/api/settings")
def post_settings(payload: dict):
    config.save_settings(payload or {})
    return config.public_settings()


@app.post("/api/settings/test")
def test_settings():
    return llm.test_connection()


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "llm_ready": llm.llm_ready(),
        "alerts_running": bool(alerts._state.get("running")),
        "time": datetime.now().isoformat(),
    }


@app.exception_handler(404)
async def not_found(request, exc):
    return JSONResponse({"detail": "接口不存在"}, status_code=404)
