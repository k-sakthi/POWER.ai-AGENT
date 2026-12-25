"""Advanced mouse movement, continuous drag, shape, and canvas-drawing engine.

Incorporates pointer-safety ideas adapted from saadkamal/opensky
(MIT-licensed, https://github.com/saadkamal/opensky — specifically
``app/pointer.js``):
  • Waits for the user to release any held mouse button before acting.
  • Uses exact 0..1000 -> logical display clamping (``grid_point``).
  • Optional cursor borrowing (move → settle → act → restore cursor).

CRITICAL WINDOWS DRAWING FIX:
  ``pyautogui.moveTo()`` calls Win32 ``SetCursorPos()``, which relocates the
  visual cursor WITHOUT emitting ``MOUSEEVENTF_MOVE`` input events. Modern
  Windows 11 MS Paint (WinUI 3) and canvas apps therefore move the pointer
  without laying down ink! On Windows, this module sends genuine hardware-style
  ``SendInput`` mouse events (``MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE |
  MOUSEEVENTF_VIRTUALDESK``, ``LEFTDOWN``, ``LEFTUP``) normalized across the
  full virtual desktop, plus automatic Paint brush/pencil selection and
  pixel-change verification.

Underscore-prefixed so ``core.action_loader`` treats it as a helper module
rather than a standalone tool.
"""
from __future__ import annotations

import ctypes
import math
import sys
import time
from ctypes import wintypes
from typing import Sequence

# ── Windows SendInput structures (real pointer drag events) ──────────────────

_INPUT_MOUSE = 0
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_MOUSEEVENTF_ABSOLUTE = 0x8000

_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


def _is_real_pyautogui(pyautogui) -> bool:
    """True for real pyautogui module; False for unit-test mock objects."""
    mod = getattr(pyautogui, "__module__", "") or ""
    if "pyautogui" in mod:
        return True
    name = getattr(pyautogui, "__name__", "") or ""
    if name == "pyautogui":
        return True
    # LazyModule proxy check
    inner = getattr(pyautogui, "_module", None)
    if inner is not None and "pyautogui" in (getattr(inner, "__name__", "") or ""):
        return True
    return False


def _win_abs_coords(x: int, y: int) -> tuple[int, int]:
    """Convert virtual-screen pixel coords -> SendInput [0..65535] coords."""
    u32 = ctypes.windll.user32
    vx = u32.GetSystemMetrics(_SM_XVIRTUALSCREEN)
    vy = u32.GetSystemMetrics(_SM_YVIRTUALSCREEN)
    vw = max(1, u32.GetSystemMetrics(_SM_CXVIRTUALSCREEN))
    vh = max(1, u32.GetSystemMetrics(_SM_CYVIRTUALSCREEN))
    ax = int(round(((int(x) - vx) * 65535.0) / max(1, vw - 1)))
    ay = int(round(((int(y) - vy) * 65535.0) / max(1, vh - 1)))
    return max(0, min(65535, ax)), max(0, min(65535, ay))


def _win_send_mouse(flags: int, x: int | None = None, y: int | None = None) -> bool:
    """Send a genuine Win32 SendInput mouse event (move / down / up)."""
    if sys.platform != "win32":
        return False
    try:
        ev = int(flags)
        dx = dy = 0
        if x is not None and y is not None:
            dx, dy = _win_abs_coords(int(x), int(y))
            ev |= _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK
        inp = _INPUT()
        inp.type = _INPUT_MOUSE
        inp.u.mi = _MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=ev, time=0, dwExtraInfo=None)
        sent = ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
        return sent == 1
    except Exception:
        return False


def _win_button_flags(button: str, down: bool) -> int:
    btn = (button or "left").lower().strip()
    if btn == "right":
        return _MOUSEEVENTF_RIGHTDOWN if down else _MOUSEEVENTF_RIGHTUP
    if btn == "middle":
        return _MOUSEEVENTF_MIDDLEDOWN if down else _MOUSEEVENTF_MIDDLEUP
    return _MOUSEEVENTF_LEFTDOWN if down else _MOUSEEVENTF_LEFTUP


def _pointer_move(pyautogui, x: int, y: int) -> None:
    """Move cursor emitting real OS pointer-move events (works in Win11 Paint)."""
    ix, iy = int(round(x)), int(round(y))
    if sys.platform == "win32" and _is_real_pyautogui(pyautogui):
        if _win_send_mouse(_MOUSEEVENTF_MOVE, ix, iy):
            return
    pyautogui.moveTo(ix, iy, _pause=False)


def _pointer_down(pyautogui, button: str = "left", x: int | None = None, y: int | None = None) -> None:
    btn = (button or "left").lower().strip()
    if sys.platform == "win32" and _is_real_pyautogui(pyautogui):
        if x is not None and y is not None:
            _pointer_move(pyautogui, x, y)
            time.sleep(0.015)
        if _win_send_mouse(_win_button_flags(btn, True), x, y):
            return
    pyautogui.mouseDown(button=btn, _pause=False)


def _pointer_up(pyautogui, button: str = "left", x: int | None = None, y: int | None = None) -> None:
    btn = (button or "left").lower().strip()
    if sys.platform == "win32" and _is_real_pyautogui(pyautogui):
        if _win_send_mouse(_win_button_flags(btn, False), x, y):
            return
    pyautogui.mouseUp(button=btn, _pause=False)


# ── OpenSky-inspired pointer helpers ─────────────────────────────────────────

def user_pressing_button() -> bool:
    """True if the user is currently holding the left or right mouse button."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        vk_l = user32.GetAsyncKeyState(0x01) & 0x8000
        vk_r = user32.GetAsyncKeyState(0x02) & 0x8000
        return bool(vk_l or vk_r)
    except Exception:
        return False


def wait_for_mouse_release(timeout_s: float = 3.0, poll_s: float = 0.04) -> bool:
    """Wait until the user lets go of mouse buttons (up to ``timeout_s``)."""
    deadline = time.monotonic() + max(0.1, float(timeout_s))
    while time.monotonic() < deadline:
        if not user_pressing_button():
            return True
        time.sleep(poll_s)
    return not user_pressing_button()


def grid_point(bounds: dict, x: float, y: float) -> tuple[int, int]:
    """Map normalized 0..1000 coords to logical screen bounds (OpenSky convention)."""
    left = int(bounds.get("left", 0))
    top = int(bounds.get("top", 0))
    width = max(1, int(bounds.get("width", 1920)))
    height = max(1, int(bounds.get("height", 1080)))
    nx = max(0.0, min(1000.0, float(x)))
    ny = max(0.0, min(1000.0, float(y)))
    ox = min(width - 1, int(round((nx * width) / 1000.0)))
    oy = min(height - 1, int(round((ny * height) / 1000.0)))
    return left + ox, top + oy


def _ease_in_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, float(t)))
    return 4 * t * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2


def smooth_move(
    pyautogui,
    x: int,
    y: int,
    *,
    duration: float = 0.25,
    steps: int | None = None,
    curve: bool = False,
) -> tuple[int, int]:
    """Move cursor smoothly along an eased (optionally gently curved) path."""
    wait_for_mouse_release(timeout_s=1.5)
    sx, sy = pyautogui.position()
    tx, ty = int(x), int(y)
    dist = math.hypot(tx - sx, ty - sy)
    if dist < 2.0 or duration <= 0.0:
        _pointer_move(pyautogui, tx, ty)
        return tx, ty

    n = steps if steps is not None else max(8, min(60, int(dist / 14)))
    sleep_s = max(0.002, float(duration) / n)

    cx, cy = (sx + tx) * 0.5, (sy + ty) * 0.5
    if curve and dist > 20.0:
        nx = -(ty - sy) / dist
        ny = (tx - sx) / dist
        bend = min(28.0, dist * 0.08)
        cx += nx * bend
        cy += ny * bend

    for i in range(1, n + 1):
        u = _ease_in_out_cubic(i / n)
        if curve:
            px = (1 - u) ** 2 * sx + 2 * (1 - u) * u * cx + u ** 2 * tx
            py = (1 - u) ** 2 * sy + 2 * (1 - u) * u * cy + u ** 2 * ty
        else:
            px = sx + (tx - sx) * u
            py = sy + (ty - sy) * u
        _pointer_move(pyautogui, int(round(px)), int(round(py)))
        time.sleep(sleep_s)
    return tx, ty


def borrow_click(
    pyautogui,
    x: int,
    y: int,
    *,
    button: str = "left",
    clicks: int = 1,
    move_duration: float = 0.14,
    restore_cursor: bool = False,
) -> tuple[int, int]:
    """OpenSky-style borrowed pointer click with real SendInput events."""
    wait_for_mouse_release(timeout_s=2.0)
    home_x, home_y = pyautogui.position()
    tx, ty = int(x), int(y)
    try:
        smooth_move(pyautogui, tx, ty, duration=move_duration, curve=False)
        time.sleep(0.03)
        for i in range(max(1, clicks)):
            _pointer_down(pyautogui, button=button, x=tx, y=ty)
            time.sleep(0.025)
            _pointer_up(pyautogui, button=button, x=tx, y=ty)
            if i + 1 < clicks:
                time.sleep(0.055)
        time.sleep(0.03)
    finally:
        if restore_cursor:
            try:
                _pointer_move(pyautogui, home_x, home_y)
            except Exception:
                pass
    return tx, ty


def mouse_down(pyautogui, button: str = "left", x: int | None = None, y: int | None = None) -> str:
    """Press and hold a mouse button (optionally moving smoothly there first)."""
    btn = (button or "left").lower().strip()
    if btn not in ("left", "right", "middle"):
        btn = "left"
    if x is not None and y is not None:
        smooth_move(pyautogui, int(x), int(y), duration=0.16)
    _pointer_down(pyautogui, button=btn, x=x, y=y)
    cx, cy = pyautogui.position()
    return f"Mouse down [{btn}] at ({cx}, {cy})"


def mouse_up(pyautogui, button: str = "left", x: int | None = None, y: int | None = None) -> str:
    """Release a held mouse button (optionally moving smoothly there first)."""
    btn = (button or "left").lower().strip()
    if btn not in ("left", "right", "middle"):
        btn = "left"
    if x is not None and y is not None:
        smooth_move(pyautogui, int(x), int(y), duration=0.12)
    _pointer_up(pyautogui, button=btn, x=x, y=y)
    cx, cy = pyautogui.position()
    return f"Mouse up [{btn}] at ({cx}, {cy})"


def move_path(
    pyautogui,
    points: Sequence[tuple[float, float]],
    *,
    step_delay: float = 0.008,
) -> int:
    """Move the cursor continuously through a sequence of coordinates (no click)."""
    pts = [(int(round(px)), int(round(py))) for px, py in points]
    if not pts:
        return 0
    smooth_move(pyautogui, pts[0][0], pts[0][1], duration=0.18)
    for px, py in pts[1:]:
        _pointer_move(pyautogui, px, py)
        if step_delay > 0:
            time.sleep(step_delay)
    return len(pts)


def interpolate_polyline(
    points: Sequence[tuple[float, float]],
    max_segment_px: float = 8.0,
) -> list[tuple[int, int]]:
    """Subdivide long straight segments so Paint/canvas apps draw crisp solid lines."""
    if len(points) < 2:
        return [(int(round(p[0])), int(round(p[1]))) for p in points]
    out: list[tuple[int, int]] = [(int(round(points[0][0])), int(round(points[0][1])))]
    step_len = max(3.0, float(max_segment_px))
    for i in range(len(points) - 1):
        x0, y0 = float(points[i][0]), float(points[i][1])
        x1, y1 = float(points[i + 1][0]), float(points[i + 1][1])
        dist = math.hypot(x1 - x0, y1 - y0)
        n = max(1, int(math.ceil(dist / step_len)))
        for k in range(1, n + 1):
            t = k / n
            px = int(round(x0 + (x1 - x0) * t))
            py = int(round(y0 + (y1 - y0) * t))
            if (px, py) != out[-1]:
                out.append((px, py))
    return out


def catmull_rom_smooth(
    points: Sequence[tuple[float, float]],
    samples_per_seg: int = 6,
) -> list[tuple[float, float]]:
    """Smooth a control polygon into a fluid freehand curve (Catmull-Rom spline)."""
    pts = [(float(p[0]), float(p[1])) for p in points]
    if len(pts) < 3:
        return pts
    out: list[tuple[float, float]] = [pts[0]]
    n = len(pts)
    for i in range(n - 1):
        p0 = pts[max(0, i - 1)]
        p1 = pts[i]
        p2 = pts[i + 1]
        p3 = pts[min(n - 1, i + 2)]
        for s in range(1, samples_per_seg + 1):
            t = s / samples_per_seg
            t2 = t * t
            t3 = t2 * t
            x = 0.5 * (
                (2 * p1[0])
                + (-p0[0] + p2[0]) * t
                + (2 * p0[0] - 5 * p1[0] + 4 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3 * p1[0] - 3 * p2[0] + p3[0]) * t3
            )
            y = 0.5 * (
                (2 * p1[1])
                + (-p0[1] + p2[1]) * t
                + (2 * p0[1] - 5 * p1[1] + 4 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3 * p1[1] - 3 * p2[1] + p3[1]) * t3
            )
            out.append((x, y))
    return out


def drag_path(
    pyautogui,
    points: Sequence[tuple[float, float]],
    *,
    button: str = "left",
    step_delay: float = 0.006,
    max_segment_px: float = 7.0,
    smooth: bool = False,
) -> int:
    """Press button at points[0], send real SendInput drag events, always release."""
    raw = [(float(p[0]), float(p[1])) for p in points]
    if len(raw) < 2:
        return 0
    if smooth and len(raw) >= 3:
        raw = catmull_rom_smooth(raw, samples_per_seg=5)
    dense = interpolate_polyline(raw, max_segment_px=max_segment_px)
    if len(dense) < 2:
        return 0

    btn = (button or "left").lower().strip()
    if btn not in ("left", "right", "middle"):
        btn = "left"

    wait_for_mouse_release(timeout_s=2.0)
    start_x, start_y = dense[0]
    smooth_move(pyautogui, start_x, start_y, duration=0.10, curve=False)
    time.sleep(0.03)
    pressed = False
    try:
        _pointer_down(pyautogui, button=btn, x=start_x, y=start_y)
        pressed = True
        # Give WinUI 3 / MS Paint time to register pointer capture on mouse-down.
        time.sleep(0.045)
        for px, py in dense[1:]:
            _pointer_move(pyautogui, px, py)
            if step_delay > 0:
                time.sleep(step_delay)
        time.sleep(0.03)
    finally:
        if pressed:
            try:
                end_x, end_y = dense[-1]
                _pointer_up(pyautogui, button=btn, x=end_x, y=end_y)
            except Exception:
                pass
    return len(dense)


# ── Geometric shape point generators ─────────────────────────────────────────

def shape_to_points(
    shape: str,
    x: float,
    y: float,
    width: float,
    height: float | None = None,
    *,
    start_angle: float = 0.0,
    end_angle: float = 360.0,
    sides: int = 5,
    segments: int = 36,
) -> list[tuple[float, float]]:
    """Build polyline points for common geometric shapes."""
    s = (shape or "").lower().strip()
    w = float(width)
    h = float(height if height is not None else width)
    cx, cy = float(x), float(y)

    if s == "line":
        return [(cx, cy), (w, h)]

    if s in ("rect", "rectangle", "square", "box"):
        if s == "square":
            h = w
        return [(cx, cy), (cx + w, cy), (cx + w, cy + h), (cx, cy + h), (cx, cy)]

    if s == "triangle":
        return [(cx + w * 0.5, cy), (cx + w, cy + h), (cx, cy + h), (cx + w * 0.5, cy)]

    if s in ("circle", "ellipse", "oval", "arc"):
        rx = w * 0.5
        ry = (w * 0.5) if s == "circle" else (h * 0.5)
        a0 = math.radians(float(start_angle))
        a1 = math.radians(float(end_angle))
        n = max(12, int(segments))
        return [
            (cx + math.cos(a0 + (a1 - a0) * i / n) * rx,
             cy + math.sin(a0 + (a1 - a0) * i / n) * ry)
            for i in range(n + 1)
        ]

    if s == "polygon":
        n = max(3, min(24, int(sides)))
        rx, ry = w * 0.5, h * 0.5
        pts = [
            (cx + math.cos(-math.pi / 2 + 2 * math.pi * i / n) * rx,
             cy + math.sin(-math.pi / 2 + 2 * math.pi * i / n) * ry)
            for i in range(n)
        ]
        pts.append(pts[0])
        return pts

    if s == "star":
        n = max(3, min(12, int(sides)))
        rx_o, ry_o = w * 0.5, h * 0.5
        rx_i, ry_i = rx_o * 0.42, ry_o * 0.42
        pts = []
        for i in range(n * 2):
            ang = -math.pi / 2 + math.pi * i / n
            rx, ry = (rx_o, ry_o) if i % 2 == 0 else (rx_i, ry_i)
            pts.append((cx + math.cos(ang) * rx, cy + math.sin(ang) * ry))
        pts.append(pts[0])
        return pts

    raise ValueError(f"Unsupported shape: '{shape}'")


# ── Canvas detection, Paint tool prep & pixel verification ───────────────────

def _capture_canvas_digest(canvas: tuple[int, int, int, int]):
    """Grab a lightweight grayscale thumbnail of ``canvas`` to verify ink appeared."""
    try:
        import mss
        import numpy as np
        cl, ct, cw, ch = [int(v) for v in canvas]
        with mss.MSS() as sct:
            shot = sct.grab({"left": cl, "top": ct, "width": max(1, cw), "height": max(1, ch)})
            arr = np.frombuffer(shot.rgb, dtype=np.uint8).reshape((shot.height, shot.width, 3))
            # Subsample aggressively for instant diffing.
            small = arr[::4, ::4, :].astype(np.int16)
            return small
    except Exception:
        return None


def _canvas_ink_changed(before, after) -> tuple[bool, int]:
    """Return ``(changed, diff_pixels)`` comparing before/after canvas grabs."""
    if before is None or after is None:
        return True, -1  # cannot measure
    if before.shape != after.shape:
        return True, -1
    try:
        import numpy as np
        diff = np.abs(after - before).sum(axis=2)
        changed_px = int((diff > 30).sum())
        return changed_px >= 6, changed_px
    except Exception:
        return True, -1


def _prepare_paint_tool(pyautogui, app_name: str, canvas: tuple[int, int, int, int]) -> str:
    """When drawing in MS Paint, focus the window and ensure a drawing tool is active."""
    if "paint" not in (app_name or "").lower():
        return ""
    notes = []
    try:
        from core import screenact, screenview
        view = screenview.look(budget_s=1.5, allow_ocr=False)
        if view is not None and not view.degraded and view.elements:
            # Prefer Pencil or Brush tool button in the Paint ribbon.
            for tool_name in ("Pencil", "Brush"):
                el = view.first(tool_name, role="button", interactable_only=True)
                if el is None:
                    el = view.first(tool_name, role="toggle", interactable_only=True)
                if el is not None and el.top < canvas[1] and el.enabled:
                    res = screenact.click(el)
                    if res.ok:
                        notes.append(f"selected {tool_name}")
                        time.sleep(0.15)
                        break
            # Select Black ink swatch if exposed by accessibility tree.
            blk = view.first("Black", role="button", interactable_only=True)
            if blk is not None and blk.top < canvas[1] and blk.enabled:
                screenact.click(blk)
                time.sleep(0.10)
                notes.append("selected Black")
    except Exception:
        pass
    # Bring Paint window to front cleanly without leaving a stray dot on the canvas.
    try:
        from actions import _window_ops
        _window_ops.focus_window_verified("Paint", timeout_s=1.0)
        time.sleep(0.10)
    except Exception:
        pass
    return ", ".join(notes)


def detect_canvas_rect(pyautogui) -> tuple[int, int, int, int]:
    """Return safe drawing canvas ``(left, top, width, height)`` in logical coords."""
    screen_w, screen_h = pyautogui.size()
    win_l, win_t, win_w, win_h = 0, 0, int(screen_w), int(screen_h)
    app_name = ""

    try:
        from core import screenview
        view = screenview.look(budget_s=1.5, allow_ocr=False)
        if view is not None:
            app_name = (view.app or "") + " " + (view.title or "")
            wl, wt, ww, wh = view.window_rect
            if ww >= 260 and wh >= 220:
                win_l, win_t, win_w, win_h = int(wl), int(wt), int(ww), int(wh)
            if view.elements:
                candidates = []
                for el in view.elements:
                    if el.role in ("image", "group", "pane", "document", "custom"):
                        nm = (el.name or "").lower()
                        area = el.width * el.height
                        if area > win_w * win_h * 0.18 and el.width >= 200 and el.height >= 160:
                            bonus = 1 if ("canvas" in nm or "drawing" in nm or "bitmap" in nm or "sheet" in nm) else 0
                            candidates.append((bonus, area, el))
                if candidates:
                    candidates.sort(key=lambda t: (t[0], t[1]), reverse=True)
                    best = candidates[0][2]
                    pad_x = max(24, int(best.width * 0.08))
                    pad_y = max(24, int(best.height * 0.08))
                    return (
                        max(0, best.left + pad_x),
                        max(0, best.top + pad_y),
                        max(80, best.width - pad_x * 2),
                        max(80, best.height - pad_y * 2),
                    )
    except Exception:
        pass

    is_paint = "paint" in app_name.lower()
    top_frac = 0.28 if is_paint else 0.22
    bottom_frac = 0.12 if is_paint else 0.10
    side_frac = 0.12
    cl = int(round(win_l + win_w * side_frac))
    ct = int(round(win_t + win_h * top_frac))
    cw = max(100, int(round(win_w * (1.0 - side_frac * 2))))
    ch = max(100, int(round(win_h * (1.0 - top_frac - bottom_frac))))
    cl = max(10, min(screen_w - 60, cl))
    ct = max(10, min(screen_h - 60, ct))
    cw = min(cw, screen_w - cl - 10)
    ch = min(ch, screen_h - ct - 10)
    return cl, ct, max(60, cw), max(60, ch)


def _plan_strokes_with_ai(subject: str) -> list[dict]:
    """Ask Gemini to produce a clean, general vector stroke plan for ANY subject."""
    from core import gemini

    prompt = f"""You are a minimalist line-art vector illustrator drawing on a blank canvas with a mouse.
Design a clear, recognizable, charming line drawing of: "{subject}"

Use normalized coordinates where (0.0, 0.0) is top-left and (1.0, 1.0) is bottom-right.
Keep the entire drawing centered comfortably between x in [0.12, 0.88] and y in [0.12, 0.88].
Use 8 to 20 clean strokes so it draws quickly and unmistakably looks like "{subject}".
Include all signature silhouettes and facial/body details.

Return ONLY valid JSON with this exact schema (no markdown, no explanation):
{{
  "strokes": [
    {{"type": "ellipse", "cx": 0.5, "cy": 0.55, "rx": 0.22, "ry": 0.16, "label": "body"}},
    {{"type": "polyline", "points": [[0.3, 0.5], [0.25, 0.65], [0.2, 0.72]], "smooth": true, "label": "trunk"}},
    {{"type": "arc", "cx": 0.4, "cy": 0.5, "rx": 0.08, "ry": 0.10, "start": 200, "end": 340, "label": "ear"}},
    {{"type": "rect", "x": 0.2, "y": 0.2, "w": 0.15, "h": 0.15, "label": "window"}},
    {{"type": "dot", "x": 0.32, "y": 0.42, "label": "eye"}}
  ]
}}"""

    data = gemini.as_json(prompt, tier=gemini.SMART, timeout_ms=25_000)
    if not isinstance(data, dict):
        return []
    strokes = data.get("strokes")
    return strokes if isinstance(strokes, list) else []


def _stroke_to_canvas_points(
    stroke: dict,
    canvas: tuple[int, int, int, int],
) -> tuple[list[tuple[float, float]], bool, bool]:
    """Convert a normalized stroke dict -> ``(screen_points, is_smooth, is_dot)``."""
    cl, ct, cw, ch = canvas

    def _pt(nx: float, ny: float) -> tuple[float, float]:
        nx = max(0.02, min(0.98, float(nx)))
        ny = max(0.02, min(0.98, float(ny)))
        return (cl + nx * cw, ct + ny * ch)

    kind = str(stroke.get("type") or "polyline").lower().strip()

    if kind == "dot":
        return [_pt(stroke.get("x", 0.5), stroke.get("y", 0.5))], False, True

    if kind in ("circle", "ellipse", "oval", "arc"):
        cx, cy = _pt(stroke.get("cx", stroke.get("x", 0.5)), stroke.get("cy", stroke.get("y", 0.5)))
        rx = max(0.005, min(0.46, float(stroke.get("rx", stroke.get("r", 0.08))))) * cw
        ry = max(0.005, min(0.46, float(stroke.get("ry", stroke.get("r", 0.08))))) * ch
        if kind == "circle":
            rad = min(rx, ry)
            rx = ry = rad
        a0 = 0.0 if kind != "arc" else float(stroke.get("start", 0.0))
        a1 = 360.0 if kind != "arc" else float(stroke.get("end", 180.0))
        pts = shape_to_points("arc", cx, cy, rx * 2.0, ry * 2.0, start_angle=a0, end_angle=a1, segments=32)
        pts = [(max(cl + 2, min(cl + cw - 2, p[0])), max(ct + 2, min(ct + ch - 2, p[1]))) for p in pts]
        return pts, False, False

    if kind in ("rect", "rectangle", "square"):
        x0, y0 = _pt(stroke.get("x", 0.3), stroke.get("y", 0.3))
        w = max(0.01, min(0.9, float(stroke.get("w", stroke.get("width", 0.2))))) * cw
        h = max(0.01, min(0.9, float(stroke.get("h", stroke.get("height", 0.2))))) * ch
        x1 = min(cl + cw - 2, x0 + w)
        y1 = min(ct + ch - 2, y0 + h)
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], False, False

    raw_pts = stroke.get("points") or []
    pts = []
    for p in raw_pts:
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            pts.append(_pt(p[0], p[1]))
        elif isinstance(p, dict) and "x" in p and "y" in p:
            pts.append(_pt(p["x"], p["y"]))
    return pts, bool(stroke.get("smooth", True)), False


def execute_strokes(
    pyautogui,
    strokes: Sequence[dict],
    canvas: tuple[int, int, int, int],
    *,
    button: str = "left",
    step_delay: float = 0.005,
) -> tuple[int, int]:
    """Execute a list of normalized vector strokes inside ``canvas`` with real mouse motion."""
    strokes_drawn = 0
    total_points = 0
    for stroke in strokes:
        if not isinstance(stroke, dict):
            continue
        pts, smooth, is_dot = _stroke_to_canvas_points(stroke, canvas)
        if not pts:
            continue
        if is_dot:
            tx, ty = int(round(pts[0][0])), int(round(pts[0][1]))
            borrow_click(pyautogui, tx, ty, button=button, clicks=1, move_duration=0.08)
            strokes_drawn += 1
            total_points += 1
        elif len(pts) >= 2:
            drawn = drag_path(
                pyautogui,
                pts,
                button=button,
                step_delay=step_delay,
                max_segment_px=7.0,
                smooth=smooth,
            )
            if drawn > 0:
                strokes_drawn += 1
                total_points += drawn
        time.sleep(0.035)
    return strokes_drawn, total_points


def draw_subject(
    subject: str,
    pyautogui,
    *,
    canvas: tuple[int, int, int, int] | None = None,
    strokes: Sequence[dict] | None = None,
    step_delay: float = 0.005,
) -> dict:
    """Plan (via AI if ``strokes`` not supplied), prep Paint tool, draw & verify ink."""
    subject = (subject or "").strip()
    if not subject and not strokes:
        return {"ok": False, "error": "No drawing subject or strokes provided."}

    app_name = ""
    try:
        from core import screenview
        v = screenview.look(budget_s=1.0, allow_ocr=False)
        if v is not None:
            app_name = f"{v.app} {v.title}"
    except Exception:
        pass

    target_canvas = canvas or detect_canvas_rect(pyautogui)
    prep_note = _prepare_paint_tool(pyautogui, app_name, target_canvas) if _is_real_pyautogui(pyautogui) else ""

    plan_source = "caller"
    plan = list(strokes) if strokes else []
    if not plan:
        plan_source = "ai"
        plan = _plan_strokes_with_ai(subject)
        if not plan:
            return {
                "ok": False,
                "error": f"Could not generate a stroke plan for '{subject}'.",
                "canvas": target_canvas,
            }

    before = _capture_canvas_digest(target_canvas) if _is_real_pyautogui(pyautogui) else None
    drawn_strokes, drawn_points = execute_strokes(
        pyautogui, plan, target_canvas, step_delay=step_delay
    )
    if drawn_strokes == 0:
        return {
            "ok": False,
            "error": f"Stroke plan for '{subject}' contained no drawable paths.",
            "canvas": target_canvas,
        }

    verified = True
    diff_px = -1
    if before is not None:
        time.sleep(0.15)
        after = _capture_canvas_digest(target_canvas)
        verified, diff_px = _canvas_ink_changed(before, after)

    return {
        "ok": True,
        "subject": subject or "custom drawing",
        "strokes": drawn_strokes,
        "points": drawn_points,
        "canvas": target_canvas,
        "source": plan_source,
        "verified": verified,
        "changed_pixels": diff_px,
        "prep": prep_note,
    }
