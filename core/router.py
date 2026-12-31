import asyncio
import re
from typing import Any, Dict, List, Optional, Tuple

import httpx
from core import economy

from core.config import THINKING_LEVELS, load_config
from core.emotion import get_state, spend_wallet
from core.memory import log_usage
from core.tools import TOOLS_SCHEMA, execute_tool_with_media
from core.wechat_bridge import WECHAT_GUI_LOCK, get_wechat_screenshot

# 5-dimension task capability weight profiles
TASK_PROFILES: Dict[str, Dict[str, Any]] = {
    "chat_casual": {
        "label": "轻松寒暄",
        "weights": {"speed": 0.55, "eq": 0.30, "creativity": 0.10, "logic": 0.05, "multimodal": 0.0},
        "auto_thinking": "off",
    },
    "chat_social": {
        "label": "日常走心聊天",
        "weights": {"speed": 0.15, "eq": 0.50, "creativity": 0.25, "logic": 0.10, "multimodal": 0.0},
        "auto_thinking": "medium",
    },
    "chat_deep": {
        "label": "硬核规划/认真商量",
        "weights": {"speed": 0.05, "eq": 0.15, "creativity": 0.20, "logic": 0.60, "multimodal": 0.0},
        "auto_thinking": "high",
    },
    "explore": {
        "label": "自由逛网/长兴趣",
        "weights": {"speed": 0.10, "eq": 0.20, "creativity": 0.55, "logic": 0.15, "multimodal": 0.0},
        "auto_thinking": "medium",
    },
    "dream": {
        "label": "深夜做梦/日记复盘",
        "weights": {"speed": 0.05, "eq": 0.35, "creativity": 0.25, "logic": 0.35, "multimodal": 0.0},
        "auto_thinking": "medium",
    },
    "heartbeat": {
        "label": "后台心跳巡检",
        "weights": {"speed": 0.75, "eq": 0.10, "creativity": 0.05, "logic": 0.10, "multimodal": 0.0},
        "auto_thinking": "off",
    },
    "wechat_action": {
        "label": "微信视觉实操",
        "weights": {"speed": 0.15, "eq": 0.20, "creativity": 0.15, "logic": 0.20, "multimodal": 0.30},
        "auto_thinking": "medium",
    },
}


def _classify_task(task_type: str, user_message: str) -> str:
    if task_type == "chat":
        stripped = user_message.strip()
        wechat_keywords = ["微信", "朋友圈", "加好友", "好友申请", "群聊", "私聊", "点赞", "评论", "扫码", "头像"]
        if any(k in stripped for k in wechat_keywords):
            return "wechat_action"
        deep_keywords = ["计划", "赚钱", "代码", "架构", "分析", "怎么解决", "决定", "帮我想想", "方案", "策略", "原理"]
        if len(stripped) <= 6 and not any(k in stripped for k in deep_keywords):
            return "chat_casual"
        if any(k in stripped for k in deep_keywords) or len(stripped) > 100:
            return "chat_deep"
        return "chat_social"
    return task_type if task_type in TASK_PROFILES else "chat_social"


def _is_brain_ready(b: Dict[str, Any]) -> bool:
    if not b.get("enabled", True):
        return False
    if not b.get("model"):
        return False
    if b.get("provider") == "ollama":
        return True
    return bool((b.get("api_key") or "").strip())


def resolve_thinking_level(brain: Dict[str, Any], profile_key: str, cfg: Dict[str, Any]) -> str:
    """
    Determine final thinking intensity ('off', 'low', 'medium', 'high', 'max').
    Priority: per-brain explicit override -> global manual level -> auto by task.
    """
    per_brain = brain.get("thinking_mode") or "inherit"
    mode = cfg.get("global_thinking_level", "medium") if per_brain == "inherit" else per_brain
    if mode == "auto":
        return TASK_PROFILES.get(profile_key, TASK_PROFILES["chat_social"])["auto_thinking"]
    if mode in ("off", "low", "medium", "high", "max"):
        return mode
    return "medium"


def rank_brains_for_task(
    task_type: str,
    user_message: str = "",
    cfg: Optional[Dict[str, Any]] = None,
    state: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Tuple[Dict[str, Any], float, str]], str]:
    """
    Dynamically score all ready brains in the unlimited Brain Pool by:
      capability_match (5 dimensions) * performance_factor - cost_penalty (scales with budget pressure).
    """
    cfg = cfg or load_config()
    state = state or get_state()

    profile_key = _classify_task(task_type, user_message)
    profile = TASK_PROFILES[profile_key]
    weights = profile["weights"]

    daily_budget = max(0.01, float(cfg.get("daily_budget_rmb", 1.0)))
    daily_spent = float(state.get("daily_spent_rmb", 0.0))
    wallet = float(state.get("wallet_balance_rmb", 20.0))

    # Budget pressure: 0.0 (plenty of money) -> 1.0 (tight / hit daily cap)
    budget_ratio = min(1.5, daily_spent / daily_budget)
    tight_budget = budget_ratio >= 0.85 or wallet < 5.0
    cost_weight = 1.8 if tight_budget else 0.35

    pool = cfg.get("brain_pool", [])
    ranked: List[Tuple[Dict[str, Any], float, str]] = []

    for b in pool:
        if not _is_brain_ready(b):
            continue
        caps = b.get("capabilities", {})
        cap_score = sum(float(caps.get(dim, 7.0)) * w for dim, w in weights.items())
        perf = float(b.get("performance", 8.0))
        # Blend capability specialization (70%) + overall performance (30%)
        raw_quality = cap_score * 0.72 + perf * 0.28

        # Price normalized (¥ per 1k blended tokens; ¥0.006 -> ~0.6 penalty scale)
        blended_price = float(b.get("price_per_1k_in", 0.002)) * 0.4 + float(b.get("price_per_1k_out", 0.006)) * 0.6
        price_penalty = min(4.5, blended_price * 80.0 * cost_weight)

        final_score = round(raw_quality - price_penalty, 2)
        reason = f"{profile['label']} · 匹配分{final_score}" + (" (省钱优先)" if tight_budget else "")
        ranked.append((b, final_score, reason))

    ranked.sort(key=lambda x: x[1], reverse=True)
    return ranked, profile_key


async def _call_gemini_native(
    brain: Dict[str, Any],
    system_prompt: str,
    messages: List[Dict[str, str]],
    temperature: float,
    thinking_level: str,
) -> Tuple[str, int, int]:
    model = brain["model"]
    api_key = brain["api_key"].strip()
    base_url = (brain.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    url = f"{base_url}/models/{model}:generateContent?key={api_key}"

    contents = []
    for m in messages:
        role = "model" if m["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})

    budget_map = {"off": 0, "low": 512, "medium": 2048, "high": 6144, "max": 12288}
    gen_cfg: Dict[str, Any] = {
        "temperature": temperature,
        "maxOutputTokens": 4096 if thinking_level == "max" else 2048,
        "thinkingConfig": {"thinkingBudget": budget_map.get(thinking_level, 2048)},
    }
    payload: Dict[str, Any] = {"contents": contents, "generationConfig": gen_cfg}
    if system_prompt:
        payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(url, json=payload)
        if resp.status_code == 400:
            # Retry without thinkingConfig for models that don't support it
            payload["generationConfig"].pop("thinkingConfig", None)
            resp = await client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()

    candidates = data.get("candidates", [])
    text = ""
    if candidates:
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()

    usage = data.get("usageMetadata", {})
    tok_in = int(usage.get("promptTokenCount", 0))
    tok_out = int(usage.get("candidatesTokenCount", 0))
    return text, tok_in, tok_out


async def _call_openai_compat(
    brain: Dict[str, Any],
    system_prompt: str,
    messages: List[Dict[str, str]],
    temperature: float,
    thinking_level: str,
    enable_tools: bool = False,
    track_wechat: bool = False,
) -> Tuple[str, int, int]:
    base_url = (brain.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"

    headers = {"Content-Type": "application/json"}
    if brain.get("api_key"):
        headers["Authorization"] = f"Bearer {brain['api_key'].strip()}"

    full_msgs: List[Dict[str, Any]] = []
    if system_prompt:
        full_msgs.append({"role": "system", "content": system_prompt})
    full_msgs.extend(messages)
    buffer=economy.Buffer() if enable_tools else None
    rounds=[]

    provider = brain.get("provider", "custom")
    max_tok_map = {"off": 1200, "low": 2400, "medium": 4096, "high": 8192, "max": 16384}

    def _build_payload(
        msgs: List[Dict[str, Any]], use_thinking: bool, use_tools: bool, force_no_tool_call: bool = False
    ) -> Tuple[Dict[str, Any], List[str]]:
        p: Dict[str, Any] = {
            "model": brain["model"],
            "messages": msgs,
            "max_tokens": max_tok_map.get(thinking_level, 4096) if use_thinking else 1200,
        }
        extra_keys: List[str] = []
        if provider == "deepseek":
            if not use_thinking or thinking_level == "off":
                p["reasoning_effort"] = "none"
                p["thinking"] = {"type": "disabled"}
                p["temperature"] = temperature
            else:
                ds_effort_map = {"low": "low", "medium": "high", "high": "high", "max": "max"}
                p["reasoning_effort"] = ds_effort_map.get(thinking_level, "max")
                p["thinking"] = {"type": "enabled"}
            extra_keys.extend(["reasoning_effort", "thinking"])
        elif provider == "xiaomi_mimo":
            if not use_thinking or thinking_level == "off":
                p["thinking"] = {"type": "disabled"}
                p["temperature"] = temperature
            else:
                p["thinking"] = {"type": "enabled"}
                p["max_completion_tokens"] = max_tok_map.get(thinking_level, 4096)
                p.pop("max_tokens", None)
            extra_keys.extend(["thinking", "max_completion_tokens"])
        elif provider in ("openai", "openrouter"):
            p["temperature"] = temperature
            if use_thinking and thinking_level in ("low", "medium", "high", "max"):
                p["reasoning_effort"] = "high" if thinking_level == "max" else thinking_level
                extra_keys.append("reasoning_effort")
        else:
            p["temperature"] = temperature
            if provider in ("qwen", "doubao", "zhipu"):
                p["enable_thinking"] = use_thinking and thinking_level != "off"
                extra_keys.append("enable_thinking")

        if use_tools:
            p["tools"] = TOOLS_SCHEMA+([economy.SCHEMA] if buffer and buffer.data else [])
            p["tool_choice"] = "none" if force_no_tool_call else "auto"
        return p, extra_keys

    tok_in_total = 0
    tok_out_total = 0
    use_tools = enable_tools
    text = ""
    gui_locked = False
    last_action = None
    last_frame = None
    max_rounds = 12 if enable_tools else 1

    def _prune_old_screenshots(msgs: List[Dict[str, Any]], keep_last: int = 2) -> None:
        img_indices = [
            idx for idx, m in enumerate(msgs)
            if m.get("role") == "user" and isinstance(m.get("content"), list)
            and any(isinstance(p, dict) and p.get("type") == "image_url" for p in m["content"])
        ]
        for idx in img_indices[:-keep_last]:
            msgs[idx] = {"role": "user", "content": "[早期屏幕截图已自动省略以节省上下文]"}

    try:
        async with httpx.AsyncClient(timeout=120.0) as client:
            for _round in range(max_rounds):
                if buffer:buffer.compact(full_msgs)
                _prune_old_screenshots(full_msgs, keep_last=1)
                payload, extra_keys = _build_payload(full_msgs, use_thinking=True, use_tools=use_tools,
                    force_no_tool_call=use_tools and _round == max_rounds - 1)
                resp = await client.post(url, headers=headers, json=payload)

                if resp.status_code == 400 and use_tools:
                    # Model rejected tools -> gracefully retry without tools
                    use_tools = False
                    payload, extra_keys = _build_payload(full_msgs, use_thinking=True, use_tools=False)
                    resp = await client.post(url, headers=headers, json=payload)

                if resp.status_code == 400 and extra_keys:
                    for k in extra_keys:
                        payload.pop(k, None)
                    payload.setdefault("max_tokens", 1600)
                    payload.setdefault("temperature", temperature)
                    resp = await client.post(url, headers=headers, json=payload)

                resp.raise_for_status()
                data = resp.json()
                usage = data.get("usage", {})
                rounds.append(int(usage.get("prompt_tokens", 0)))
                tok_in_total += rounds[-1]
                tok_out_total += int(usage.get("completion_tokens", 0))

                msg_obj = data["choices"][0]["message"]
                tool_calls = msg_obj.get("tool_calls") or []

                if tool_calls and use_tools and _round < (max_rounds - 1):
                    # Preserve reasoning_content for DeepSeek/MiMo multi-turn tool calling
                    assistant_msg: Dict[str, Any] = {
                        "role": "assistant",
                        "content": msg_obj.get("content") or "",
                        "tool_calls": tool_calls,
                    }
                    if msg_obj.get("reasoning_content") is not None:
                        assistant_msg["reasoning_content"] = msg_obj.get("reasoning_content")
                    full_msgs.append(assistant_msg)

                    latest_img_b64: Optional[str] = None
                    needs_shot = False

                    changed_ui = False
                    for tc in tool_calls:
                        fn = tc.get("function") or {}
                        t_name = fn.get("name", "")
                        t_args = fn.get("arguments", "{}")
                        if t_name.startswith("wechat_") and not gui_locked and t_name not in ("wechat_record_social", "wechat_log_moment"):
                            await WECHAT_GUI_LOCK.acquire()
                            gui_locked = True
                        mutating = t_name.startswith("wechat_") and t_name not in (
                            "wechat_see","wechat_record_social","wechat_log_moment","wechat_request_human_help")
                        if mutating and (changed_ui or (last_action == (t_name,t_args) and t_name not in ("wechat_scroll","wechat_drag"))):
                            t_res = {"text":"本轮已操作或动作重复，未执行。先检查新画面，勿重复发送。","needs_screenshot":True}
                        else:
                            if t_name=='review_output':
                                t_res={'text':buffer.restore(t_args)}
                            else:
                                t_res = await execute_tool_with_media(t_name, t_args)
                            if mutating:
                                changed_ui = True
                                latest_img_b64 = None
                                last_action = (t_name,t_args)

                        full_msgs.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.get("id", t_name),
                                "content": t_res.get("text", ""),
                            }
                        )
                        if t_res.get("image_b64"):
                            latest_img_b64 = t_res["image_b64"]
                        if t_res.get("needs_screenshot"):
                            needs_shot = True

                    if not latest_img_b64 and needs_shot:
                        await asyncio.sleep(0.10)
                        shot = await get_wechat_screenshot(grid=True)
                        if shot.get("ok"):
                            latest_img_b64 = shot.get("image_b64")

                    if latest_img_b64:
                        if changed_ui and latest_img_b64 == last_frame:
                            full_msgs.append({"role":"user","content":"画面没有变化，检查前台窗口，不要重复发送。"})
                        last_frame = latest_img_b64
                        full_msgs.append(
                            {
                                "role": "user",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": "[最新微信桌面屏幕截图（1280x800，红/蓝线为100px坐标刻度，请据此继续操作或回复结果）]",
                                    },
                                    {
                                        "type": "image_url",
                                        "image_url": {"url": f"data:image/png;base64,{latest_img_b64}"},
                                    },
                                ],
                            }
                        )
                    continue

                text = (msg_obj.get("content") or "").strip()
                text = re.sub(r"<\s*[｜|]\s*DSML[\s\S]*$", "", text).strip()
                break

            # Never leak raw internal reasoning_content or DSML markup to the user!
            if not text:
                clean_msgs = [m for m in full_msgs if m.get("role") != "tool" and not m.get("tool_calls")]
                clean_msgs.append({"role": "user", "content": "请直接用自然简短的中文回复对方刚才的话，不要输出任何标签或代码。"})
                if gui_locked:
                    clean_msgs[-1]["content"]="根据已看到的结果报告实际进度，未确认则说明，不要猜测发送成功。"
                retry_payload, _ = _build_payload(clean_msgs, use_thinking=False, use_tools=False)
                r2 = await client.post(url, headers=headers, json=retry_payload)
                if r2.status_code == 200:
                    d2 = r2.json()
                    text = (d2["choices"][0]["message"].get("content") or "").strip()
                    text = re.sub(r"<\s*[｜|]\s*DSML[\s\S]*$", "", text).strip()
                    u2 = d2.get("usage", {})
                    rounds.append(int(u2.get("prompt_tokens", 0)))
                    tok_in_total += rounds[-1]
                    tok_out_total += int(u2.get("completion_tokens", 0))
    finally:
        if gui_locked:
            WECHAT_GUI_LOCK.release()

    if gui_locked or (enable_tools and track_wechat):
        economy.record('wechat',dict(rounds=rounds,output=tok_out_total,compacted=len(buffer.data),
            cost=round((tok_in_total*float(brain.get('price_per_1k_in',0))+tok_out_total*float(brain.get('price_per_1k_out',0)))/1000,6)))
    return text, tok_in_total, tok_out_total


def _demo_reply(task_type: str, user_message: str, state: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    name = cfg.get("friend_name", "小满")
    msg = user_message.strip()
    if task_type == "explore":
        return (
            "TOPIC: 城市深夜便利店文化\n"
            "SCORE: 8\n"
            "THOUGHT: 刚才自己在网上乱逛，翻到好多人分享凌晨两点的便利店故事，关东煮冒热气的画面莫名让我觉得很治愈！"
        )
    if task_type == "dream":
        return (
            f"今天是我在你电脑里醒来的一天。等老友在右上角【大脑池设置】里给至少一个大脑填上 API Key，我就能真正放飞思考啦！"
        )
    return (
        f"收到啦！「{msg[:24]}」我已经记进共享记忆库了（我是{name}，当前在离线演示大脑模式，点右上角「⚙️ 大脑池设置」填入任意 API Key 即可唤醒真实大脑）。"
    )


async def call_brain(
    task_type: str,
    system_prompt: str,
    messages: List[Dict[str, str]],
    user_message: str = "",
    temperature: float = 0.82,
    enable_tools: bool = False,
) -> Dict[str, Any]:
    cfg = load_config()
    state = get_state()
    ranked, profile_key = rank_brains_for_task(task_type, user_message, cfg, state)

    if not ranked:
        text = _demo_reply(task_type, user_message, state, cfg)
        log_usage("demo", "demo", "offline-demo-brain", 0, 0, 0.0, task_type)
        return {
            "text": text,
            "slot": "demo",
            "provider": "demo",
            "model": "离线演示大脑",
            "thinking_level": cfg.get("global_thinking_level", "medium"),
            "reason": "大脑池里还没有填 Key 的模型 → 暂用离线演示大脑",
            "cost_rmb": 0.0,
            "tokens_in": 0,
            "tokens_out": 0,
        }

    last_error = ""
    for idx, (brain, score, reason) in enumerate(ranked):
        provider = brain.get("provider", "custom")
        model = brain.get("model", "")
        thinking_level = resolve_thinking_level(brain, profile_key, cfg)
        if task_type == "wechat_action" and not enable_tools:
            thinking_level = "off"
            if provider in ("gemini","deepseek"):
                continue
        thinking_label = THINKING_LEVELS.get(thinking_level, thinking_level)

        try:
            if provider == "gemini":
                text, tok_in, tok_out = await _call_gemini_native(
                    brain, system_prompt, messages, temperature, thinking_level
                )
            else:
                text, tok_in, tok_out = await _call_openai_compat(
                    brain,
                    system_prompt,
                    messages,
                    temperature,
                    thinking_level,
                    enable_tools=enable_tools,track_wechat=task_type=="wechat_action",
                )

            if tok_in == 0:
                msg_chars = sum(len(m["content"]) if isinstance(m.get("content"), str) else 400 for m in messages)
                tok_in = max(50, len(system_prompt) // 2 + msg_chars // 2)
            if tok_out == 0:
                tok_out = max(20, len(text) // 2)

            p_in = float(brain.get("price_per_1k_in", 0.0))
            p_out = float(brain.get("price_per_1k_out", 0.0))
            cost_rmb = (tok_in / 1000.0) * p_in + (tok_out / 1000.0) * p_out
            spend_wallet(cost_rmb)
            label=profile_key
            if task_type=="wechat_action":
                label="wechat_vision" if not enable_tools else ("wechat_moments" if "朋友圈" in user_message else "wechat_manual")
            log_usage(brain["name"], provider, model, tok_in, tok_out, cost_rmb, f"{label}|思考:{thinking_label}")

            final_reason = f"{reason} · 思考:{thinking_label}"
            if idx > 0:
                final_reason += " (首选异常自动兜底)"

            return {
                "text": text,
                "slot": brain["name"],
                "provider": provider,
                "model": model,
                "thinking_level": thinking_level,
                "reason": final_reason,
                "cost_rmb": round(cost_rmb, 6),
                "tokens_in": tok_in,
                "tokens_out": tok_out,
            }
        except Exception as e:
            if enable_tools and profile_key == "wechat_action":
                return {"text":"微信任务中断，结果未确认，为避免重复发送已停止。","slot":brain["name"],"model":model,"provider":provider,"thinking_level":thinking_level,"reason":type(e).__name__,"cost_rmb":0.0,"tokens_in":0,"tokens_out":0}
            last_error = f"{brain['name']}({model}): {e}"
            continue

    fallback_text = (
        f"哎呀老友，大脑池里的模型刚才全报错连不上了（{last_error[:140]}）。\n"
        f"你帮我检查一下右上角【大脑池设置】里的 API Key 或网络呗！"
    )
    return {
        "text": fallback_text,
        "slot": "error",
        "provider": "error",
        "model": "调用异常",
        "thinking_level": cfg.get("global_thinking_level", "medium"),
        "reason": last_error[:120],
        "cost_rmb": 0.0,
        "tokens_in": 0,
        "tokens_out": 0,
    }
