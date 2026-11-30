"""Local settings persisted to config.json (project root)."""
from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from threading import Lock

from .security import hash_password

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"
_lock = Lock()

DEFAULT = {
    "llm": {
        "provider": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "api_key": "",
        "temperature": 0.2,
    },
    "alerts": {
        "news_enabled": True,
        "close_enabled": True,
        "etf_enabled": True,
        "etf_sensitivity": "保守",
        "auto_llm": True,
        "poll_seconds": 45,
        "min_strength": 3,
        "webhook_url": "",
        "webhook_type": "企业微信",
        "ingest_token": "",
        "holidays": [],
    },
    "auth": {
        "enabled": False,
        "owner_password_hash": "",
        "guest_password_hash": "",
        "guest_enabled": False,
        "guest_daily_llm_limit": 50,
        "secret": "",
    },
}

PROVIDERS = [
    {"name": "DeepSeek", "base_url": "https://api.deepseek.com/v1", "model": "deepseek-chat",
     "note": "日常推荐；需要更强推理时改 deepseek-reasoner"},
    {"name": "通义千问", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
     "model": "qwen-plus", "note": "阿里百炼，结构化输出稳定"},
    {"name": "Kimi", "base_url": "https://api.moonshot.cn/v1", "model": "moonshot-v1-8k",
     "note": "长文本好，价格中等"},
    {"name": "智谱 GLM", "base_url": "https://open.bigmodel.cn/api/paas/v4",
     "model": "glm-4-flash", "note": "有免费额度，速度快"},
    {"name": "豆包", "base_url": "https://ark.cn-beijing.volces.com/api/v3",
     "model": "", "note": "需填火山方舟的推理接入点 ID 作为模型名"},
    {"name": "自定义", "base_url": "", "model": "", "note": "任何 OpenAI 兼容接口"},
]


def _load_unlocked():
    if CONFIG_PATH.exists():
        try:
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
    else:
        raw = {}
    merged = json.loads(json.dumps(DEFAULT))
    for section, values in (raw or {}).items():
        if isinstance(values, dict) and section in merged:
            merged[section].update(values)
        elif isinstance(values, dict):
            merged[section] = values
    return merged


def load_settings():
    with _lock:
        merged = _load_unlocked()
    if not merged["llm"].get("api_key"):
        env_key = (os.environ.get("QIHUO_LLM_API_KEY")
                   or os.environ.get("DEEPSEEK_API_KEY") or "").strip()
        if env_key:
            merged["llm"]["api_key"] = env_key
    return merged


def save_settings(patch):
    with _lock:
        current = _load_unlocked()
        llm_patch = (patch or {}).get("llm") or {}
        allowed = {"provider", "base_url", "model", "api_key", "temperature"}
        for k, v in llm_patch.items():
            if k not in allowed:
                continue
            if k == "api_key":
                if v == "__clear__":
                    current["llm"]["api_key"] = ""
                elif isinstance(v, str) and v.strip():
                    current["llm"]["api_key"] = v.strip()
                continue
            if k == "temperature":
                try:
                    v = max(0.0, min(1.0, float(v)))
                except (TypeError, ValueError):
                    continue
            current["llm"][k] = v

        alerts_patch = (patch or {}).get("alerts") or {}
        alerts_allowed = {"news_enabled", "close_enabled", "etf_enabled", "etf_sensitivity", "auto_llm", "poll_seconds",
                          "min_strength", "webhook_url", "webhook_type", "ingest_token", "holidays"}
        for k, v in alerts_patch.items():
            if k not in alerts_allowed:
                continue
            if k in ("news_enabled", "close_enabled", "etf_enabled", "auto_llm"):
                current["alerts"][k] = bool(v)
            elif k == "etf_sensitivity":
                if v in ("保守", "标准", "敏感"):
                    current["alerts"][k] = v
            elif k == "poll_seconds":
                try:
                    current["alerts"][k] = max(15, min(300, int(v)))
                except (TypeError, ValueError):
                    pass
            elif k == "min_strength":
                try:
                    current["alerts"][k] = max(1, min(5, int(v)))
                except (TypeError, ValueError):
                    pass
            elif k == "holidays":
                items = v if isinstance(v, list) else str(v or "").split(",")
                current["alerts"]["holidays"] = [str(x).strip() for x in items if str(x).strip()][:366]
            elif k in ("webhook_url", "ingest_token"):
                if v == "__clear__":
                    current["alerts"][k] = ""
                elif isinstance(v, str) and v.strip():
                    current["alerts"][k] = v.strip()
            elif isinstance(v, str):
                current["alerts"][k] = v.strip()

        auth_patch = (patch or {}).get("auth") or {}
        auth_allowed = {"enabled", "guest_enabled", "owner_password", "guest_password",
                        "guest_daily_llm_limit", "secret"}
        for k, v in auth_patch.items():
            if k not in auth_allowed:
                continue
            if k in ("enabled", "guest_enabled"):
                current["auth"][k] = bool(v)
            elif k in ("owner_password", "guest_password"):
                field = "owner_password_hash" if k == "owner_password" else "guest_password_hash"
                if v == "__clear__":
                    current["auth"][field] = ""
                elif isinstance(v, str) and v.strip():
                    current["auth"][field] = hash_password(v.strip())
            elif k == "guest_daily_llm_limit":
                try:
                    current["auth"][k] = max(0, min(1000, int(v)))
                except (TypeError, ValueError):
                    pass
            elif k == "secret" and isinstance(v, str) and v.strip():
                current["auth"][k] = v.strip()

        if not current["auth"].get("secret"):
            current["auth"]["secret"] = secrets.token_urlsafe(32)
        CONFIG_PATH.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
        return current


def public_settings(role="owner"):
    s = load_settings()
    llm = s["llm"]
    key = llm.get("api_key") or ""
    alerts = s.get("alerts") or {}
    auth = s.get("auth") or {}
    is_guest = role == "guest"
    hook = alerts.get("webhook_url") or ""
    hook_hint = "" if is_guest else ((hook[:22] + "…" + hook[-6:]) if len(hook) > 30 else hook)
    return {
        "llm": {
            "provider": llm.get("provider", ""),
            "base_url": llm.get("base_url", ""),
            "model": llm.get("model", ""),
            "temperature": llm.get("temperature", 0.2),
            "has_key": bool(key),
            "key_hint": "" if is_guest else ((key[:3] + "…" + key[-4:]) if len(key) > 8 else ("已保存" if key else "")),
        },
        "alerts": {
            "news_enabled": bool(alerts.get("news_enabled", True)),
            "close_enabled": bool(alerts.get("close_enabled", True)),
            "etf_enabled": bool(alerts.get("etf_enabled", True)),
            "etf_sensitivity": alerts.get("etf_sensitivity", "保守"),
            "auto_llm": bool(alerts.get("auto_llm", True)),
            "poll_seconds": alerts.get("poll_seconds", 45),
            "min_strength": alerts.get("min_strength", 3),
            "webhook_type": alerts.get("webhook_type", "企业微信"),
            "has_webhook": bool(hook),
            "webhook_hint": hook_hint,
            "ingest_token": "" if is_guest else alerts.get("ingest_token", ""),
            "holidays": alerts.get("holidays", []),
        },
        "auth": {
            "enabled": bool(auth.get("enabled")),
            "has_owner_password": bool(auth.get("owner_password_hash")),
            "has_guest_password": bool(auth.get("guest_password_hash")),
            "guest_enabled": bool(auth.get("guest_enabled")),
            "guest_daily_llm_limit": auth.get("guest_daily_llm_limit", 50),
        },
        "role": role,
        "providers": PROVIDERS,
    }
