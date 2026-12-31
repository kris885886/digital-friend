"""
HTTP bridge between digital-friend and the wechat-desktop container.
Provides serialized (locked) GUI inspection & control over the real Linux WeChat 4.x desktop,
plus QR/risk-control human escalation and shared memory integration.
"""
import asyncio
import base64
import os
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from core.config import SOUL_DIR, load_config
from core.memory import (
    create_help_request,
    list_help_requests,
    log_activity,
    save_message,
)
from core.wecom import push_proactive_to_wecom

WECHAT_DAEMON_URL = os.environ.get("WECHAT_DAEMON_URL", "http://wechat-desktop:18400").rstrip("/")
WECHAT_NOVNC_URL = os.environ.get("WECHAT_NOVNC_URL", "http://wechat-desktop:6080").rstrip("/")
ALERT_IMAGE_PATH = SOUL_DIR / "wechat_alert.png"

# Ensure only one agent/background flow drives the single WeChat GUI at a time
WECHAT_GUI_LOCK = asyncio.Lock()

_LAST_HELP_PUSH_AT = 0.0
_LAST_SEEN_SCREEN_HASH = ""


_client=None

def start_bridge():
    global _client
    if _client is None:
        _client=httpx.AsyncClient(trust_env=False,timeout=12.0,limits=httpx.Limits(max_keepalive_connections=4,keepalive_expiry=4.0))

async def close_bridge():
    global _client
    client,_client=_client,None
    if client:await client.aclose()

async def _fetch(method,url,timeout,body=None):
    opts={'timeout':timeout}
    if method=='POST':opts['json']=body or {}
    if _client is not None:return await _client.request(method,url,**opts)
    async with httpx.AsyncClient(trust_env=False) as client:
        return await client.request(method,url,**opts)

async def _req(method: str, path: str, json_body: Optional[Dict[str, Any]] = None, timeout: float = 12.0) -> Dict[str, Any]:
    url = f"{WECHAT_DAEMON_URL}{path}"
    try:
        r=await _fetch(method,url,timeout,json_body)
        r.raise_for_status()
        return r.json()

    except Exception as exc:
        return {"ok": False, "error": f"wechat-desktop 暂不可达: {exc}"}


async def get_wechat_status() -> Dict[str, Any]:
    return await _req("GET", "/status", timeout=8.0)


async def get_wechat_screenshot(grid: bool = True) -> Dict[str, Any]:
    return await _req("GET", f"/screenshot?grid={1 if grid else 0}&format=json", timeout=10.0)


async def get_wechat_screenshot_png(grid: bool = False) -> Optional[bytes]:
    url = f"{WECHAT_DAEMON_URL}/screenshot?grid={1 if grid else 0}&format=png"
    try:
        r=await _fetch('GET',url,10.0)
        r.raise_for_status()
        return r.content

    except Exception:
        return None


async def get_wechat_ui_tree() -> Dict[str, Any]:
    return await _req("GET", "/ui_tree", timeout=8.0)


async def focus_wechat() -> Dict[str, Any]:
    return await _req("POST", "/focus_wechat", timeout=10.0)


async def launch_wechat() -> Dict[str, Any]:
    return await _req("POST", "/launch", timeout=10.0)


async def click_screen(x: int, y: int, button: str = "left", clicks: int = 1) -> Dict[str, Any]:
    return await _req("POST", "/click", {"x": int(x), "y": int(y), "button": button, "clicks": int(clicks)})


async def drag_screen(x1: int, y1: int, x2: int, y2: int) -> Dict[str, Any]:
    return await _req("POST", "/drag", {"x1": int(x1), "y1": int(y1), "x2": int(x2), "y2": int(y2)})


async def scroll_screen(x: int, y: int, direction: str = "down", steps: int = 5) -> Dict[str, Any]:
    return await _req("POST", "/scroll", {"x": int(x), "y": int(y), "direction": direction, "steps": int(steps)})


async def type_text(text: str, enter: bool = False, clear_first: bool = False) -> Dict[str, Any]:
    return await _req("POST", "/type", {"text": text, "enter": enter, "clear_first": clear_first})


async def press_hotkey(keys: str) -> Dict[str, Any]:
    for chord in keys.lower().split():
        parts=set(chord.split("+"))
        if "l" in parts and parts.intersection({"ctrl","control","control_l","control_r","super","super_l","super_r"}):
            return {"ok":False,"error":"该快捷键会锁定微信，已拦截"}
    return await _req("POST", "/hotkey", {"keys": keys})


async def paste_image(workspace_path: Optional[str] = None, image_b64: Optional[str] = None) -> Dict[str, Any]:
    return await _req("POST", "/paste_image", {"workspace_path": workspace_path, "image_b64": image_b64})


def format_ui_tree_summary(elements: List[Dict[str, Any]], limit: int = 45) -> str:
    if not elements:
        return ""
    if len(elements) == 1 and "error" in elements[0]:
        return ""
    lines = []
    for el in elements[:limit]:
        label = (el.get("label") or "").replace("\n", " ").strip()
        if not label:
            continue
        lines.append(f"- [{el.get('role')}] \"{label[:40]}\" center=({el.get('cx')}, {el.get('cy')})")
    return "\n".join(lines)


async def trigger_wechat_human_help(reason: str, kind: str = "wechat_login", force_notify: bool = False) -> Dict[str, Any]:
    """
    Capture the current WeChat screen (e.g. QR code / captcha / risk verification),
    record an open help request in memory.db, save snapshot for the Web UI, and push alert via WeCom.
    """
    global _LAST_HELP_PUSH_AT
    now = time.time()

    png_bytes = await get_wechat_screenshot_png(grid=False)
    if png_bytes:
        ALERT_IMAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
        ALERT_IMAGE_PATH.write_bytes(png_bytes)

    open_helps = list_help_requests(only_open=True)
    existing_same = any(h["kind"] == kind for h in open_helps)
    if existing_same and not force_notify:
        return {"ok": True, "deduped": True, "reason": reason}

    _LAST_HELP_PUSH_AT = now
    title = "个人微信需要你帮忙扫码/验证" if "login" in kind or "扫码" in reason else "个人微信遇到异常需人工处理"
    msg = (
        f"我在云端操作个人微信时遇到了需要你出手的情况：{reason}\n"
        f"我已保存当前微信画面截图，你可以打开网页后台点击「📱 个人微信桌面」直接扫码或接管处理！"
    )
    req = create_help_request(kind=kind, title=title, message=msg)
    save_message(role="system_alert", content=f"🆘【{title}】{msg}", brain_used="微信桌面监护通知")
    log_activity("微信求助人工", reason[:80])
    await push_proactive_to_wecom(f"🆘【{title}】{reason}\n请打开小圣诞网页端查看实时二维码或进入微信远程桌面处理。")
    return {"ok": True, "help_request": req}
