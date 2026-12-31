import time
from typing import Any, Dict, List

import httpx

from core.config import load_config

_CACHE: Dict[str, Any] = {"ts": 0.0, "data": None}
CACHE_TTL_SEC = 60.0


async def _fetch_deepseek_balance(api_key: str) -> Dict[str, Any]:
    url = "https://api.deepseek.com/user/balance"
    async with httpx.AsyncClient(timeout=12.0) as client:
        r = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
        r.raise_for_status()
        data = r.json()
    infos = data.get("balance_infos") or []
    cny = 0.0
    detail = ""
    for info in infos:
        cur = info.get("currency", "CNY")
        val = float(info.get("total_balance", 0.0))
        if cur == "CNY":
            cny += val
            detail = f"充值 ¥{info.get('topped_up_balance', '0')} + 赠金 ¥{info.get('granted_balance', '0')}"
        elif cur == "USD":
            cny += val * 7.15
            detail = f"${val:.2f} USD"
    return {
        "provider": "deepseek",
        "label": "DeepSeek",
        "ok": True,
        "available": bool(data.get("is_available", True)),
        "balance_rmb": round(cny, 2),
        "detail": detail or f"¥{cny:.2f}",
    }


async def _fetch_mimo_balance(api_key: str) -> Dict[str, Any]:
    if api_key.startswith(("tp-", "ttp-")):
        url = "https://token-plan-cn.xiaomimimo.com/v1/platform/token_plan"
        async with httpx.AsyncClient(timeout=12.0) as client:
            r = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
            r.raise_for_status()
            data = r.json()
        quota = data.get("quota") or {}
        rem = quota.get("remaining_credits", 0)
        return {
            "provider": "xiaomi_mimo",
            "label": "小米 MiMo (套餐)",
            "ok": True,
            "available": rem > 0,
            "balance_rmb": None,
            "detail": f"剩余积分 {rem}",
        }

    url = "https://api.xiaomimimo.com/v1/platform/balance"
    async with httpx.AsyncClient(timeout=12.0) as client:
        r = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
        r.raise_for_status()
        data = r.json()
    infos = data.get("balance_infos") or []
    cny = 0.0
    detail = ""
    for info in infos:
        cur = info.get("currency", "CNY")
        cash = float(info.get("cash_balance", 0.0))
        gift = float(info.get("gift_balance", 0.0))
        # Prefer actual cash + gift (rather than credit_limit) so the AI knows its real remaining funds!
        real_val = cash + gift
        if real_val == 0.0 and info.get("total_available"):
            real_val = float(info.get("total_available", 0.0))
        if cur == "CNY":
            cny += real_val
            detail = f"现金 ¥{cash:.2f} + 赠金 ¥{gift:.2f}"
        elif cur == "USD":
            cny += real_val * 7.15
            detail = f"${real_val:.2f} USD"
    return {
        "provider": "xiaomi_mimo",
        "label": "小米 MiMo",
        "ok": True,
        "available": bool(data.get("is_available", True)),
        "balance_rmb": round(cny, 2),
        "detail": detail or f"¥{cny:.2f}",
    }


async def _fetch_openrouter_balance(api_key: str) -> Dict[str, Any]:
    url = "https://openrouter.ai/api/v1/credits"
    async with httpx.AsyncClient(timeout=12.0) as client:
        r = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
        r.raise_for_status()
        d = r.json().get("data") or {}
    rem_usd = max(0.0, float(d.get("total_credits", 0.0)) - float(d.get("total_usage", 0.0)))
    cny = rem_usd * 7.15
    return {
        "provider": "openrouter",
        "label": "OpenRouter",
        "ok": True,
        "available": rem_usd > 0,
        "balance_rmb": round(cny, 2),
        "detail": f"${rem_usd:.2f} USD",
    }


async def _fetch_siliconflow_balance(api_key: str) -> Dict[str, Any]:
    url = "https://api.siliconflow.cn/v1/user/info"
    async with httpx.AsyncClient(timeout=12.0) as client:
        r = await client.get(url, headers={"Authorization": f"Bearer {api_key}"})
        r.raise_for_status()
        d = r.json().get("data") or {}
    bal = float(d.get("totalBalance", d.get("balance", 0.0)))
    return {
        "provider": "siliconflow",
        "label": "硅基流动",
        "ok": True,
        "available": bal > 0,
        "balance_rmb": round(bal, 2),
        "detail": f"总余额 ¥{bal:.2f}",
    }


async def fetch_real_balances(force: bool = False) -> Dict[str, Any]:
    """Query live API account balances for all unique supported providers in brain_pool."""
    now = time.time()
    if not force and _CACHE["data"] is not None and (now - _CACHE["ts"]) < CACHE_TTL_SEC:
        return _CACHE["data"]

    cfg = load_config()
    seen = set()
    accounts: List[Dict[str, Any]] = []
    unsupported_labels = {
        "openai": "OpenAI (GPT)",
        "gemini": "Google Gemini",
        "doubao": "字节豆包",
        "qwen": "阿里通义千问",
        "zhipu": "智谱 GLM",
    }

    for b in cfg.get("brain_pool", []):
        provider = b.get("provider", "")
        key = (b.get("api_key") or "").strip()
        if not key or not b.get("enabled", True):
            continue
        sig = (provider, key)
        if sig in seen:
            continue
        seen.add(sig)

        try:
            if provider == "deepseek":
                accounts.append(await _fetch_deepseek_balance(key))
            elif provider == "xiaomi_mimo":
                accounts.append(await _fetch_mimo_balance(key))
            elif provider == "openrouter":
                accounts.append(await _fetch_openrouter_balance(key))
            elif provider == "siliconflow":
                accounts.append(await _fetch_siliconflow_balance(key))
            elif provider in unsupported_labels:
                accounts.append(
                    {
                        "provider": provider,
                        "label": unsupported_labels[provider],
                        "ok": True,
                        "available": True,
                        "balance_rmb": None,
                        "detail": "官方未开放公开余额接口（需在控制台查看）",
                    }
                )
        except Exception as exc:
            accounts.append(
                {
                    "provider": provider,
                    "label": provider,
                    "ok": False,
                    "available": False,
                    "balance_rmb": None,
                    "detail": f"查询失败: {str(exc)[:60]}",
                }
            )

    total_rmb = round(sum(a["balance_rmb"] for a in accounts if isinstance(a.get("balance_rmb"), (int, float))), 2)
    result = {
        "accounts": accounts,
        "total_rmb": total_rmb,
        "has_real_balance": any(a.get("ok") and a.get("balance_rmb") is not None for a in accounts),
        "updated_at": now,
    }
    _CACHE["ts"] = now
    _CACHE["data"] = result
    return result


def get_cached_balances() -> Dict[str, Any]:
    return _CACHE["data"] or {"accounts": [], "total_rmb": 0.0, "has_real_balance": False, "updated_at": 0.0}
