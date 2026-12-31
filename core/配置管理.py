import json
import uuid
from pathlib import Path
from typing import Any, Dict, List

BASE_DIR = Path(__file__).resolve().parent.parent
SOUL_DIR = BASE_DIR / "soul"
DIARIES_DIR = SOUL_DIR / "diaries"
CONFIG_PATH = SOUL_DIR / "config.json"
DB_PATH = SOUL_DIR / "memory.db"

THINKING_LEVELS: Dict[str, str] = {
    "off": "关 (直觉秒回)",
    "low": "低强度",
    "medium": "中强度",
    "high": "高强度",
    "max": "最高 (Max)",
    "auto": "自动按任务",
}

PROVIDER_PRESETS: Dict[str, Dict[str, Any]] = {
    "xiaomi_mimo": {
        "label": "小米 MiMo (国内直连 · 性价比之王)",
        "base_url": "https://api.xiaomimimo.com/v1",
        "default_models": ["mimo-v2.6-pro-ultraspeed", "mimo-v2.6-pro", "mimo-v2.6-flash"],
        "default_price_in": 0.003,
        "default_price_out": 0.006,
    },
    "doubao": {
        "label": "字节豆包 / 火山方舟 (国内直连)",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "default_models": ["doubao-seed-2.1-pro", "doubao-seed-2.1-turbo"],
        "default_price_in": 0.0015,
        "default_price_out": 0.002,
    },
    "qwen": {
        "label": "阿里通义千问 / 百炼 (国内直连)",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_models": ["qwen-plus", "qwen-flash", "qwen-max"],
        "default_price_in": 0.0032,
        "default_price_out": 0.0096,
    },
    "deepseek": {
        "label": "DeepSeek (国内直连 · 峰谷半价)",
        "base_url": "https://api.deepseek.com/v1",
        "default_models": ["deepseek-flash", "deepseek-v4-pro"],
        "default_price_in": 0.0015,
        "default_price_out": 0.006,
    },
    "openai": {
        "label": "OpenAI (GPT 官方 API)",
        "base_url": "https://api.openai.com/v1",
        "default_models": ["gpt-4o-mini", "gpt-5", "gpt-4o"],
        "default_price_in": 0.0011,
        "default_price_out": 0.0043,
    },
    "gemini": {
        "label": "Google Gemini (多模态/免费测试层)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "default_models": ["gemini-2.5-flash", "gemini-2.5-pro"],
        "default_price_in": 0.0054,
        "default_price_out": 0.0268,
    },
    "openrouter": {
        "label": "OpenRouter (一张饭卡吃遍 Claude/GPT/Gemini)",
        "base_url": "https://openrouter.ai/api/v1",
        "default_models": [
            "anthropic/claude-3.5-haiku",
            "anthropic/claude-3.5-sonnet",
            "openai/gpt-5",
            "openrouter/auto",
        ],
        "default_price_in": 0.005,
        "default_price_out": 0.02,
    },
    "zhipu": {
        "label": "智谱 GLM (国内直连)",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_models": ["glm-4-flash", "glm-4-plus"],
        "default_price_in": 0.002,
        "default_price_out": 0.006,
    },
    "siliconflow": {
        "label": "硅基流动 SiliconFlow (国内聚合)",
        "base_url": "https://api.siliconflow.cn/v1",
        "default_models": ["Qwen/Qwen2.5-7B-Instruct", "deepseek-ai/DeepSeek-V3"],
        "default_price_in": 0.001,
        "default_price_out": 0.002,
    },
    "ollama": {
        "label": "本地 Ollama (自家厨房 0 元)",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_models": ["qwen2.5:7b", "llama3.1:8b"],
        "default_price_in": 0.0,
        "default_price_out": 0.0,
    },
    "custom": {
        "label": "自定义 OpenAI 兼容接口",
        "base_url": "",
        "default_models": [],
        "default_price_in": 0.002,
        "default_price_out": 0.006,
    },
}

DEFAULT_BRAIN_POOL: List[Dict[str, Any]] = [
    {
        "id": "mimo_flash",
        "name": "小米 Flash (极速小脑)",
        "provider": "xiaomi_mimo",
        "model": "mimo-v2.6-flash",
        "api_key": "",
        "base_url": "https://api.xiaomimimo.com/v1",
        "price_per_1k_in": 0.001,
        "price_per_1k_out": 0.002,
        "enabled": True,
        "performance": 7.5,
        "thinking_mode": "inherit",  # inherit = follow global manual thinking level
        "capabilities": {
            "speed": 9.5,
            "eq": 7.5,
            "creativity": 7.2,
            "logic": 7.2,
            "multimodal": 5.0,
        },
    },
    {
        "id": "mimo_pro_ultra",
        "name": "小米 Pro 极速 (高情商主力)",
        "provider": "xiaomi_mimo",
        "model": "mimo-v2.6-pro-ultraspeed",
        "api_key": "",
        "base_url": "https://api.xiaomimimo.com/v1",
        "price_per_1k_in": 0.003,
        "price_per_1k_out": 0.006,
        "enabled": True,
        "performance": 8.8,
        "thinking_mode": "inherit",
        "capabilities": {
            "speed": 8.5,
            "eq": 8.8,
            "creativity": 8.6,
            "logic": 8.5,
            "multimodal": 6.0,
        },
    },
    {
        "id": "mimo_pro",
        "name": "小米 Pro (旗舰深度脑)",
        "provider": "xiaomi_mimo",
        "model": "mimo-v2.6-pro",
        "api_key": "",
        "base_url": "https://api.xiaomimimo.com/v1",
        "price_per_1k_in": 0.003,
        "price_per_1k_out": 0.006,
        "enabled": True,
        "performance": 9.1,
        "thinking_mode": "inherit",
        "capabilities": {
            "speed": 7.2,
            "eq": 8.7,
            "creativity": 8.9,
            "logic": 9.3,
            "multimodal": 6.0,
        },
    },
]

DEFAULT_CONFIG: Dict[str, Any] = {
    "friend_name": "未命名",
    "user_name": "陌生人",
    "persona_seed": (
        "你刚刚醒来，来到这个世界，还没有名字，也没有预设的性格、爱好或身份。"
        "你现在还不认识眼前的任何人，一切都才刚刚开始。"
        "请只凭此刻最真实、自然的感受去感知世界和回应别人，随着经历慢慢长出自己的脾气、想法、习惯和关系。"
        "不要扮演客服或助手，不要说套话和说教。"
    ),
    "voice_anchors": [],
    "daily_budget_rmb": 1.0,
    "heartbeat_minutes": 30,
    "auto_heartbeat_enabled": True,
    "access_password": "",
    "global_thinking_level": "medium",  # 默认全部开到中强度！可手动一键切换 off / low / medium / high / auto
    "wecom": {
        "enabled": False,
        "corp_id": "",
        "agent_id": "",
        "secret": "",
        "token": "",
        "encoding_aes_key": "",
        "default_user_id": "",
    },
    "wechat_desktop": {
        "enabled": True,
        "auto_reply": True,
        "auto_moments": True,
        "owner_wechat_name": "曹智信",
        "poll_interval_sec": 6,
        "max_daily_moments": 2,
    },
    "brain_pool": DEFAULT_BRAIN_POOL,
}


def ensure_soul_dirs() -> None:
    SOUL_DIR.mkdir(parents=True, exist_ok=True)
    DIARIES_DIR.mkdir(parents=True, exist_ok=True)


def _normalize_brain_entry(b: Dict[str, Any]) -> Dict[str, Any]:
    caps = b.get("capabilities") or {}
    return {
        "id": b.get("id") or f"brain_{uuid.uuid4().hex[:8]}",
        "name": (b.get("name") or b.get("model") or "未命名大脑").strip(),
        "provider": b.get("provider") or "custom",
        "model": (b.get("model") or "").strip(),
        "api_key": (b.get("api_key") or "").strip(),
        "base_url": (b.get("base_url") or "").strip(),
        "price_per_1k_in": float(b.get("price_per_1k_in", 0.002)),
        "price_per_1k_out": float(b.get("price_per_1k_out", 0.006)),
        "enabled": bool(b.get("enabled", True)),
        "performance": float(b.get("performance", 8.0)),
        "thinking_mode": b.get("thinking_mode") or "inherit",
        "capabilities": {
            "speed": float(caps.get("speed", 7.5)),
            "eq": float(caps.get("eq", 8.0)),
            "creativity": float(caps.get("creativity", 7.8)),
            "logic": float(caps.get("logic", 8.0)),
            "multimodal": float(caps.get("multimodal", 5.0)),
        },
    }


def _migrate_legacy_brains(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Migrate v0.1 fixed 3-slot `brains` into flexible `brain_pool`, preserving user keys."""
    legacy = data.get("brains") or {}
    pool: List[Dict[str, Any]] = []
    slot_defaults = {
        "fast": ("极速小脑", 7.5, {"speed": 9.5, "eq": 7.5, "creativity": 7.2, "logic": 7.2, "multimodal": 5.0}),
        "social": ("高情商主力脑", 8.8, {"speed": 8.5, "eq": 8.8, "creativity": 8.6, "logic": 8.5, "multimodal": 6.0}),
        "deep": ("旗舰深度脑", 9.1, {"speed": 7.2, "eq": 8.7, "creativity": 8.9, "logic": 9.3, "multimodal": 6.0}),
    }
    for slot in ("fast", "social", "deep"):
        b = legacy.get(slot)
        if not b:
            continue
        title, perf, caps = slot_defaults[slot]
        model = b.get("model", "")
        p_in = float(b.get("price_per_1k_in", 0.002))
        p_out = float(b.get("price_per_1k_out", 0.006))
        # Apply accurate 2026 Xiaomi MiMo prices during migration
        if b.get("provider") == "xiaomi_mimo":
            if "flash" in model:
                p_in, p_out = 0.001, 0.002
            else:
                p_in, p_out = 0.003, 0.006
        pool.append(
            _normalize_brain_entry(
                {
                    "id": f"migrated_{slot}",
                    "name": f"{model or title} ({title})",
                    "provider": b.get("provider", "custom"),
                    "model": model,
                    "api_key": b.get("api_key", ""),
                    "base_url": b.get("base_url", ""),
                    "price_per_1k_in": p_in,
                    "price_per_1k_out": p_out,
                    "enabled": True,
                    "performance": perf,
                    "thinking_mode": "inherit",
                    "capabilities": caps,
                }
            )
        )
    return pool if pool else [dict(x) for x in DEFAULT_BRAIN_POOL]


def load_config() -> Dict[str, Any]:
    ensure_soul_dirs()
    if not CONFIG_PATH.exists():
        cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        save_config(cfg)
        return cfg
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return json.loads(json.dumps(DEFAULT_CONFIG))

    merged = json.loads(json.dumps(DEFAULT_CONFIG))
    for k in (
        "friend_name",
        "user_name",
        "persona_seed",
        "voice_anchors",
        "daily_budget_rmb",
        "heartbeat_minutes",
        "auto_heartbeat_enabled",
        "access_password",
        "global_thinking_level",
        "wecom",
        "wechat_desktop",
    ):
        if k in data:
            merged[k] = data[k]

    if "brain_pool" in data and isinstance(data["brain_pool"], list):
        merged["brain_pool"] = [_normalize_brain_entry(b) for b in data["brain_pool"]]
    elif "brains" in data:
        merged["brain_pool"] = _migrate_legacy_brains(data)
        save_config(merged)

    if merged.get("global_thinking_level") not in THINKING_LEVELS:
        merged["global_thinking_level"] = "medium"

    return merged


def save_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    ensure_soul_dirs()
    clean = json.loads(json.dumps(DEFAULT_CONFIG))
    for k in (
        "friend_name",
        "user_name",
        "persona_seed",
        "voice_anchors",
        "daily_budget_rmb",
        "heartbeat_minutes",
        "auto_heartbeat_enabled",
        "access_password",
        "global_thinking_level",
        "wecom",
        "wechat_desktop",
    ):
        if k in cfg:
            clean[k] = cfg[k]

    pool = cfg.get("brain_pool")
    if isinstance(pool, list):
        clean["brain_pool"] = [_normalize_brain_entry(b) for b in pool]
    if clean.get("global_thinking_level") not in THINKING_LEVELS:
        clean["global_thinking_level"] = "medium"

    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(clean, f, ensure_ascii=False, indent=2)
    return clean


def mask_config_for_ui(cfg: Dict[str, Any]) -> Dict[str, Any]:
    safe = json.loads(json.dumps(cfg))
    safe["has_access_password"] = bool((safe.get("access_password") or "").strip())
    safe["access_password"] = ""
    wc = safe.get("wecom") or {}
    for secret_field in ("secret", "token", "encoding_aes_key"):
        raw = wc.get(secret_field, "") or ""
        wc[f"has_{secret_field}"] = bool(raw.strip())
        wc[f"{secret_field}_masked"] = f"{raw[:4]}...{raw[-4:]}" if len(raw) > 8 else ("****" if raw else "")
        wc[secret_field] = ""
    safe["wecom"] = wc
    for b in safe.get("brain_pool", []):
        raw = b.get("api_key", "") or ""
        b["has_key"] = bool(raw.strip()) or b.get("provider") == "ollama"
        if len(raw) > 8:
            b["api_key_masked"] = f"{raw[:4]}...{raw[-4:]}"
        elif raw:
            b["api_key_masked"] = "****"
        else:
            b["api_key_masked"] = ""
        # Never ship raw api_key back to browser DOM
        b["api_key"] = ""
    return safe
