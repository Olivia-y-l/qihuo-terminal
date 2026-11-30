"""LLM layer: OpenAI-compatible chat API (DeepSeek by default).

The model only reads news and returns structured impact judgements / short
commentary. It never produces the quant numbers used by the engine.
"""
from __future__ import annotations

import json
import re

import httpx

from . import config
from .datasource import INSTRUMENTS, BY_CODE

BULL_WORDS = [
    "军事行动", "战争", "冲突", "袭击", "制裁", "减产", "停产", "检修", "事故", "罢工",
    "去库", "库存下降", "降息", "降准", "刺激", "补库", "需求旺盛", "出口限制", "进口减少",
    "上涨", "大涨", "拉升", "走高", "涨停", "反弹",
]
BEAR_WORDS = [
    "停火", "和谈", "增产", "复产", "累库", "库存增加", "加息", "抛储", "需求走弱",
    "衰退", "下跌", "大跌", "跳水", "走低", "跌停", "需求下滑", "进口增加", "关税",
    "供给恢复", "供给宽松",
]
GEO_WORDS = ["军事行动", "战争", "冲突", "袭击", "制裁"]
TRIGGER_MAP = [
    ("地缘风险", ["军事", "战争", "冲突", "袭击", "制裁", "中东", "伊朗", "俄乌"]),
    ("供给收缩", ["减产", "停产", "检修", "事故", "罢工", "限产", "出口限制"]),
    ("供给恢复", ["增产", "复产", "停火", "供给恢复", "进口增加"]),
    ("需求走弱", ["需求走弱", "需求下滑", "衰退", "累库"]),
    ("需求走强", ["需求旺盛", "补库", "去库"]),
    ("库存变化", ["库存", "去库", "累库", "抛储"]),
    ("宏观政策", ["降准", "降息", "加息", "PMI", "GDP", "CPI", "关税", "政策"]),
    ("资金面", ["成交额", "放量", "持仓", "北向", "ETF"]),
]


def llm_ready():
    s = config.load_settings()["llm"]
    return bool(s.get("api_key")) and bool(s.get("base_url")) and bool(s.get("model"))


def _base_url(url):
    url = (url or "").strip().rstrip("/")
    if not url:
        return ""
    if url.endswith("/chat/completions"):
        return url
    return url + "/chat/completions"


def chat(messages, temperature=0.2, json_mode=True, max_tokens=900):
    s = config.load_settings()["llm"]
    if not s.get("api_key"):
        raise RuntimeError("未配置大模型 API Key")
    url = _base_url(s.get("base_url"))
    if not url:
        raise RuntimeError("未配置 Base URL")
    payload = {
        "model": s.get("model"),
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {s['api_key']}", "Content-Type": "application/json"}
    with httpx.Client(timeout=60) as cli:
        resp = cli.post(url, headers=headers, json=payload)
        if resp.status_code == 400 and json_mode:
            payload.pop("response_format", None)
            resp = cli.post(url, headers=headers, json=payload)
        if resp.status_code == 401:
            raise RuntimeError("API Key 无效或已过期（401）")
        if resp.status_code >= 400:
            raise RuntimeError(f"模型接口返回 {resp.status_code}: {resp.text[:180]}")
        data = resp.json()
    try:
        return data["choices"][0]["message"]["content"]
    except (KeyError, IndexError):
        raise RuntimeError("模型返回格式异常")


def _parse_json(text):
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?", "", text).strip()
    text = re.sub(r"```$", "", text).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型未返回 JSON")
    return json.loads(text[start:end + 1])


def _catalog():
    lines = []
    for inst in INSTRUMENTS:
        aliases = "、".join(inst["aliases"][:5])
        lines.append(f'{inst["code"]} {inst["name"]}（{aliases}）')
    return "\n".join(lines)


def _valid_items(raw_items):
    items = []
    seen = set()
    for raw in raw_items or []:
        code = str(raw.get("code") or "").strip()
        if code not in BY_CODE:
            hit = None
            for inst in INSTRUMENTS:
                if code and (code in inst["name"] or code in inst["aliases"]):
                    hit = inst
                    break
            if not hit:
                continue
            code = hit["code"]
        if code in seen:
            continue
        direction = str(raw.get("direction") or "中性")
        if "多" in direction:
            direction = "利多"
        elif "空" in direction:
            direction = "利空"
        else:
            direction = "中性"
        try:
            strength = int(round(float(raw.get("strength") or 3)))
        except (TypeError, ValueError):
            strength = 3
        items.append({
            "code": code,
            "name": BY_CODE[code]["name"],
            "direction": direction,
            "strength": max(1, min(5, strength)),
            "reason": str(raw.get("reason") or "")[:60],
        })
        seen.add(code)
        if len(items) >= 6:
            break
    return items


def _trigger(text):
    for name, words in TRIGGER_MAP:
        if any(w in text for w in words):
            return name
    return "其他"


def _rule_analyze(text):
    t = text
    direct = []
    for inst in INSTRUMENTS:
        if any(a and a in t for a in inst["aliases"]):
            direct.append(inst)
    if not direct and ("股指" in t or "ETF" in t):
        direct = [BY_CODE["IF0"]]
    if not direct:
        return {"items": [], "trigger": _trigger(t),
                "summary": "未识别到直接相关品种，仅作资讯记录。", "mode": "rules"}

    bull = sum(1 for w in BULL_WORDS if w in t)
    bear = sum(1 for w in BEAR_WORDS if w in t)
    if any(w in t for w in GEO_WORDS):
        bull += 2
    etf_volume = ("ETF" in t or "成交额" in t) and ("放量" in t or "成交" in t)
    if etf_volume and not any(w in t for w in ("上涨", "拉升", "反弹", "走高")):
        bear += 2
    if bull > bear:
        direction = "利多"
    elif bear > bull:
        direction = "利空"
    else:
        direction = "中性"

    strength = 3 + (1 if abs(bull - bear) >= 2 else 0) + (1 if abs(bull - bear) >= 4 else 0)
    if any(w in t for w in GEO_WORDS) and any(i["sector"] == "能化" for i in direct):
        strength += 1
    strength = max(1, min(5, strength))
    if etf_volume:
        strength = min(4, strength)
    direct_codes = {i["code"] for i in direct}

    chain_map = {
        "SC0": ["FU0", "BU0", "LU0", "PG0", "EB0"],
        "RB0": ["HC0", "I0", "JM0", "J0"],
        "I0": ["RB0", "HC0", "JM0", "J0"],
        "AU0": ["AG0"],
        "AG0": ["AU0"],
    }
    if etf_volume and "IF0" in direct_codes:
        direct_codes |= {"IM0", "IC0", "IH0"}

    items = []
    for inst in INSTRUMENTS:
        if inst["code"] in direct_codes:
            items.append({"code": inst["code"], "name": inst["name"], "direction": direction,
                          "strength": strength,
                          "reason": _rule_reason(t, inst, direction, etf_volume)})
    for base in list(direct_codes):
        for ch in chain_map.get(base, []):
            if ch not in direct_codes and ch in BY_CODE:
                items.append({"code": ch, "name": BY_CODE[ch]["name"], "direction": direction,
                              "strength": max(1, strength - 3),
                              "reason": "产业链联动，跟随成本与情绪传导"})
                direct_codes.add(ch)
    order = {i["code"]: idx for idx, i in enumerate(INSTRUMENTS)}
    items.sort(key=lambda x: (-x["strength"], order.get(x["code"], 99)))
    items = items[:6]
    return {
        "items": items, "trigger": _trigger(t),
        "summary": f"{text[:70]}{'…' if len(text) > 70 else ''}", "mode": "rules",
    }


def _rule_reason(text, inst, direction, etf_volume):
    if etf_volume and inst["sector"] == "股指":
        return "尾盘ETF放量成交，筹码供给释放，短线盘面承压"
    if direction == "利多":
        if inst["sector"] in ("能化", "黑色", "有色"):
            return "供应端扰动抬升成本与风险溢价，产业链情绪偏多"
        return "消息面偏多，注意盘面是否放量确认"
    if direction == "利空":
        return "供给恢复或需求转弱预期升温，盘面情绪偏空"
    return "方向不明确，需盘面确认"


def analyze_news(text, use_llm=True):
    text = (text or "").strip()
    if not text:
        raise ValueError("快讯内容为空")
    rule = _rule_analyze(text)
    if not use_llm or not llm_ready():
        rule["mode"] = "rules"
        rule["note"] = "未配置大模型或已关闭自动大模型，当前为本地关键词判读"
        return rule

    system = (
        "你是中国期货市场研究员，负责把一条快讯转成结构化的品种影响判断。"
        "只输出 JSON，不要输出解释文字。不要给交易建议。"
    )
    user = f"""可选品种（code 名称（别名））：
{_catalog()}

快讯原文：
{text[:1200]}

要求：
1. 只从上面的列表里选品种，最多 6 个；没有直接影响就返回空数组。
2. direction 只能是「利多」「利空」「中性」；strength 为 1-5 的整数，5 表示直接改变供需或主逻辑。
3. reason 不超过 40 字，写清传导路径（例如：地缘冲突→原油供应风险溢价→能化成本抬升）。
4. trigger 从「地缘风险/供给收缩/供给恢复/需求走强/需求走弱/库存变化/宏观政策/资金面/其他」中选一个。
5. 方向不确定时用「中性」且 strength<=2。

输出格式：
{{"items":[{{"code":"SC0","direction":"利多","strength":5,"reason":"..."}}],"trigger":"地缘风险","summary":"一句话总结"}}"""
    try:
        content = chat([
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ], temperature=0.2, json_mode=True, max_tokens=800)
        parsed = _parse_json(content)
        items = _valid_items(parsed.get("items"))
        if not items:
            rule["note"] = "模型未识别到直接影响，已回退到本地规则"
            return rule
        return {
            "items": items,
            "trigger": str(parsed.get("trigger") or _trigger(text))[:12],
            "summary": str(parsed.get("summary") or "")[:120],
            "mode": "llm",
            "note": "",
        }
    except Exception as exc:
        rule["error"] = str(exc)[:200]
        rule["note"] = "大模型调用失败，已回退到本地关键词规则"
        return rule


def test_connection():
    try:
        content = chat([{"role": "user", "content": "只回复两个字：可用"}],
                       temperature=0, json_mode=False, max_tokens=10)
        return {"ok": True, "reply": content.strip()[:20]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}
