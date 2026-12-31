import base64
import hashlib
import io
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Query, Response
from pydantic import BaseModel
from PIL import Image, ImageDraw, ImageFont

DISPLAY = os.environ.get("DISPLAY", ":99")
SCREEN_W = 1280
SCREEN_H = 800
SHARED_WS = Path("/shared_workspace")

app = FastAPI(title="WeChat Desktop Control Daemon")


def _env() -> Dict[str, str]:
    env = dict(os.environ)
    env["DISPLAY"] = DISPLAY
    env.setdefault("QT_ACCESSIBILITY", "1")
    env.setdefault("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "1")
    return env


def _run(cmd: List[str], input_bytes: Optional[bytes] = None, timeout: float = 10.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        env=_env(),
        input=input_bytes,
        capture_output=True,
        timeout=timeout,
    )


def _is_wechat_running() -> bool:
    p = _run(["pgrep", "-f", "/opt/wechat/wechat"])
    return p.returncode == 0 and bool(p.stdout.strip())


def _list_wechat_windows() -> List[Dict[str, Any]]:
    wins = []
    p = _run(["xdotool", "search", "--onlyvisible", "--class", "wechat"])
    if p.returncode != 0 or not p.stdout.strip():
        p = _run(["xdotool", "search", "--onlyvisible", "--name", "微信|WeChat|wechat"])
    if p.returncode != 0:
        return wins
    for wid in p.stdout.decode(errors="ignore").splitlines():
        wid = wid.strip()
        if not wid:
            continue
        t = _run(["xdotool", "getwindowname", wid]).stdout.decode(errors="ignore").strip()
        g = _run(["xdotool", "getwindowgeometry", "--shell", wid]).stdout.decode(errors="ignore")
        geom = {}
        for line in g.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                try:
                    geom[k.strip()] = int(v.strip())
                except ValueError:
                    pass
        if geom.get("WIDTH", 0) > 80 and geom.get("HEIGHT", 0) > 80:
            wins.append({"id": wid, "title": t, "geom": geom})
    return wins


def _capture_pil() -> Image.Image:
    with tempfile.TemporaryDirectory(prefix="wxcap-") as tmp:
        path = str(Path(tmp) / "screen.png")
        _run(["scrot", "-o", path], timeout=8.0).check_returncode()
        with Image.open(path) as im:
            return im.convert("RGB")


def _draw_coordinate_grid(img: Image.Image, step: int = 100) -> Image.Image:
    out = img.copy()
    draw = ImageDraw.Draw(out)
    w, h = out.size
    for x in range(step, w, step):
        draw.line([(x, 0), (x, h)], fill=(255, 80, 80), width=1)
        draw.rectangle([(x + 2, 2), (x + 34, 15)], fill=(20, 20, 20))
        draw.text((x + 4, 3), str(x), fill=(255, 220, 100))
    for y in range(step, h, step):
        draw.line([(0, y), (w, y)], fill=(80, 180, 255), width=1)
        draw.rectangle([(2, y + 2), (34, y + 15)], fill=(20, 20, 20))
        draw.text((4, y + 3), str(y), fill=(150, 230, 255))
    return out


def _detect_visual_signals(img: Image.Image) -> Dict[str, Any]:
    """
    Zero-cost pixel heuristics:
    - screen_hash: detects screen change
    - red_badge_count: counts red unread indicator pixels in left sidebar/chat list (x: 0..380)
    - qr_login_likely: checks whether only a small login window is visible
    """
    small = img.resize((320, 200))
    screen_hash = hashlib.md5(small.tobytes()).hexdigest()[:12]

    # Sample left chat list + sidebar for WeChat red unread badge (#fa5151 / R>220, G<100, B<100)
    crop = img.crop((0, 0, min(400, img.width), img.height))
    px = crop.getdata()
    red_pixels = 0
    for r, g, b in px:
        if r >= 210 and g <= 100 and b <= 100 and (r - g) >= 125:
            red_pixels += 1

    wins = _list_wechat_windows()
    max_w = max((w["geom"].get("WIDTH", 0) for w in wins), default=0)
    max_h = max((w["geom"].get("HEIGHT", 0) for w in wins), default=0)
    login_likely = (0 < max_w <= 480 and 0 < max_h <= 620) or any(
        any(k in w["title"] for k in ("登录", "Login", "WeChat", "微信")) and w["geom"].get("WIDTH", 0) <= 460
        for w in wins
    )

    return {
        "screen_hash": screen_hash,
        "red_badge_pixels": red_pixels,
        "has_unread_badge": red_pixels >= 2,
        "windows": wins,
        "login_window_likely": login_likely,
        "max_window_size": [max_w, max_h],
    }


def _collect_atspi_elements(max_items: int = 120) -> List[Dict[str, Any]]:
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi

        desktop = Atspi.get_desktop(0)
        items: List[Dict[str, Any]] = []

        def walk(node, depth: int = 0) -> None:
            if len(items) >= max_items or depth > 14 or node is None:
                return
            try:
                role = node.get_role_name() or ""
                name = (node.get_name() or "").strip()
                text = ""
                try:
                    ti = node.get_text_iface()
                    if ti:
                        cnt = ti.get_character_count()
                        if cnt > 0:
                            text = ti.get_text(0, min(cnt, 200)).strip()
                except Exception:
                    pass
                bbox = None
                try:
                    comp = node.get_component_iface()
                    if comp:
                        ext = comp.get_extents(Atspi.CoordType.SCREEN)
                        if ext.width > 0 and ext.height > 0:
                            bbox = [ext.x, ext.y, ext.width, ext.height]
                except Exception:
                    pass
                label = text or name
                if label or role in ("push button", "text", "entry", "list item", "menu item"):
                    if bbox:
                        items.append({
                            "role": role,
                            "label": label[:120],
                            "cx": bbox[0] + bbox[2] // 2,
                            "cy": bbox[1] + bbox[3] // 2,
                            "bbox": bbox,
                        })
                for i in range(node.get_child_count()):
                    walk(node.get_child_at_index(i), depth + 1)
            except Exception:
                return

        for idx in range(desktop.get_child_count()):
            app_node = desktop.get_child_at_index(idx)
            aname = (app_node.get_name() or "").lower() if app_node else ""
            if "wechat" in aname or "weixin" in aname or "微信" in aname:
                walk(app_node, 0)
        return items
    except Exception as exc:
        return [{"error": str(exc)}]


class ClickReq(BaseModel):
    x: int
    y: int
    button: str = "left"
    clicks: int = 1


class DragReq(BaseModel):
    x1: int
    y1: int
    x2: int
    y2: int


class ScrollReq(BaseModel):
    x: int
    y: int
    direction: str = "down"
    steps: int = 5


class TypeReq(BaseModel):
    text: str
    enter: bool = False
    clear_first: bool = False


class HotkeyReq(BaseModel):
    keys: str


class PasteImageReq(BaseModel):
    image_b64: Optional[str] = None
    workspace_path: Optional[str] = None


@app.get("/health")
def health():
    return {"ok": True, "wechat_running": _is_wechat_running()}


@app.get("/status")
def status():
    running = _is_wechat_running()
    img = _capture_pil()
    sig = _detect_visual_signals(img)
    return {
        "ok": True,
        "wechat_running": running,
        "width": img.width,
        "height": img.height,
        **sig,
    }


@app.get("/screenshot")
def screenshot(grid: int = Query(1), format: str = Query("json")):
    img = _capture_pil()
    if grid:
        img = _draw_coordinate_grid(img, step=100)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    raw = buf.getvalue()
    if format == "png":
        return Response(content=raw, media_type="image/png")
    b64 = base64.b64encode(raw).decode("ascii")
    return {
        "ok": True,
        "width": img.width,
        "height": img.height,
        "image_b64": b64,
        "windows": _list_wechat_windows(),
    }


@app.get("/ui_tree")
def ui_tree():
    return {"ok": True, "elements": _collect_atspi_elements()}


@app.post("/focus_wechat")
def focus_wechat():
    if not _is_wechat_running():
        subprocess.Popen(["/opt/wechat/wechat", "--no-sandbox", "--disable-gpu"], env=_env(), stdout=open("/tmp/wechat.log", "a"), stderr=subprocess.STDOUT)
        time.sleep(3.5)
    wins = _list_wechat_windows()
    for w in wins:
        _run(["xdotool", "windowactivate", "--sync", w["id"]])
        # Keep main chat window nicely filling screen without hiding login dialog
        if w["geom"].get("WIDTH", 0) >= 600:
            _run(["xdotool", "windowmove", w["id"], "0", "0"])
            _run(["xdotool", "windowsize", w["id"], str(SCREEN_W), str(SCREEN_H)])
    return {"ok": True, "windows": _list_wechat_windows()}


@app.post("/launch")
def launch():
    if not _is_wechat_running():
        subprocess.Popen(["/opt/wechat/wechat", "--no-sandbox", "--disable-gpu"], env=_env(), stdout=open("/tmp/wechat.log", "a"), stderr=subprocess.STDOUT)
        time.sleep(3.5)
    return {"ok": True, "wechat_running": _is_wechat_running(), "windows": _list_wechat_windows()}


# Repeated moves to the same pixel never signal motion to xdotool --sync.
@app.post("/click")
def click(req: ClickReq):
    btn_map = {"left": "1", "middle": "2", "right": "3"}
    btn = btn_map.get(req.button.lower(), "1")
    x = max(0, min(SCREEN_W - 1, int(req.x)))
    y = max(0, min(SCREEN_H - 1, int(req.y)))
    _run(["xdotool", "mousemove", str(x), str(y)])
    if req.clicks >= 2:
        _run(["xdotool", "click", "--repeat", str(req.clicks), "--delay", "80", btn])
    else:
        _run(["xdotool", "click", btn])
    time.sleep(0.25)
    return {"ok": True, "x": x, "y": y, "button": req.button, "clicks": req.clicks}


@app.post("/drag")
def drag(req: DragReq):
    _run([
        "xdotool", "mousemove", str(req.x1), str(req.y1),
        "mousedown", "1",
        "mousemove", str(req.x2), str(req.y2),
        "mouseup", "1",
    ])
    time.sleep(0.25)
    return {"ok": True}


@app.post("/scroll")
def scroll(req: ScrollReq):
    btn = "5" if req.direction.lower() == "down" else "4"
    steps = max(1, min(30, int(req.steps)))
    _run(["xdotool", "mousemove", str(req.x), str(req.y)])
    _run(["xdotool", "click", "--repeat", str(steps), "--delay", "45", btn])
    time.sleep(0.25)
    return {"ok": True, "direction": req.direction, "steps": steps}


@app.post("/type")
def type_text(req: TypeReq):
    if req.clear_first:
        _run(["xdotool", "key", "ctrl+a", "BackSpace"])
        time.sleep(0.1)
    # Put UTF-8 text into X11 clipboard (must detach stdout/stderr so xclip doesn't hang capture_output!)
    subprocess.run(
        ["xclip", "-selection", "clipboard", "-i"],
        env=_env(),
        input=req.text.encode("utf-8"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5.0,
    )
    time.sleep(0.08)
    _run(["xdotool", "key", "ctrl+v"])
    time.sleep(0.12)
    if req.enter:
        _run(["xdotool", "key", "Return"])
        time.sleep(0.2)
    return {"ok": True, "length": len(req.text), "entered": req.enter}


@app.post("/hotkey")
def hotkey(req: HotkeyReq):
    keys = [k.strip() for k in req.keys.split() if k.strip()]
    if not keys:
        return {"ok": False, "error": "empty keys"}
    _run(["xdotool", "key"] + keys)
    time.sleep(0.2)
    return {"ok": True, "keys": keys}


@app.post("/paste_image")
def paste_image(req: PasteImageReq):
    raw_bytes: Optional[bytes] = None
    if req.workspace_path:
        target = (SHARED_WS / req.workspace_path.lstrip("/\\")).resolve()
        if SHARED_WS.resolve() not in target.parents and target != SHARED_WS.resolve():
            return {"ok": False, "error": "invalid workspace path"}
        if not target.is_file():
            return {"ok": False, "error": f"file not found: {req.workspace_path}"}
        raw_bytes = target.read_bytes()
    elif req.image_b64:
        b64 = req.image_b64.split(",", 1)[-1]
        raw_bytes = base64.b64decode(b64)
    else:
        return {"ok": False, "error": "need workspace_path or image_b64"}

    im = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")
    tmp_png = "/tmp/clip_paste.png"
    im.save(tmp_png, format="PNG")
    subprocess.run(
        ["xclip", "-selection", "clipboard", "-t", "image/png", "-i", tmp_png],
        env=_env(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5.0,
    )
    time.sleep(0.15)
    _run(["xdotool", "key", "ctrl+v"])
    time.sleep(0.25)
    return {"ok": True, "size": [im.width, im.height]}
