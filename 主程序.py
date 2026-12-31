import asyncio
import hashlib
import hmac
import os
import random
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
import httpx
import websockets
from pydantic import BaseModel

from core.balance import fetch_real_balances
from core.wechat_bridge import (
    start_bridge,close_bridge,
    ALERT_IMAGE_PATH,
    WECHAT_NOVNC_URL,
    focus_wechat,
    get_wechat_screenshot_png,
    get_wechat_status,
    launch_wechat,
)
from core.wecom import (
    decrypt_message,
    parse_decrypted_message,
    parse_encrypted_xml,
    remember_user_id_if_empty,
    send_text_message,
    verify_signature,
)
from core.config import (
    BASE_DIR,
    PROVIDER_PRESETS,
    THINKING_LEVELS,
    load_config,
    mask_config_for_ui,
    save_config,
)
from core.emotion import (
    apply_time_decay,
    describe_mood,
    get_state,
    recharge_wallet,
    save_state,
)
from core import choices, wechat_conversation, growth, native_history
from core.life import (
    chat_with_friend,
    do_free_exploration,
    do_sleep_and_dream,
    do_wechat_moments_session,
    run_heartbeat_tick,
    run_wechat_task,
    run_wechat_watcher_tick,
    trigger_demo_help,
)
from core.memory import (
    add_memory,
    get_recent_usage,
    init_db,
    list_activities,
    list_contacts,
    list_diaries,
    list_help_requests,
    list_interests,
    list_memories,
    list_messages,
    list_moments,
    log_activity,
    resolve_help_request,
    save_message,
    simulate_time_pass,
)

STATIC_DIR = BASE_DIR / "static"


async def _heartbeat_loop() -> None:
    """Natural jittered autonomous living loop (never feels like a rigid metronome)."""
    await asyncio.sleep(random.randint(90, 180))
    while True:
        try:
            cfg = load_config()
            if cfg.get("auto_heartbeat_enabled", True):
                await run_heartbeat_tick()
        except Exception as exc:
            print(f"[Heartbeat Warning] {exc}")
        cfg = load_config()
        base_min = max(8, int(cfg.get("heartbeat_minutes", 20)))
        # Randomize wait between 0.6x and 1.8x of base interval so its rhythm feels organic!
        wait_sec = int(random.uniform(base_min * 0.6, base_min * 1.8) * 60)
        requested=wechat_conversation.next_check
        wechat_conversation.next_check=None
        if requested and cfg.get("auto_heartbeat_enabled",True):
            # Keep background model calls within the user's budget. Incoming chat is independent.
            from core.emotion import get_state
            spent=float(get_state().get("daily_spent_rmb",0))
            budget=max(.01,float(cfg.get("daily_budget_rmb",10)))
            floor=base_min if spent>=.8*budget else 2
            wait_sec=60*min(720,max(floor,requested))
        await asyncio.sleep(wait_sec)


async def _wechat_watcher_loop() -> None:
    """Lightweight zero-token background poll for WeChat QR login prompts and unread messages."""
    await asyncio.sleep(15)
    while True:
        try:
            await run_wechat_watcher_tick()
        except Exception as exc:
            print(f"[WeChat Watcher Warning] {type(exc).__name__}", flush=True)
        cfg = load_config()
        wx_cfg = cfg.get("wechat_desktop") or {}
        interval = 1.05 if wx_cfg.get("auto_reply",True) else max(2, int(wx_cfg.get("poll_interval_sec", 6)))
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    load_config()
    get_state()

    start_bridge()
    hb_task = asyncio.create_task(_heartbeat_loop())
    wx_task = asyncio.create_task(_wechat_watcher_loop())
    try:
        yield
    finally:
        hb_task.cancel()
        wx_task.cancel()
        await asyncio.gather(hb_task,wx_task,return_exceptions=True)
        await close_bridge()


app = FastAPI(title="Digital Friend - 你的数字朋友", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

COOKIE_NAME = "df_auth"


def _get_effective_password() -> str:
    env_pw = (os.environ.get("ACCESS_PASSWORD") or "").strip()
    if env_pw:
        return env_pw
    return (load_config().get("access_password") or "").strip()


def _make_auth_token(password: str) -> str:
    return hmac.new(password.encode("utf-8"), b"digital-friend-session-v1", hashlib.sha256).hexdigest()


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    # Bypass browser cookie auth for auth endpoints and Tencent WeCom callback (verified by SHA1 signature)
    needs_auth = (
        (path.startswith("/api/") and not path.startswith("/api/auth/") and not path.startswith("/api/wecom/callback"))
        or path.startswith("/wechat-vnc")
    )
    if needs_auth:
        pw = _get_effective_password()
        if pw:
            cookie_val = request.cookies.get(COOKIE_NAME, "")
            if not hmac.compare_digest(cookie_val, _make_auth_token(pw)):
                if path.startswith("/wechat-vnc"):
                    return PlainTextResponse("请先在主界面输入访问密码登录", status_code=401)
                return JSONResponse(status_code=401, content={"error": "需要输入访问密码", "auth_required": True})
    return await call_next(request)


class LoginRequest(BaseModel):
    password: str


@app.get("/api/auth/status")
async def api_auth_status(request: Request):
    pw = _get_effective_password()
    if not pw:
        return {"locked": False, "authenticated": True}
    cookie_val = request.cookies.get(COOKIE_NAME, "")
    authed = hmac.compare_digest(cookie_val, _make_auth_token(pw))
    return {"locked": True, "authenticated": authed}


@app.post("/api/auth/login")
async def api_auth_login(req: LoginRequest, response: Response):
    pw = _get_effective_password()
    if not pw or hmac.compare_digest(req.password.strip(), pw):
        if pw:
            response.set_cookie(
                key=COOKIE_NAME,
                value=_make_auth_token(pw),
                max_age=30 * 86400,
                httponly=True,
                samesite="lax",
            )
        return {"ok": True}
    return JSONResponse(status_code=401, content={"ok": False, "error": "密码不对哦，再试一次"})


@app.post("/api/auth/logout")
async def api_auth_logout(response: Response):
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


class ChatRequest(BaseModel):
    message: str


class ThinkingUpdateRequest(BaseModel):
    level: str


class ConfigUpdateRequest(BaseModel):
    friend_name: Optional[str] = None
    user_name: Optional[str] = None
    persona_seed: Optional[str] = None
    daily_budget_rmb: Optional[float] = None
    heartbeat_minutes: Optional[int] = None
    auto_heartbeat_enabled: Optional[bool] = None
    access_password: Optional[str] = None
    clear_access_password: Optional[bool] = False
    global_thinking_level: Optional[str] = None
    brain_pool: Optional[List[Dict[str, Any]]] = None
    wecom: Optional[Dict[str, Any]] = None
    wechat_desktop: Optional[Dict[str, Any]] = None


class WeChatCommandRequest(BaseModel):
    instruction: str


class WeComTestRequest(BaseModel):
    message: str = "嗨！企业微信已经连通啦，以后我可以在手机微信里找你聊天了。"


class RechargeRequest(BaseModel):
    amount_rmb: float = 10.0


class ResolveHelpRequest(BaseModel):
    note: str = "老友已帮忙搞定"
    recharge_rmb: float = 0.0


class DemoHelpRequest(BaseModel):
    kind: str = "login"


class TimeSkipRequest(BaseModel):
    days: float = 7.0


@app.get("/")
async def index():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/native-history")
async def native_transcript():
    from contextlib import closing
    from core.memory import get_conn
    from core.recall import SECRET
    if not _get_effective_password():
        return JSONResponse({"error":"请先启用访问密码"},status_code=403)
    with closing(get_conn()) as db:
        entries=[*native_history.rows(),*native_history.live_rows(db)]
    return JSONResponse([r for r in entries if not SECRET.search(r['body'])],
                        headers={"Cache-Control":"private, no-store"})

@app.get("/api/dashboard")
async def get_dashboard():
    st = apply_time_decay()
    cfg = load_config()
    real_balances = await fetch_real_balances(force=False)
    if real_balances.get("has_real_balance"):
        st["wallet_balance_rmb"] = real_balances["total_rmb"]
        save_state(st)
    return {
        "state": st,
        "mood_label": describe_mood(st),
        "preferences": choices.read(),
        "growth": growth.summary() if _get_effective_password() else {},
        "real_balances": real_balances,
        "config": mask_config_for_ui(cfg),
        "presets": PROVIDER_PRESETS,
        "thinking_levels": THINKING_LEVELS,
        "messages": list_messages(limit=60),
        "memories": list_memories(limit=50),
        "interests": list_interests(),
        "activities": list_activities(limit=20),
        "diaries": list_diaries(limit=7),
        "help_requests": list_help_requests(only_open=False),
        "usage": get_recent_usage(limit=15),
        "contacts": list_contacts(limit=30),
        "moments": list_moments(limit=20),
    }


class SavingsUpdateRequest(BaseModel):
    savings_rmb: float = 0.0


@app.post("/api/savings")
async def api_update_savings(req: SavingsUpdateRequest):
    st = get_state()
    st["savings_rmb"] = round(max(0.0, float(req.savings_rmb)), 2)
    save_state(st)
    return {"savings_rmb": st["savings_rmb"], "state": st}


@app.post("/api/balances/refresh")
async def api_refresh_balances():
    bal = await fetch_real_balances(force=True)
    if bal.get("has_real_balance"):
        st = get_state()
        st["wallet_balance_rmb"] = bal["total_rmb"]
        save_state(st)
    return bal


@app.post("/api/thinking")
async def api_set_thinking(req: ThinkingUpdateRequest):
    level = req.level if req.level in THINKING_LEVELS else "medium"
    cfg = load_config()
    cfg["global_thinking_level"] = level
    saved = save_config(cfg)
    return {
        "global_thinking_level": saved["global_thinking_level"],
        "label": THINKING_LEVELS[saved["global_thinking_level"]],
    }


@app.post("/api/chat")
async def api_chat(req: ChatRequest):
    text = req.message.strip()
    if not text:
        return {"error": "消息不能为空"}
    return await chat_with_friend(text)


@app.post("/api/actions/explore")
async def api_explore():
    return await do_free_exploration()


@app.post("/api/actions/sleep")
async def api_sleep():
    return await do_sleep_and_dream()


@app.post("/api/actions/time_skip")
async def api_time_skip(req: TimeSkipRequest):
    sweep = simulate_time_pass(days=req.days)
    return {"days": req.days, "forgetting": sweep}


@app.post("/api/actions/recharge")
async def api_recharge(req: RechargeRequest):
    st = recharge_wallet(req.amount_rmb)
    add_memory(
        content=f"好朋友给我小金库投喂了 ¥{req.amount_rmb:.2f} 算力饭钱，超级感动！",
        category="personal",
        importance=8,
        emotion_intensity=0.75,
        emotion_label="感动开心",
    )
    save_message(
        role="assistant",
        content=f"哇谢谢老友投喂 ¥{req.amount_rmb:.2f} 饭钱！小金库现在有 ¥{st['wallet_balance_rmb']:.2f} 了，这下能踏实逛世界啦！",
        brain_used="钱包事件",
        mood_snapshot=describe_mood(st),
    )
    return {"state": st}


@app.post("/api/actions/demo_help")
async def api_demo_help(req: DemoHelpRequest):
    return trigger_demo_help(req.kind)


@app.post("/api/help/{help_id}/resolve")
async def api_resolve_help(help_id: int, req: ResolveHelpRequest):
    resolved = resolve_help_request(help_id, req.note)
    if not resolved:
        return {"error": "未找到该求助"}
    if req.recharge_rmb > 0:
        recharge_wallet(req.recharge_rmb)
    st = get_state()
    st["pleasure"] = min(1.0, round(st["pleasure"] + 0.2, 3))
    save_state(st)
    add_memory(
        content=f"我之前遇到困难（{resolved['title']}），好朋友帮我解决了（{req.note}），真靠谱！",
        category="help",
        importance=8,
        emotion_intensity=0.7,
        emotion_label="安心感激",
    )
    save_message(
        role="assistant",
        content=f"收到！太感谢你帮我搞定「{resolved['title']}」啦（{req.note}），有你罩着真踏实，我接着干我的事去！",
        brain_used="求助解决回调",
        mood_snapshot=describe_mood(st),
    )
    return {"resolved": resolved, "state": st}


@app.post("/api/config")
async def api_update_config(req: ConfigUpdateRequest):
    cfg = load_config()
    if req.friend_name is not None:
        cfg["friend_name"] = req.friend_name.strip() or "小满"
    if req.user_name is not None:
        cfg["user_name"] = req.user_name.strip() or "老友"
    if req.persona_seed is not None:
        cfg["persona_seed"] = req.persona_seed.strip()
    if req.daily_budget_rmb is not None:
        cfg["daily_budget_rmb"] = max(0.05, float(req.daily_budget_rmb))
    if req.heartbeat_minutes is not None:
        cfg["heartbeat_minutes"] = max(5, int(req.heartbeat_minutes))
    if req.auto_heartbeat_enabled is not None:
        cfg["auto_heartbeat_enabled"] = bool(req.auto_heartbeat_enabled)
    if req.clear_access_password:
        cfg["access_password"] = ""
    elif req.access_password is not None and req.access_password.strip():
        cfg["access_password"] = req.access_password.strip()
    if req.global_thinking_level in THINKING_LEVELS:
        cfg["global_thinking_level"] = req.global_thinking_level

    if req.brain_pool is not None:
        existing_keys = {b["id"]: b.get("api_key", "") for b in cfg.get("brain_pool", [])}
        new_pool = []
        for incoming in req.brain_pool:
            bid = incoming.get("id", "")
            item = dict(incoming)
            if item.get("clear_key"):
                item["api_key"] = ""
            elif not (item.get("api_key") or "").strip():
                # Keep previously saved API key if field left blank
                item["api_key"] = existing_keys.get(bid, "")
            new_pool.append(item)
        cfg["brain_pool"] = new_pool

    if req.wecom is not None:
        wc = cfg.setdefault("wecom", {})
        if "enabled" in req.wecom:
            wc["enabled"] = bool(req.wecom["enabled"])
        for field in ("corp_id", "agent_id", "default_user_id"):
            if field in req.wecom and req.wecom[field] is not None:
                wc[field] = str(req.wecom[field]).strip()
        for secret_field in ("secret", "token", "encoding_aes_key"):
            val = (req.wecom.get(secret_field) or "").strip()
            if val:
                wc[secret_field] = val

    if req.wechat_desktop is not None:
        wxd = cfg.setdefault("wechat_desktop", {})
        for bfield in ("enabled", "auto_reply", "auto_moments"):
            if bfield in req.wechat_desktop:
                wxd[bfield] = bool(req.wechat_desktop[bfield])
        if "owner_wechat_name" in req.wechat_desktop and req.wechat_desktop["owner_wechat_name"] is not None:
            wxd["owner_wechat_name"] = str(req.wechat_desktop["owner_wechat_name"]).strip()
        if "poll_interval_sec" in req.wechat_desktop and req.wechat_desktop["poll_interval_sec"] is not None:
            wxd["poll_interval_sec"] = max(2, int(req.wechat_desktop["poll_interval_sec"]))
        if "max_daily_moments" in req.wechat_desktop and req.wechat_desktop["max_daily_moments"] is not None:
            wxd["max_daily_moments"] = max(1, int(req.wechat_desktop["max_daily_moments"]))

    saved = save_config(cfg)
    return {"config": mask_config_for_ui(saved)}


# ============================================================
# Official Enterprise WeChat (WeCom / 企业微信) Endpoints
# ============================================================

_SEEN_WECOM_MSG_IDS: set = set()


async def _handle_wecom_reply(from_user: str, content: str) -> None:
    try:
        remember_user_id_if_empty(from_user)
        res = await chat_with_friend(content)
        reply_text = res["reply"]["content"]
        ok, err = await send_text_message(reply_text, to_user=from_user)
        if not ok:
            print(f"[WeCom Reply Error] {err}")
    except Exception as exc:
        print(f"[WeCom Reply Exception] {exc}")


@app.get("/api/wecom/callback")
async def wecom_callback_verify(msg_signature: str = "", timestamp: str = "", nonce: str = "", echostr: str = ""):
    wc = load_config().get("wecom") or {}
    token = (wc.get("token") or "").strip()
    aes_key = (wc.get("encoding_aes_key") or "").strip()
    corp_id = (wc.get("corp_id") or "").strip()
    if not token or not aes_key:
        return PlainTextResponse("WeCom token/encoding_aes_key not configured", status_code=400)
    if not verify_signature(token, timestamp, nonce, echostr, msg_signature):
        return PlainTextResponse("Invalid signature", status_code=403)
    try:
        plain = decrypt_message(aes_key, echostr, expected_corp_id=corp_id)
        return PlainTextResponse(plain)
    except Exception as exc:
        return PlainTextResponse(f"Decrypt error: {exc}", status_code=400)


@app.post("/api/wecom/callback")
async def wecom_callback_receive(request: Request, msg_signature: str = "", timestamp: str = "", nonce: str = ""):
    wc = load_config().get("wecom") or {}
    token = (wc.get("token") or "").strip()
    aes_key = (wc.get("encoding_aes_key") or "").strip()
    corp_id = (wc.get("corp_id") or "").strip()
    if not token or not aes_key:
        return PlainTextResponse("success")
    try:
        body = (await request.body()).decode("utf-8")
        encrypted = parse_encrypted_xml(body)
        if not verify_signature(token, timestamp, nonce, encrypted, msg_signature):
            return PlainTextResponse("Invalid signature", status_code=403)
        xml_plain = decrypt_message(aes_key, encrypted, expected_corp_id=corp_id)
        msg = parse_decrypted_message(xml_plain)

        # Deduplicate retried deliveries from Tencent
        mid = msg.get("msg_id")
        if mid:
            if mid in _SEEN_WECOM_MSG_IDS:
                return PlainTextResponse("success")
            _SEEN_WECOM_MSG_IDS.add(mid)
            if len(_SEEN_WECOM_MSG_IDS) > 500:
                _SEEN_WECOM_MSG_IDS.clear()

        if msg["msg_type"] == "text" and msg["content"] and msg["from_user"]:
            asyncio.create_task(_handle_wecom_reply(msg["from_user"], msg["content"]))
    except Exception as exc:
        print(f"[WeCom Callback Error] {exc}")
    # Always return quickly so WeCom doesn't retry after 5s timeout
    return PlainTextResponse("success")


@app.post("/api/wecom/test")
async def api_wecom_test(req: WeComTestRequest):
    ok, msg = await send_text_message(req.message)
    return {"ok": ok, "detail": msg}


# ============================================================
# Personal WeChat Desktop Control & Auth-Protected noVNC Proxy
# ============================================================


@app.get("/api/wechat/status")
async def api_wechat_status():
    st = await get_wechat_status()
    return {
        "desktop": st,
        "contacts": list_contacts(limit=30),
        "moments": list_moments(limit=20),
        "has_alert_image": ALERT_IMAGE_PATH.exists(),
    }


@app.get("/api/wechat/screenshot")
async def api_wechat_screenshot(grid: int = 0):
    raw = await get_wechat_screenshot_png(grid=bool(grid))
    if not raw:
        return PlainTextResponse("WeChat desktop screenshot unavailable", status_code=503)
    return Response(content=raw, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.get("/api/wechat/alert_image")
async def api_wechat_alert_image():
    if ALERT_IMAGE_PATH.exists():
        return Response(
            content=ALERT_IMAGE_PATH.read_bytes(),
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )
    raw = await get_wechat_screenshot_png(grid=False)
    if not raw:
        return PlainTextResponse("No alert image", status_code=404)
    return Response(content=raw, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/wechat/launch")
async def api_wechat_launch():
    res = await launch_wechat()
    await focus_wechat()
    return res


@app.post("/api/wechat/command")
async def api_wechat_command(req: WeChatCommandRequest):
    inst = req.instruction.strip()
    if not inst:
        return {"error": "指令不能为空"}
    return await run_wechat_task(inst, task_label="手动微信操作")


@app.post("/api/wechat/moments")
async def api_wechat_moments():
    return await do_wechat_moments_session(mode="manual")


@app.get("/wechat-vnc")
async def wechat_vnc_root():
    return RedirectResponse("/wechat-vnc/vnc.html?autoconnect=1&resize=scale&path=wechat-vnc/websockify")


@app.websocket("/wechat-vnc/websockify")
async def wechat_vnc_ws(websocket: WebSocket):
    pw = _get_effective_password()
    if pw:
        cookie_val = websocket.cookies.get(COOKIE_NAME, "")
        if not hmac.compare_digest(cookie_val, _make_auth_token(pw)):
            await websocket.close(code=1008)
            return

    proto_hdr = websocket.headers.get("sec-websocket-protocol") or ""
    subproto = "binary" if "binary" in proto_hdr else None
    await websocket.accept(subprotocol=subproto)

    upstream_url = WECHAT_NOVNC_URL.replace("http://", "ws://").replace("https://", "wss://") + "/websockify"
    try:
        async with websockets.connect(
            upstream_url,
            subprotocols=["binary"] if subproto else None,
            max_size=None,
        ) as upstream:
            async def c2u():
                try:
                    while True:
                        msg = await websocket.receive()
                        if msg["type"] == "websocket.disconnect":
                            break
                        if msg.get("bytes") is not None:
                            await upstream.send(msg["bytes"])
                        elif msg.get("text") is not None:
                            await upstream.send(msg["text"])
                except WebSocketDisconnect:
                    pass

            async def u2c():
                try:
                    async for data in upstream:
                        if isinstance(data, bytes):
                            await websocket.send_bytes(data)
                        else:
                            await websocket.send_text(data)
                except Exception:
                    pass

            await asyncio.gather(c2u(), u2c(), return_exceptions=True)
    except Exception:
        try:
            await websocket.close()
        except Exception:
            pass


@app.api_route("/wechat-vnc/{subpath:path}", methods=["GET", "HEAD"])
async def wechat_vnc_http(subpath: str, request: Request):
    target = f"{WECHAT_NOVNC_URL}/{subpath}"
    if request.url.query:
        target += f"?{request.url.query}"
    async with httpx.AsyncClient(timeout=15.0) as client:
        r = await client.request(request.method, target)
    headers = {}
    ct = r.headers.get("content-type")
    if ct:
        headers["Content-Type"] = ct
    return Response(content=r.content, status_code=r.status_code, headers=headers)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="0.0.0.0", port=8000, reload=False)
