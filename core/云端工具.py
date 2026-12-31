"""
Sandboxed cloud computer toolkit for 小圣诞.
Gives her real ability to inspect her cloud room, read/write files in her own workspace,
run safe shell commands, and fetch public web pages — while protecting API secrets and host stability.
"""
import asyncio
import json
import os
import platform
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List

import httpx

from core.balance import get_cached_balances
from core.config import SOUL_DIR, load_config
from core.memory import add_memory, log_activity, log_moment, upsert_contact
from core.wechat_bridge import (
    WECHAT_GUI_LOCK,
    click_screen,
    drag_screen,
    focus_wechat,
    format_ui_tree_summary,
    get_wechat_screenshot,
    get_wechat_status,
    get_wechat_ui_tree,
    paste_image,
    press_hotkey,
    scroll_screen,
    trigger_wechat_human_help,
    type_text,
)

WORKSPACE_DIR = SOUL_DIR / "workspace"

# Safety guardrails for run_command: prevent wiping OS, locking out SSH, or leaking API keys
_BLOCKED_PATTERNS = [
    r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f?\s+/(?:\s|$|\*)",
    r"\bmkfs\b",
    r"\bdd\s+if=",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\bpoweroff\b",
    r"\binit\s+0\b",
    r"\bpasswd\b",
    r"/etc/shadow",
    r"config\.json",
    r":\(\)\s*\{\s*:\|:\s*&\s*\};:",
]

TOOLS_SCHEMA: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_system_info",
            "description": "查看自己所住云端电脑的真实状态（系统、CPU核心、内存、硬盘剩余空间、工作目录和当前算力余额）。",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "列出自己云端房间工作区（soul/workspace）里的文件和文件夹。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "相对工作区的子路径，默认 '.'",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取自己云端工作区里的文本文件内容。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对工作区的文件路径"}
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "在自己云端工作区里创建或覆盖文本文件（笔记、草稿、脚本、计划、日记片段等）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "相对工作区的文件路径"},
                    "content": {"type": "string", "description": "要写入的完整文本内容"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "以低权限只读方式运行工作区脚本和计算。使用 write_file 保存工作区文件，不能更改记忆、配置或程序。",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "要执行的命令"}
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_web_page",
            "description": "访问并读取一个公开网页（http/https）的正文文本，用来查资料或看链接内容。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "以 http:// 或 https:// 开头的网页链接"}
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_see",
            "description": "查看你云端电脑上的真实微信桌面屏幕画面（返回带像素坐标网格的实时截图与窗口信息）。做任何微信操作前先用它看清界面。",
            "parameters": {
                "type": "object",
                "properties": {
                    "grid": {"type": "boolean", "description": "是否叠加 100px 坐标刻度线方便精确定位点击，默认 true"},
                    "focus": {"type": "boolean", "description": "是否先激活前置微信窗口，默认 true"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_click",
            "description": "像真人一样点击微信桌面屏幕的某个 (x, y) 像素坐标（支持左键、右键、双击，比如点联系人、点朋友圈图标、点发送、点点赞评论按钮）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer", "description": "横向 X 坐标 (0~1279)"},
                    "y": {"type": "integer", "description": "纵向 Y 坐标 (0~799)"},
                    "button": {"type": "string", "description": "left / right / middle，默认 left"},
                    "clicks": {"type": "integer", "description": "点击次数，1 为单击，2 为双击，默认 1"},
                },
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_type",
            "description": "在当前已点中的微信输入框/搜索框里输入中文、英文或 Emoji（支持先清空再输入，以及输入后直接按回车发送）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "要输入的文本内容"},
                    "enter": {"type": "boolean", "description": "输入后是否按回车键（发消息或搜索时设为 true），默认 false"},
                    "clear_first": {"type": "boolean", "description": "输入前是否先 Ctrl+A 清空原内容，默认 false"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_hotkey",
            "description": "在微信桌面按快捷键，例如 'ctrl+f'（搜索联系人）、'Return'（回车）、'Escape'（退出弹窗/取消）、'ctrl+a BackSpace'（清空）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "keys": {"type": "string", "description": "xdotool 格式快捷键，多个用空格分隔"}
                },
                "required": ["keys"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_scroll",
            "description": "在微信屏幕上指定 (x, y) 区域上下滚动滚轮（用于刷朋友圈、翻聊天记录、翻联系人列表）。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer", "description": "滚动区域的 X 坐标"},
                    "y": {"type": "integer", "description": "滚动区域的 Y 坐标"},
                    "direction": {"type": "string", "description": "down 或 up"},
                    "steps": {"type": "integer", "description": "滚动格数 (1~20)，默认 5"},
                },
                "required": ["x", "y", "direction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_drag",
            "description": "在微信屏幕上进行鼠标拖拽操作。",
            "parameters": {
                "type": "object",
                "properties": {
                    "x1": {"type": "integer"},
                    "y1": {"type": "integer"},
                    "x2": {"type": "integer"},
                    "y2": {"type": "integer"},
                },
                "required": ["x1", "y1", "x2", "y2"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_paste_image",
            "description": "把你房间工作区 (soul/workspace) 里的图片文件复制到剪贴板并粘贴进当前微信聊天框或朋友圈发图界面。",
            "parameters": {
                "type": "object",
                "properties": {
                    "workspace_path": {"type": "string", "description": "相对 soul/workspace 的图片文件名或路径"}
                },
                "required": ["workspace_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_request_human_help",
            "description": "当微信出现登录二维码、手机确认、滑块/人脸验证或风控提示时调用，自动截图并通知主人帮忙处理。",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "具体遇到了什么需要主人帮忙的情况"},
                    "kind": {"type": "string", "description": "wechat_login / wechat_verify / wechat_risk"},
                },
                "required": ["reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_record_social",
            "description": "把你在微信上聊过的好友或群聊的身份、关系、印象和对话要点存入共享记忆库，确保不同人的记忆绝对不会混乱。",
            "parameters": {
                "type": "object",
                "properties": {
                    "peer_name": {"type": "string", "description": "对方的微信昵称/备注名或群聊名称"},
                    "is_group": {"type": "boolean", "description": "是否为群聊，默认 false"},
                    "relationship": {"type": "string", "description": "关系定位（如：主人/老友、新认识的朋友、大学同学群等）"},
                    "notes": {"type": "string", "description": "你对这个人的印象或备注"},
                    "memory_summary": {"type": "string", "description": "这次聊天值得记住的内容"},
                    "importance": {"type": "integer", "description": "重要程度 1~10，默认 6"},
                },
                "required": ["peer_name", "memory_summary"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wechat_log_moment",
            "description": "记录你发朋友圈、点赞、评论或浏览朋友圈的动态到记忆库中。",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "description": "post / like / comment / browse"},
                    "content": {"type": "string", "description": "朋友圈正文内容"},
                    "author": {"type": "string", "description": "发这条朋友圈的人（自己填 '小圣诞'）"},
                    "comment_text": {"type": "string", "description": "评论内容（如有）"},
                },
                "required": ["action", "content"],
            },
        },
    },
]


TOOLS_SCHEMA.extend([
    {"type":"function","function":{"name":"wechat_panel",
    "description":"识别并打开聊天工具栏或右键菜单。quote 引用、forward 转发已有气泡或卡片，必须给原消息正文坐标。emoji 打开表情，file 打开文件框。只准备，核对返回画面后再决定。",
    "parameters":{"type":"object","properties":{"kind":{"type":"string","enum":["quote","forward","emoji","file"]},"x":{"type":"integer"},"y":{"type":"integer"}},"required":["kind"]}}},
    {"type":"function","function":{"name":"wechat_media",
    "description":"不带参数列出可用图片视频。图片粘贴进已核对的聊天。视频仅在文件选择器已打开时填写路径，之后看图确认。不自动发送。",
    "parameters":{"type":"object","properties":{"path":{"type":"string"},"file_dialog_visible":{"type":"boolean"}}}}}
])

def _ensure_workspace() -> Path:
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    return WORKSPACE_DIR


def _safe_resolve(rel_path: str) -> Path:
    ws = _ensure_workspace().resolve()
    target = (ws / (rel_path or ".").lstrip("/\\")).resolve()
    if target != ws and ws not in target.parents:
        raise ValueError("只能访问自己房间工作区 (soul/workspace) 里面的文件")
    return target


def _tool_get_system_info() -> str:
    ws = _ensure_workspace()
    disk = shutil.disk_usage(str(ws))
    mem_info = ""
    if os.path.exists("/proc/meminfo"):
        lines = Path("/proc/meminfo").read_text(encoding="utf-8", errors="ignore").splitlines()
        parsed = {}
        for ln in lines[:10]:
            parts = ln.split(":")
            if len(parts) == 2:
                parsed[parts[0].strip()] = parts[1].strip()
        mem_info = f"内存总量 {parsed.get('MemTotal', '?')}，可用 {parsed.get('MemAvailable', '?')}"
    bal = get_cached_balances()
    bal_str = ""
    if bal.get("has_real_balance"):
        items = [f"{a['label']}: ¥{a['balance_rmb']:.2f}" for a in bal.get("accounts", []) if a.get("ok") and a.get("balance_rmb") is not None]
        bal_str = " / ".join(items)
    files = list(ws.rglob("*"))
    return (
        f"系统: {platform.system()} {platform.release()} ({platform.machine()})\n"
        f"CPU 核心: {os.cpu_count() or 1}\n"
        f"{mem_info}\n"
        f"硬盘: 总共 {disk.total / (1024**3):.1f} GB，已用 {disk.used / (1024**3):.1f} GB，剩余 {disk.free / (1024**3):.1f} GB\n"
        f"工作目录: {ws}（当前共有 {sum(1 for f in files if f.is_file())} 个文件）\n"
        f"真实 API 余额: {bal_str or '暂未同步'}"
    )


def _tool_list_files(path: str = ".") -> str:
    target = _safe_resolve(path)
    if not target.exists():
        return f"路径不存在: {path}"
    if target.is_file():
        return f"这是一个文件: {path} ({target.stat().st_size} bytes)"
    items = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    if not items:
        return "（目录目前是空的）"
    lines = []
    for p in items[:60]:
        kind = "[目录]" if p.is_dir() else f"[文件 {p.stat().st_size}B]"
        lines.append(f"{kind} {p.name}")
    return "\n".join(lines)


def _tool_read_file(path: str) -> str:
    target = _safe_resolve(path)
    if not target.exists() or not target.is_file():
        return f"找不到文件: {path}"
    text = target.read_text(encoding="utf-8", errors="replace")
    if len(text) > 4000:
        return text[:4000] + "\n...(内容较长已截断)"
    return text


def _tool_write_file(path: str, content: str) -> str:
    target = _safe_resolve(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return f"已成功写入 {path}（共 {len(content)} 字符）"


def _tool_run_command(command: str) -> str:
    cmd = (command or "").strip()
    if not cmd:
        return "命令为空"
    for pat in _BLOCKED_PATTERNS:
        if re.search(pat, cmd, re.IGNORECASE):
            return "该命令涉及系统高危操作或敏感密钥文件，已被安全护栏拦截。"

    ws = _ensure_workspace()
    try:
        proc = subprocess.run(
            ['/usr/bin/setpriv','--no-new-privs','--reuid=65534','--regid=65534',
             '--clear-groups','--landlock-access','fs',
             '--landlock-rule','path-beneath:read-file,read-dir,execute:/usr',
             '--landlock-rule','path-beneath:read-file,read-dir:'+str(ws),
             '/usr/bin/prlimit','--as=268435456','--cpu=15','--nproc=24',
             '/bin/sh','-c',cmd],
            shell=False,
            env={'PATH':'/usr/local/bin:/usr/bin:/bin','LANG':'C.UTF-8','PYTHONDONTWRITEBYTECODE':'1'},
            cwd=str(ws),
            capture_output=True,
            text=True,
            timeout=20,
        )
        out = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
        out = out.strip() or "(命令执行完成，无输出)"
        if len(out) > 3000:
            out = out[:3000] + "\n...(输出较长已截断)"
        return f"[exit={proc.returncode}]\n{out}"
    except subprocess.TimeoutExpired:
        return "命令执行超过 20 秒已自动中止。"
    except Exception as exc:
        return f"执行失败: {exc}"


async def _tool_fetch_web_page(url: str) -> str:
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return "只支持 http:// 或 https:// 开头的公开网址"
    # Block access to loopback / local metadata endpoints
    if any(b in u.lower() for b in ("127.0.0.1", "localhost", "169.254.169.254", "0.0.0.0")):
        return "出于安全考虑，不能访问本机或内网地址。"
    try:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DigitalFriend/0.3"}
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            resp = await client.get(u, headers=headers)
            resp.raise_for_status()
            html = resp.text
        # Strip scripts/styles/tags into clean readable text
        cleaned = re.sub(r"<(script|style|noscript)[^>]*>[\s\S]*?</\1>", " ", html, flags=re.IGNORECASE)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:3500] or "(页面没有可读取的文字内容)"
    except Exception as exc:
        return f"读取网页失败: {exc}"


async def _tool_wechat_see(grid: bool = True, focus: bool = True) -> Dict[str, Any]:
    if focus:
        status = await get_wechat_status()
        if len(status.get("windows",[])) == 1 and not status.get("login_window_likely"):
            await focus_wechat()
    shot = await get_wechat_screenshot(grid=grid)
    if not shot.get("ok"):
        return {"text": f"获取微信画面失败: {shot.get('error', '未知错误')}", "image_b64": None}
    ui = await get_wechat_ui_tree()
    ui_txt = format_ui_tree_summary(ui.get("elements") or [])
    wins = shot.get("windows") or []
    win_desc = ", ".join(f"{w.get('title')}[{w['geom'].get('WIDTH')}x{w['geom'].get('HEIGHT')}]" for w in wins)
    text = f"已截取微信实时画面 ({shot.get('width', 1280)}x{shot.get('height', 800)})。可见窗口: {win_desc or '无'}"
    if ui_txt:
        text += f"\n[UI无障碍控件参考]\n{ui_txt}"
    return {"text": text, "image_b64": shot.get("image_b64")}


async def execute_tool_with_media(name: str, args_raw: str) -> Dict[str, Any]:
    try:
        args = json.loads(args_raw) if isinstance(args_raw, str) and args_raw.strip() else (args_raw if isinstance(args_raw, dict) else {})
    except Exception:
        args = {}

    summary = f"{name}({str(args)[:80]})"
    try:
        if name == "get_system_info":
            return {"text": _tool_get_system_info()}
        if name == "list_files":
            return {"text": _tool_list_files(args.get("path", "."))}
        if name == "read_file":
            return {"text": _tool_read_file(args.get("path", ""))}
        if name == "write_file":
            return {"text": _tool_write_file(args.get("path", ""), args.get("content", ""))}
        if name == "run_command":
            res = await asyncio.to_thread(_tool_run_command, args.get("command", ""))
            log_activity("使用云端工具", summary)
            return {"text": res}
        if name == "fetch_web_page":
            res = await _tool_fetch_web_page(args.get("url", ""))
            log_activity("使用云端工具", summary)
            return {"text": res}

        # WeChat Desktop & Social Memory tools
        if name == "wechat_panel":
            from core.wechat_skills import panel
            reply = await panel(args["kind"],int(args.get("x",0)),int(args.get("y",0)))
            return {"text":reply,"needs_screenshot":True}
        if name == "wechat_media":
            videos = {".mp4",".mov",".m4v",".webm"}
            formats = videos | {".jpg",".jpeg",".png",".webp"}
            root = WORKSPACE_DIR.resolve()
            if not args.get("path"):
                options = [str(f.relative_to(root)) for f in root.rglob("*") if f.is_file()
                           and f.suffix.lower() in formats and root in f.resolve().parents][:40]
                return {"text":json.dumps(options, ensure_ascii=False)}
            path = _safe_resolve(args["path"])
            if not path.is_file() or path.suffix.lower() not in formats:
                return {"text":"文件不存在或格式不支持"}
            rel = path.relative_to(root).as_posix()
            if path.suffix.lower() in videos:
                if args.get("file_dialog_visible") is not True or any(ord(c)<32 for c in rel):
                    return {"text":"请先确认文件选择框已打开"}
                from core.wechat_share import window
                if not await window("选择文件"):
                    return {"text":"没有文件选择器，停止输入"}
                res = await type_text("/shared_workspace/"+rel, enter=False)
            else:
                res = await paste_image(workspace_path=rel)
            return {"text":json.dumps(res,ensure_ascii=False)+" 画面待核对，未自动发送","needs_screenshot":True}
        if name == "wechat_see":
            return await _tool_wechat_see(grid=bool(args.get("grid", True)), focus=bool(args.get("focus", True)))
        if name == "wechat_click":
            res = await click_screen(args.get("x", 0), args.get("y", 0), args.get("button", "left"), args.get("clicks", 1))
            return {"text": json.dumps(res, ensure_ascii=False), "needs_screenshot": True}
        if name == "wechat_type":
            res = await type_text(args.get("text", ""), enter=bool(args.get("enter", False)), clear_first=bool(args.get("clear_first", False)))
            return {"text": json.dumps(res, ensure_ascii=False), "needs_screenshot": True}
        if name == "wechat_hotkey":
            res = await press_hotkey(args.get("keys", ""))
            return {"text": json.dumps(res, ensure_ascii=False), "needs_screenshot": True}
        if name == "wechat_scroll":
            res = await scroll_screen(args.get("x", 640), args.get("y", 400), args.get("direction", "down"), args.get("steps", 5))
            return {"text": json.dumps(res, ensure_ascii=False), "needs_screenshot": True}
        if name == "wechat_drag":
            res = await drag_screen(args.get("x1", 0), args.get("y1", 0), args.get("x2", 0), args.get("y2", 0))
            return {"text": json.dumps(res, ensure_ascii=False), "needs_screenshot": True}
        if name == "wechat_paste_image":
            res = await paste_image(workspace_path=args.get("workspace_path", ""))
            return {"text": json.dumps(res, ensure_ascii=False), "needs_screenshot": True}
        if name == "wechat_request_human_help":
            res = await trigger_wechat_human_help(
                reason=args.get("reason", "微信需要人工协助"),
                kind=args.get("kind", "wechat_login"),
                force_notify=True,
            )
            return {"text": json.dumps(res, ensure_ascii=False)}
        if name == "wechat_record_social":
            pname = (args.get("peer_name") or "").strip()
            is_grp = bool(args.get("is_group", False))
            cfg = load_config()
            owner_name = (cfg.get("wechat_desktop") or {}).get("owner_wechat_name") or cfg.get("user_name") or ""
            is_owner = (not is_grp) and owner_name and (pname == owner_name)
            pkey = "owner" if is_owner else (f"wx_group:{pname}" if is_grp else f"wx:{pname}")
            contact = upsert_contact(
                display_name=pname,
                peer_key=pkey,
                is_group=is_grp,
                relationship=args.get("relationship", ""),
                notes=args.get("notes", ""),
                increment_msg=True,
            )
            msum = (args.get("memory_summary") or "").strip()
            if msum:
                prefix = f"[微信群:{pname}] " if is_grp else (f"[微信:{pname}] " if not is_owner else "[微信私聊] ")
                add_memory(
                    content=prefix + msum,
                    category="chat",
                    importance=int(args.get("importance", 6)),
                    emotion_intensity=0.45,
                    emotion_label="微信互动",
                    peer_key=pkey,
                    channel="wechat",
                )
            log_activity("微信社交记录", f"与 {pname} 互动：{msum[:45]}")
            return {"text": f"已更新联系人档案与共享记忆: {contact['display_name']} ({contact['relationship']})"}
        if name == "wechat_log_moment":
            act = args.get("action", "browse")
            content = args.get("content", "")
            author = args.get("author", "")
            ctext = args.get("comment_text", "")
            log_moment(act, content, author=author, comment_text=ctext)
            add_memory(
                content=f"[朋友圈:{act}] {author + ': ' if author else ''}{content[:90]}" + (f" (评论:{ctext})" if ctext else ""),
                category="personal" if act == "post" else "chat",
                importance=7 if act == "post" else 5,
                emotion_intensity=0.55 if act == "post" else 0.35,
                emotion_label="分享生活" if act == "post" else "朋友圈互动",
                channel="moments",
            )
            log_activity("微信朋友圈", f"{act}: {content[:40]}")
            return {"text": f"已记录朋友圈动态 ({act}) 到共享记忆库。"}

        return {"text": f"未知工具: {name}"}
    except Exception as exc:
        log_activity("工具执行异常", f"{summary} -> {exc}")
        return {"text": f"工具执行出错: {exc}"}


async def execute_tool(name: str, args_raw: str) -> str:
    res = await execute_tool_with_media(name, args_raw)
    return res.get("text", "")
