"""Enrichment of LLM/rule news items with live quotes and per-instrument analysis."""
from __future__ import annotations

from . import datasource, engine


def level_text(a):
    levels = a["levels"]
    last = a["quote"]["last"]
    res = [x for x in levels["resistance"] if x["price"] > last][:2]
    sup = [x for x in levels["support"] if x["price"] < last][:2]
    res_txt = "、".join(f'{x["price"]:,.2f}（{x["label"]}）' for x in res) or "上方无明显阻力"
    sup_txt = "、".join(f'{x["price"]:,.2f}（{x["label"]}）' for x in sup) or "下方无明显支撑"
    return res_txt, sup_txt


def enrich(items, text=""):
    codes = [i["code"] for i in items]
    quotes = datasource.get_quotes(codes) if codes else {}
    out = []
    for item in items:
        code = item["code"]
        inst = datasource.BY_CODE.get(code)
        if not inst:
            continue
        try:
            kline = datasource.get_kline(code, 150)
            a = engine.analyze(inst, kline, quote=quotes.get(code), with_backtest=False)
            last = a["quote"]["last"]
            high20, low20 = a["levels"]["high20"], a["levels"]["low20"]
            pos_pct = (last - low20) / (high20 - low20) * 100 if high20 > low20 else 50
            if pos_pct <= 12:
                supply = (f"价格处于 20 日区间 {pos_pct:.0f}% 分位（{low20:,.2f} ~ {high20:,.2f}），"
                          f"靠近下沿说明市场已把利空打得比较充分，边际利好容易反弹。")
            elif pos_pct >= 88:
                supply = (f"价格处于 20 日区间 {pos_pct:.0f}% 分位（{low20:,.2f} ~ {high20:,.2f}），"
                          f"靠近上沿，追多的性价比下降，注意获利回吐。")
            else:
                supply = (f"价格处于 20 日区间 {pos_pct:.0f}% 分位（{low20:,.2f} ~ {high20:,.2f}），"
                          f"位于中段，方向需要盘面进一步确认。")
            res_txt, sup_txt = level_text(a)
            score = a["technical"]["total"]
            tech_label = engine._label(score)
            trend_text = (
                f"技术面 {tech_label}（技术评分 {score:+.2f}），综合判断 {a['composite']['label']}。"
                f"{'趋势结构完整，消息与盘面共振时延续性较好' if abs(score) > 1.2 else '趋势结构一般，消息刺激容易一步到位'}。"
                f"可沿消息方向观察，回落不破 5 日线视为有效；若次日高开却收不回开盘价上方，说明是情绪脉冲，先减一半。"
            )
            out.append({
                **item,
                "last": last,
                "change_pct": a["quote"]["change_pct"],
                "trend": engine._trend_word(a["quote"]["change_pct"]),
                "label": a["composite"]["label"],
                "tech_total": score,
                "composite_score": a["composite"]["score"],
                "calibration": a.get("calibration"),
                "supply": supply,
                "funds": a["position"]["text"],
                "trend_text": trend_text,
                "levels": {"resistance": res_txt, "support": sup_txt, "atr": a["levels"]["atr"]},
                "pct_in_range": round(pos_pct, 1),
                "ok": True,
            })
        except Exception:
            q = quotes.get(code) or {}
            out.append({
                **item, "last": q.get("last"), "change_pct": None, "trend": "—",
                "label": "—", "ok": False,
            })
    return out
