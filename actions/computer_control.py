#computer_control.py
import io
import json
import platform
import re
import string
import subprocess
import sys

if platform.system() == "Windows":
    _WIN_HIDE: dict = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
    _WIN_HIDE: dict = {}
import time
import random
import threading
from pathlib import Path

from core import appidentity, outcome
from core.lazyimport import LazyModule, installed

# Thread-safe cache of the most recent screenview.View so the assistant can
# call list_elements and then click by element_id with exact coordinates.
_VIEW_LOCK = threading.Lock()
_LAST_VIEW = None

# pyautogui and pyperclip are imported on first USE, not at launch — see
# core/lazyimport.py for why and for what stays the same. The flags still mean
# "is it installed?" and still answer without importing anything.
_PYAUTOGUI = installed("pyautogui")
_PYPERCLIP = installed("pyperclip")


def _configure_pyautogui(module) -> None:
    """Settings that used to sit beside the import, run once when it happens."""
    module.FAILSAFE = True
    module.PAUSE    = 0.05


pyautogui = LazyModule("pyautogui", _configure_pyautogui)
pyperclip = LazyModule("pyperclip")

def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


_BASE         = _base_dir()
_CONFIG_PATH  = _BASE / "config" / "api_keys.json"
_MEMORY_PATH  = _BASE / "memory" / "long_term.json"

def _load_config() -> dict:
    try:
        return json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}

def _platform_os() -> str:
    return {"Windows": "windows", "Darwin": "mac", "Linux": "linux"}.get(
        platform.system(), "linux"
    )

def _get_os() -> str:
    return _load_config().get("os_system", _platform_os()).lower()


def _get_api_key() -> str:
    return _load_config().get("gemini_api_key", "")

_SAFE_SCREENSHOT_ROOTS = (
    Path.home(),
)

def _safe_screenshot_path(requested: str | None) -> Path:
    fallback = Path.home() / "Desktop" / "jarvis_screenshot.png"
    if not requested:
        return fallback
    try:
        p = Path(requested).expanduser().resolve()
        for root in _SAFE_SCREENSHOT_ROOTS:
            if p.is_relative_to(root.resolve()):
                p.parent.mkdir(parents=True, exist_ok=True)
                return p
    except Exception:
        pass
    return fallback

def _require_pyautogui():
    """Refuse early, with the sentence that says what to install.

    The import itself is the module `__getattr__`'s job; this stays exactly
    what it was — the check that turns a missing optional dependency into an
    instruction rather than a traceback.
    """
    if not _PYAUTOGUI:
        raise RuntimeError("PyAutoGUI not installed. Run: pip install pyautogui")


def _require_pyperclip() -> bool:
    """Is the clipboard usable? Returns a bool rather than raising, because
    every caller already has a hotkey fallback written for the case where it
    is not — turning that into an exception would break the path built to
    survive it."""
    return _PYPERCLIP

_FIRST_NAMES = [
    "Alex", "Jordan", "Taylor", "Morgan", "Casey", "Riley", "Drew", "Quinn",
    "Avery", "Blake", "Cameron", "Dakota", "Emerson", "Finley", "Harper",
]
_LAST_NAMES = [
    "Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller",
    "Davis", "Wilson", "Moore", "Taylor", "Anderson", "Thomas", "Jackson",
]
_DOMAINS = ["gmail.com", "yahoo.com", "outlook.com", "proton.me", "mail.com"]


def _random_data(data_type: str) -> str:
    dt = data_type.lower().strip()

    if dt == "first_name":
        return random.choice(_FIRST_NAMES)

    if dt == "last_name":
        return random.choice(_LAST_NAMES)

    if dt == "name":
        return f"{random.choice(_FIRST_NAMES)} {random.choice(_LAST_NAMES)}"

    if dt == "email":
        first = random.choice(_FIRST_NAMES).lower()
        last  = random.choice(_LAST_NAMES).lower()
        num   = random.randint(10, 999)
        return f"{first}.{last}{num}@{random.choice(_DOMAINS)}"

    if dt == "username":
        return f"{random.choice(_FIRST_NAMES).lower()}{random.randint(100, 9999)}"

    if dt == "password":
        chars = string.ascii_letters + string.digits + "!@#$%"
        raw   = (
            random.choice(string.ascii_uppercase)
            + random.choice(string.digits)
            + random.choice("!@#$%")
            + "".join(random.choices(chars, k=9))
        )
        return "".join(random.sample(raw, len(raw)))

    if dt == "phone":
        return f"+1{random.randint(200,999)}{random.randint(1_000_000, 9_999_999)}"

    if dt == "birthday":
        y = random.randint(1980, 2000)
        m = random.randint(1, 12)
        d = random.randint(1, 28)
        return f"{m:02d}/{d:02d}/{y}"

    if dt == "address":
        num    = random.randint(100, 9999)
        street = random.choice(["Main St", "Oak Ave", "Park Blvd", "Elm St", "Cedar Ln"])
        return f"{num} {street}"

    if dt == "zip_code":
        return str(random.randint(10000, 99999))

    if dt == "city":
        return random.choice(["New York", "Los Angeles", "Chicago", "Houston", "Phoenix"])

    return f"random_{data_type}_{random.randint(1000, 9999)}"

def _user_profile() -> dict:
    """Read identity fields from long-term memory."""
    try:
        if _MEMORY_PATH.exists():
            data     = json.loads(_MEMORY_PATH.read_text(encoding="utf-8"))
            identity = data.get("identity", {})
            return {k: v.get("value", "") for k, v in identity.items()}
    except Exception:
        pass
    return {}

def _type(text: str, interval: float = 0.03) -> str:
    _require_pyautogui()
    time.sleep(0.3)
    pyautogui.typewrite(text, interval=interval)
    return f"Typed: {text[:60]}{'…' if len(text) > 60 else ''}"


def _smart_type(text: str, clear_first: bool = True) -> str:
    _require_pyautogui()
    if clear_first:
        _clear_field()
        time.sleep(0.1)

    if len(text) > 20 and _require_pyperclip():
        pyperclip.copy(text)
        time.sleep(0.1)
        paste_key = "command" if _get_os() == "mac" else "ctrl"
        pyautogui.hotkey(paste_key, "v")
        return f"Smart-typed (clipboard): {text[:60]}{'…' if len(text) > 60 else ''}"

    pyautogui.typewrite(text, interval=0.04)
    return f"Smart-typed: {text[:60]}{'…' if len(text) > 60 else ''}"


def _click(x=None, y=None, button: str = "left", clicks: int = 1,
           duration: float = 0.22) -> str:
    _require_pyautogui()
    btn = (button or "left").lower().strip()
    if btn not in ("left", "right", "middle"):
        btn = "left"
    clicks = max(1, min(3, int(clicks or 1)))
    label = {1: "Clicked", 2: "Double-clicked", 3: "Triple-clicked"}.get(clicks, "Clicked")
    if x is not None and y is not None:
        ix, iy = _clamp_to_screen(int(x), int(y))
        pyautogui.moveTo(ix, iy, duration=max(0.0, float(duration)))
        time.sleep(0.04)
        pyautogui.click(ix, iy, button=btn, clicks=clicks,
                        interval=0.06 if clicks > 1 else 0.0)
        return f"{label} ({ix}, {iy}) [{btn}]"
    pyautogui.click(button=btn, clicks=clicks,
                    interval=0.06 if clicks > 1 else 0.0)
    cx, cy = pyautogui.position()
    return f"{label} at current position ({cx}, {cy}) [{btn}]"


def _hover(x=None, y=None, duration: float = 0.22) -> str:
    _require_pyautogui()
    if x is None or y is None:
        cx, cy = pyautogui.position()
        return f"Cursor is at ({cx}, {cy})"
    ix, iy = _clamp_to_screen(int(x), int(y))
    pyautogui.moveTo(ix, iy, duration=max(0.0, float(duration)))
    return f"Moved cursor to ({ix}, {iy})"


def _cursor_pos() -> str:
    _require_pyautogui()
    cx, cy = pyautogui.position()
    w, h = pyautogui.size()
    return f"Cursor is at ({cx}, {cy}) on a {w}x{h} screen"


def _clamp_to_screen(x: int, y: int) -> tuple[int, int]:
    """Clamp logical coordinates to the virtual desktop bounds."""
    try:
        from core import screenview
        vr = screenview.virtual_rect()
        left = int(vr.get("left", 0))
        top = int(vr.get("top", 0))
        w = int(vr.get("width", 0))
        h = int(vr.get("height", 0))
        if w > 0 and h > 0:
            return (
                max(left, min(left + w - 1, int(x))),
                max(top, min(top + h - 1, int(y))),
            )
    except Exception:
        pass
    try:
        w, h = pyautogui.size()
        return max(0, min(w - 1, int(x))), max(0, min(h - 1, int(y)))
    except Exception:
        return int(x), int(y)


def _hotkey(*keys) -> str:
    _require_pyautogui()
    pyautogui.hotkey(*keys)
    return f"Hotkey: {'+'.join(keys)}"


def _press(key: str) -> str:
    _require_pyautogui()
    pyautogui.press(key)
    return f"Pressed: {key}"


def _scroll(direction: str = "down", amount: int = 3) -> str:
    _require_pyautogui()
    vertical   = direction in ("up", "down")
    amount     = max(1, min(60, abs(int(amount))))
    # `amount` is wheel notches. pyautogui counts 1/120 of a notch on Windows and
    # whole notches elsewhere, so "scroll 3" moved the page by nothing on Windows.
    units      = amount * 120 if sys.platform == "win32" else amount
    clicks     = units if direction in ("up", "right") else -units
    pyautogui.scroll(clicks) if vertical else pyautogui.hscroll(clicks)
    return f"Scrolled {direction} ×{amount}"


def _move(x: int, y: int, duration: float = 0.25) -> str:
    _require_pyautogui()
    ix, iy = _clamp_to_screen(int(x), int(y))
    pyautogui.moveTo(ix, iy, duration=max(0.0, float(duration)))
    return f"Mouse → ({ix}, {iy})"


def _drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.45) -> str:
    _require_pyautogui()
    sx, sy = _clamp_to_screen(int(x1), int(y1))
    ex, ey = _clamp_to_screen(int(x2), int(y2))
    pyautogui.moveTo(sx, sy, duration=0.2)
    pyautogui.dragTo(ex, ey, duration=max(0.1, float(duration)), button="left")
    return f"Dragged ({sx},{sy}) → ({ex},{ey})"


def _clipboard_get() -> str:
    if _require_pyperclip():
        return pyperclip.paste()
    _hotkey("ctrl", "c")
    time.sleep(0.2)
    return "(copied — pyperclip unavailable for read)"


def _clipboard_paste(text: str) -> str:
    if _require_pyperclip():
        pyperclip.copy(text)
        time.sleep(0.1)
        _require_pyautogui()
        paste_key = "command" if _get_os() == "mac" else "ctrl"
        pyautogui.hotkey(paste_key, "v")
        return f"Pasted: {text[:60]}{'…' if len(text) > 60 else ''}"
    return "pyperclip not available"


def _screenshot(save_path: str | None = None) -> str:
    _require_pyautogui()
    path = _safe_screenshot_path(save_path)
    img  = pyautogui.screenshot()
    img.save(str(path))
    return f"Screenshot saved: {path}"


def _clear_field() -> str:
    _require_pyautogui()
    select_key = "command" if _get_os() == "mac" else "ctrl"
    pyautogui.hotkey(select_key, "a")
    time.sleep(0.1)
    pyautogui.press("delete")
    return "Field cleared"

def _focus_window(title: str) -> str:
    os_name = _get_os()

    if os_name == "windows":
        try:
            script = f'(New-Object -ComObject WScript.Shell).AppActivate("{title}")'
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, timeout=5, **_WIN_HIDE,
            )
            time.sleep(0.3)
            return f"Focused window: {title}"
        except Exception as e:
            return f"focus_window (Windows) failed: {e}"

    if os_name == "mac":
        script = (
            f'tell application "System Events" to '
            f'set frontmost of (first process whose name contains "{title}") to true'
        )
        try:
            subprocess.run(
                ["osascript", "-e", script],
                capture_output=True, timeout=5,
            )
            time.sleep(0.3)
            return f"Focused window: {title}"
        except Exception as e:
            return f"focus_window (macOS) failed: {e}"

    if os_name == "linux":
        try:
            result = subprocess.run(
                ["wmctrl", "-a", title],
                capture_output=True, timeout=5,
            )
            if result.returncode == 0:
                time.sleep(0.3)
                return f"Focused window: {title}"
        except FileNotFoundError:
            pass
        try:
            result = subprocess.run(
                ["xdotool", "search", "--name", title, "windowactivate"],
                capture_output=True, timeout=5,
            )
            time.sleep(0.3)
            return f"Focused window: {title}"
        except FileNotFoundError:
            return "focus_window (Linux) requires wmctrl or xdotool"
        except Exception as e:
            return f"focus_window (Linux) failed: {e}"

    return f"focus_window: unknown OS '{os_name}'"

def _close_app(app_name: str, confirmed_index: int | None = None) -> str:
    """Close the application the user named — that one, and never this one.

    THE BUG THIS REPLACES
        `computer_settings.close_app` was two lines:

            if _OS == "Darwin": pyautogui.hotkey("command", "q")
            else:               pyautogui.hotkey("alt", "f4")

        No target. It sent Alt+F4 to whatever window had focus, and while
        somebody is talking to the assistant the window with focus is very
        often the assistant — which is why people reported that asking it to
        close an app closed POWER itself. It also returned nothing at all, so
        the model announced a success it had no information about.

        The keystroke is not fixable by aiming it better. "The focused window"
        is the wrong idea: the user named an application, so the application is
        what should be found and asked to close.

    HOW THIS ONE BEHAVES
        * The name is matched against what is actually RUNNING — no list of
          applications, so anything on any machine in any country works.
        * The assistant's own process tree is never a candidate. When the only
          thing matching is the assistant, that is said out loud rather than
          obeyed.
        * Two equally good matches is a question, not a coin toss. Closing the
          wrong window loses somebody's unsaved work.
        * It asks politely — WM_CLOSE on Windows, SIGTERM elsewhere — so an
          application with unsaved changes gets to say so, and it NEVER
          escalates to a kill.
        * It then checks whether the process is gone, and answers `done` only
          if it is.
    """
    app_name = (app_name or "").strip()
    if not app_name:
        return outcome.failed("close_app", "no application name was given")

    if not appidentity._PSUTIL:
        return outcome.failed(
            "close_app",
            "psutil is not installed, so running applications cannot be found "
            "- run: pip install psutil",
            app=app_name,
        )

    matches = appidentity.running(app_name)

    if not matches:
        # Nothing, or nothing that is not us. Telling those two apart matters:
        # "it is not running" and "the only thing by that name is me" need
        # completely different sentences.
        including_self = appidentity.running(app_name, include_self=True)
        if any(m.is_self for m in including_self):
            return outcome.failed(
                "close_app",
                "the only thing matching that name is the assistant itself, "
                "and it will not close itself - if the user really wants the "
                "assistant closed they should close its window themselves",
                app=app_name,
            )
        return outcome.failed(
            "close_app",
            "no running application matches that name - it may already be "
            "closed, or be running under a different name",
            app=app_name,
        )

    # Group by process NAME, because twenty `opera.exe` are one application
    # with nineteen helpers, not twenty applications — and closing "Opera"
    # means all of them. `matches` is already best-first, so insertion order
    # here ranks the groups.
    by_name: dict[str, list] = {}
    for match in matches:
        by_name.setdefault(match.label, []).append(match)

    ranked = list(by_name.items())          # [(name, [matches...]), ...]
    target_name, group = ranked[0]

    # Two DIFFERENT applications that answer equally well is a question, not a
    # coin toss. Only when they tie: "discord" beating "discordcanary" on an
    # exact match is a clear winner and interrupting the user to confirm it
    # would be the assistant refusing to do an unambiguous thing.
    if len(ranked) > 1 and not confirmed_index:
        best_score = group[0].score
        tied = [name for name, ms in ranked if ms[0].score == best_score]
        if len(tied) > 1:
            return outcome.ask(
                "close_app",
                f"more than one application matches '{app_name}' equally well: "
                f"{', '.join(tied[:4])} - which one should be closed?",
                app=app_name, candidates=len(tied),
            )
        print(f"[ComputerControl] close_app: '{app_name}' -> {target_name} "
              f"(also matched: {', '.join(n for n, _ in ranked[1:5])})")

    closed, still_open, reason = 0, 0, ""
    for match in group:
        gone, detail = appidentity.request_close(match)
        if gone:
            closed += 1
        else:
            still_open += 1
            reason = reason or detail

    if closed and not still_open:
        return outcome.done(
            "close_app", app=app_name, closed=target_name,
            processes=closed, verified=True,
        )

    if closed and still_open:
        # Partly gone. Common and benign for multi-process applications: the
        # window is shut and a background helper is taking its time. Said as
        # `unverified` because that is exactly what it is.
        return outcome.unverified(
            "close_app",
            f"{closed} of {closed + still_open} processes closed; the rest are "
            f"still running - {reason}",
            app=app_name, closed=target_name,
        )

    return outcome.failed(
        "close_app", reason or "the application did not close",
        app=app_name, matched=target_name,
    )


def _norm_to_logical(nx: float, ny: float, monitor: dict) -> tuple[int, int]:
    """Convert normalized 0..1000 image coordinates to logical desktop coords."""
    left = float(monitor.get("left", 0))
    top = float(monitor.get("top", 0))
    w = max(1.0, float(monitor.get("width", 1920)))
    h = max(1.0, float(monitor.get("height", 1080)))
    nx = max(0.0, min(1000.0, float(nx)))
    ny = max(0.0, min(1000.0, float(ny)))
    return int(round(left + (nx / 1000.0) * w)), int(round(top + (ny / 1000.0) * h))


def _annotate_grid(image):
    """Overlay a subtle 0..1000 reference grid so vision models localize accurately."""
    try:
        from PIL import ImageDraw
        annotated = image.copy().convert("RGBA")
        overlay = image.copy().convert("RGBA")
        overlay.putalpha(0)
        draw = ImageDraw.Draw(overlay)
        w, h = annotated.size
        for frac in range(100, 1000, 100):
            gx = int(round(w * frac / 1000.0))
            gy = int(round(h * frac / 1000.0))
            alpha = 68 if frac % 200 == 0 else 34
            draw.line([(gx, 0), (gx, h)], fill=(0, 220, 255, alpha), width=1)
            draw.line([(0, gy), (w, gy)], fill=(0, 220, 255, alpha), width=1)
            if frac % 200 == 0:
                draw.text((gx + 3, 2), str(frac), fill=(0, 240, 255, 190))
                draw.text((3, gy + 2), str(frac), fill=(0, 240, 255, 190))
        return annotated.alpha_composite(overlay).convert("RGB")
    except Exception:
        return image.convert("RGB")


def _get_fresh_view(budget_s: float = 2.0):
    """Capture a fresh accessibility-tree View and cache it for element_id clicks."""
    global _LAST_VIEW
    try:
        from core import screenview
        view = screenview.look(budget_s=budget_s, allow_ocr=False)
        with _VIEW_LOCK:
            _LAST_VIEW = view
        return view
    except Exception as e:
        print(f"[ComputerControl] ⚠️ screenview.look failed: {e}")
        return None


def _list_elements(filter_text: str = "", role: str = "", limit: int = 40) -> str:
    """List interactable UI elements in the active window with exact IDs & coords."""
    view = _get_fresh_view()
    if view is None:
        return outcome.failed("list_elements", "could not inspect the active window")
    if view.degraded and not view.elements:
        reason = view.reason or "active window did not expose accessibility elements"
        return f"No accessibility elements found ({view.app or 'unknown'}: {reason}). Try screen_click with a description."

    matches = view.find(
        text=filter_text or "",
        role=role or "",
        interactable_only=True,
        limit=max(1, min(80, int(limit or 40))),
    )
    if not matches:
        matches = view.find(
            text=filter_text or "",
            role=role or "",
            interactable_only=False,
            limit=max(1, min(40, int(limit or 40))),
        )
    if not matches:
        return f"No elements matched '{filter_text}' in {view.app or 'active window'} ('{view.title[:60]}')."

    lines = [
        f"Window: {view.app or 'unknown'} — '{view.title[:70]}' ({len(matches)} shown, source={view.source}):"
    ]
    for el in matches:
        cx, cy = el.center
        label = (el.label or "").replace("\n", " ").strip()[:60]
        if label:
            lines.append(f"  #{el.eid} [{el.role}] '{label}' at ({cx},{cy})")
        else:
            lines.append(f"  #{el.eid} [{el.role}] at ({cx},{cy})")
    return "\n".join(lines)


def _find_by_element_id(element_id: int):
    """Look up an Element by ID from the most recent cached View."""
    with _VIEW_LOCK:
        view = _LAST_VIEW
    if view is None:
        return None
    return view.by_id(int(element_id))


def _find_by_accessibility(description: str, role: str = ""):
    """Try to find an exact UI control in the foreground window's accessibility tree."""
    desc = (description or "").strip()
    if not desc:
        return None
    try:
        from core import screenview
        view = _get_fresh_view(budget_s=1.8)
        if view is None or view.degraded or not view.elements:
            return None
        # Skip scanning POWER's own window so "click Start" / "click Chrome"
        # falls through to the desktop-wide vision locator.
        if view.pid and screenview.is_own_pid(view.pid):
            return None
        el = view.first(desc, role=role or "", interactable_only=True)
        if el is None:
            el = view.first(desc, role=role or "", interactable_only=False)
        if el is not None and el.enabled and el.width >= 2 and el.height >= 2:
            return el
    except Exception as e:
        print(f"[ComputerControl] ⚠️ accessibility lookup failed: {e}")
    return None


def _screen_find_vision(description: str, monitor: dict | None = None) -> tuple[int, int] | None:
    """DPI-safe vision fallback: asks Gemini for 0..1000 coords on a gridded capture."""
    api_key = _get_api_key()
    if not api_key:
        print("[ComputerControl] ⚠️ No API key for screen_find")
        return None

    try:
        from google.genai import types as gtypes
        from PIL import Image
        from core import gemini, screenview

        image, mon, _px = screenview.capture(monitor=monitor)
        # Keep the image crisp enough for icons/text while keeping latency low.
        image.thumbnail((1280, 720), Image.BILINEAR)
        gridded = _annotate_grid(image)
        buf = io.BytesIO()
        gridded.save(buf, format="JPEG", quality=85, optimize=False)
        image_bytes = buf.getvalue()

        prompt = (
            "Locate the UI element described as: "
            f"'{description}'.\n"
            "The screenshot has a faint cyan coordinate grid from 0 to 1000 on both axes "
            "(left edge x=0, right edge x=1000, top edge y=0, bottom edge y=1000).\n"
            "Reply with ONLY JSON for the center of that element: "
            '{"x": 500, "y": 500}\n'
            'If it is not visible, reply ONLY: {"found": false}'
        )

        response = gemini.call(
            [gtypes.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"), prompt],
            tier=gemini.FAST, timeout_ms=20_000,
        )
        if response is None:
            return None

        text = (response.text or "").strip()
        if "NOT_FOUND" in text.upper():
            return None

        data = gemini.parse_json(text, default=None)
        if isinstance(data, dict):
            if data.get("found") is False:
                return None
            if "x" in data and "y" in data:
                return _norm_to_logical(float(data["x"]), float(data["y"]), mon)

        match = re.search(r"(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)", text)
        if match:
            return _norm_to_logical(float(match.group(1)), float(match.group(2)), mon)

    except Exception as e:
        print(f"[ComputerControl] ⚠️ screen_find vision failed: {e}")

    return None


def _resolve_screen_target(description: str, role: str = "") -> tuple[int, int, str, str] | None:
    """Resolve a natural-language UI target -> (logical_x, logical_y, source, label).

    1. Tries OS accessibility tree (exact, local, zero API cost).
    2. Falls back to gridded 0..1000 vision localization (handles taskbar, desktop,
       canvas apps, games, and background windows across any DPI scaling).
    """
    el = _find_by_accessibility(description, role=role)
    if el is not None:
        cx, cy = el.center
        return int(cx), int(cy), "accessibility", el.label or description
    coords = _screen_find_vision(description)
    if coords is not None:
        return int(coords[0]), int(coords[1]), "vision", description
    return None


def _screen_find(description: str) -> tuple[int, int] | None:
    hit = _resolve_screen_target(description)
    return (hit[0], hit[1]) if hit is not None else None


def _act_on_element(el, action: str = "click", button: str = "left", clicks: int = 1) -> str:
    """Click or hover an Element returned by screenview, with clear outcome text."""
    try:
        from core import screenact
        if action == "hover":
            res = screenact.hover(el)
        else:
            res = screenact.click(el, button=button, clicks=clicks)
        if res.ok:
            cx, cy = res.point
            verb = "Hovered" if action == "hover" else {1: "Clicked", 2: "Double-clicked", 3: "Triple-clicked"}.get(clicks, "Clicked")
            return f"{verb} '{el.label}' at ({cx}, {cy}) [accessibility]"
        # If the control genuinely cannot be clicked (disabled/offscreen), say so.
        return f"Could not {action} '{el.label}': {res.error}"
    except Exception as e:
        print(f"[ComputerControl] ⚠️ screenact failed ({e}), falling back to pyautogui")
        cx, cy = el.center
        if action == "hover":
            return _hover(cx, cy)
        return _click(cx, cy, button=button, clicks=clicks)


def _act_on_description(description: str, *, role: str = "", button: str = "left",
                        clicks: int = 1, hover_only: bool = False) -> str:
    """Find a visible UI element by name/description and move the cursor + act."""
    desc = (description or "").strip()
    if not desc:
        return "No element description given."
    el = _find_by_accessibility(desc, role=role)
    if el is not None:
        return _act_on_element(el, action="hover" if hover_only else "click",
                               button=button, clicks=clicks)
    coords = _screen_find_vision(desc)
    if coords is None:
        return f"Element not found on screen: '{desc}'"
    if hover_only:
        return f"{_hover(coords[0], coords[1])} for '{desc}' [vision]"
    res = _click(coords[0], coords[1], button=button, clicks=clicks)
    return f"{res} for '{desc}' [vision]"

def computer_control(
    parameters: dict,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    """
    Dispatch table for all computer control actions.

    parameters keys (all optional unless noted):
      action        : (required) one of the actions listed below
      text          : text to type or paste
      x, y          : screen coordinates
      button        : 'left' | 'right' (default: left)
      keys          : hotkey string, e.g. 'ctrl+c'
      key           : single key name, e.g. 'enter'
      direction     : 'up' | 'down' | 'left' | 'right'
      amount        : scroll amount (default: 3)
      seconds       : wait duration
      title         : window title fragment for focus_window
      description   : natural-language element description for screen_find/click
      type          : data type for random_data
      field         : memory field name for user_data
      clear_first   : bool, clear field before typing (default: true)
      path          : save path for screenshot (must be inside home dir)

    Actions:
      type          — type text at cursor
      smart_type    — clear field + type (clipboard-backed)
      click         — left click
      double_click  — double left click
      right_click   — right click
      move          — move mouse
      drag          — click-drag between two points
      hotkey        — key combination
      press         — single key
      scroll        — scroll the wheel
      copy          — read clipboard
      paste         — write + paste clipboard
      screenshot    — capture screen (safe path only)
      wait          — sleep N seconds
      clear_field   — select-all + delete
      focus_window  — bring window to foreground
      screen_find   — AI element finder (returns x,y)
      screen_click  — AI element finder + click
      random_data   — generate fake form data
      user_data     — pull real data from memory
    """
    params = parameters or {}
    action = params.get("action", "").lower().strip()

    if not action:
        return "No action specified for computer_control."

    if player:
        # Terminal, not the HUD: the activity log is for the conversation and
        # for problems, not a receipt for every keystroke. See
        # core/outcome.is_problem().
        print(f"[ComputerControl] {action}")

    print(f"[ComputerControl] ▶ {action}  {params}")

    try:

        if action == "type":
            return _type(params.get("text", ""))

        if action == "smart_type":
            return _smart_type(
                params.get("text", ""),
                clear_first=params.get("clear_first", True),
            )

        if action in ("click", "left_click", "double_click", "right_click", "middle_click", "triple_click"):
            btn = params.get("button") or ("right" if action == "right_click" else "middle" if action == "middle_click" else "left")
            clicks = 2 if action == "double_click" else 3 if action == "triple_click" else int(params.get("clicks", 1) or 1)
            el_id = params.get("element_id")
            if el_id is not None:
                el = _find_by_element_id(int(el_id))
                if el is None:
                    return f"Element #{el_id} not found — call list_elements first."
                return _act_on_element(el, action="click", button=btn, clicks=clicks)
            desc = (params.get("description") or "").strip()
            if desc and params.get("x") is None and params.get("y") is None:
                return _act_on_description(desc, role=params.get("role", ""), button=btn, clicks=clicks)
            return _click(params.get("x"), params.get("y"), btn, clicks)

        if action == "click_element":
            el_id = params.get("element_id")
            if el_id is None:
                return "No element_id specified — call list_elements first."
            el = _find_by_element_id(int(el_id))
            if el is None:
                return f"Element #{el_id} not found — call list_elements first."
            btn = params.get("button") or "left"
            clicks = max(1, min(3, int(params.get("clicks", 1) or 1)))
            return _act_on_element(el, action="click", button=btn, clicks=clicks)

        if action in ("hover", "screen_hover"):
            el_id = params.get("element_id")
            if el_id is not None:
                el = _find_by_element_id(int(el_id))
                if el is None:
                    return f"Element #{el_id} not found — call list_elements first."
                return _act_on_element(el, action="hover")
            desc = (params.get("description") or "").strip()
            if desc and params.get("x") is None and params.get("y") is None:
                return _act_on_description(desc, role=params.get("role", ""), hover_only=True)
            return _hover(params.get("x"), params.get("y"))

        if action == "cursor_pos":
            return _cursor_pos()

        if action in ("list_elements", "inspect_screen", "screen_elements"):
            return _list_elements(
                filter_text=params.get("description") or params.get("text") or "",
                role=params.get("role", ""),
                limit=int(params.get("amount", 40) or 40),
            )

        if action == "move":
            if params.get("description") and params.get("x") is None and params.get("y") is None:
                return _act_on_description(params.get("description", ""), role=params.get("role", ""), hover_only=True)
            return _move(int(params.get("x", 0)), int(params.get("y", 0)))

        if action == "drag":
            return _drag(
                int(params.get("x1", 0)), int(params.get("y1", 0)),
                int(params.get("x2", 0)), int(params.get("y2", 0)),
            )

        if action == "hotkey":
            raw  = params.get("keys", "")
            keys = [k.strip() for k in raw.split("+")] if isinstance(raw, str) else raw
            return _hotkey(*keys)

        if action == "press":
            return _press(params.get("key", "enter"))

        if action == "scroll":
            return _scroll(
                direction=params.get("direction", "down"),
                amount=int(params.get("amount", 3)),
            )

        if action == "copy":
            return _clipboard_get()

        if action == "paste":
            return _clipboard_paste(params.get("text", ""))

        if action == "screenshot":
            return _screenshot(params.get("path"))

        if action == "screen_find":
            hit = _resolve_screen_target(params.get("description", ""), role=params.get("role", ""))
            return f"{hit[0]},{hit[1]} [{hit[2]}: {hit[3]}]" if hit else "NOT_FOUND"

        if action == "screen_click":
            return _act_on_description(
                params.get("description", ""),
                role=params.get("role", ""),
                button=params.get("button") or "left",
                clicks=max(1, min(3, int(params.get("clicks", 1) or 1))),
            )

        if action == "screen_double_click":
            return _act_on_description(
                params.get("description", ""),
                role=params.get("role", ""),
                button="left",
                clicks=2,
            )

        if action == "screen_right_click":
            return _act_on_description(
                params.get("description", ""),
                role=params.get("role", ""),
                button="right",
                clicks=1,
            )

        if action == "wait":
            secs = float(params.get("seconds", 1.0))
            secs = min(secs, 30.0)
            time.sleep(secs)
            return f"Waited {secs}s"

        if action == "clear_field":
            return _clear_field()

        if action == "focus_window":
            return _focus_window(params.get("title", ""))

        if action in ("close_app", "close_application", "quit_app"):
            return _close_app(
                params.get("app_name") or params.get("text") or "",
                confirmed_index=params.get("confirmed"),
            )

        if action == "random_data":
            dt     = params.get("type", "name")
            result = _random_data(dt)
            print(f"[ComputerControl] 🎲 random {dt} → {result}")
            return result

        if action == "user_data":
            field   = params.get("field", "name")
            profile = _user_profile()
            value   = profile.get(field, "")
            if not value:
                value = _random_data(field)
                print(f"[ComputerControl] ⚠️ No '{field}' in memory, using random: {value}")
            return value

        return f"Unknown action: '{action}'"

    except Exception as e:
        print(f"[ComputerControl] ❌ {action}: {e}")
        return f"computer_control '{action}' failed: {e}"


# ── Tool declaration (auto-discovered by core/action_loader.py) ──────────────
TOOL = {
    "name": "computer_control",
    "description": (
        "Full mouse, cursor, keyboard, and screen control. You CAN move the "
        "cursor, click, double-click, right-click, middle-click, hover, drag, "
        "scroll, type, press hotkeys, take screenshots, inspect clickable UI "
        "elements, and CLOSE a named application. "
        "When the user says 'click <thing>' or 'click that', call "
        "action='screen_click' with description='<button/icon/link/item>' — it "
        "checks the exact OS accessibility tree first and falls back to DPI-safe "
        "vision localization for taskbar icons, desktop items, or canvas apps. "
        "To inspect all clickable controls first, call action='list_elements', "
        "then click one exactly with action='click_element' and its element_id. "
        "Use action='click' with no coordinates to click right where the cursor "
        "currently is, or pass x/y to click a coordinate, or cursor_pos to read "
        "where the cursor is. "
        "Use action='close_app' with 'app_name' whenever the user asks to "
        "close, quit or exit a program - 'close Spotify', 'quit Chrome'. "
        "Always name the application in 'app_name'; there is no action that "
        "closes 'whatever is in front', because that is usually the assistant. "
        "To OPEN an application use the open_app tool instead. "
        "Read the status the tool returns: 'done' means it was confirmed, "
        "'unverified' means it was requested and could NOT be confirmed - say "
        "so rather than claiming success - and 'ask' means nothing was done "
        "and the question must go to the user first."
    ),
    # Used in place of `description` only when a small model is on a tool
    # budget - Gemini still gets the full text. See providers/schema.py.
    "brief": (
        "Full cursor & keyboard control: screen_click/screen_double_click/screen_right_click (by description), list_elements + click_element, click/hover/move/drag, cursor_pos, type, hotkeys, scroll, screenshot, and close_app."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {
                "type": "STRING",
                "description": (
                    "screen_click | screen_double_click | screen_right_click | "
                    "screen_hover | screen_find | list_elements | click_element | "
                    "click | double_click | right_click | middle_click | triple_click | "
                    "hover | move | drag | cursor_pos | type | smart_type | hotkey | "
                    "press | scroll | copy | paste | screenshot | wait | clear_field | "
                    "focus_window | close_app | random_data | user_data"
                )
            },
            "app_name": {
                "type": "STRING",
                "description": (
                    "For close_app: the application to close, named as the "
                    "user said it. Any application running on the machine "
                    "works - there is no fixed list. Never leave this empty."
                )
            },
            "confirmed": {
                "type": "BOOLEAN",
                "description": (
                    "For close_app: set true only after the tool asked which "
                    "application was meant AND the user answered. Pass their "
                    "answer in 'app_name'."
                )
            },
            "text": {
                "type": "STRING",
                "description": "Text to type or paste (or optional filter text for list_elements)"
            },
            "x": {
                "type": "INTEGER",
                "description": "X logical screen coordinate"
            },
            "y": {
                "type": "INTEGER",
                "description": "Y logical screen coordinate"
            },
            "x1": {
                "type": "INTEGER",
                "description": "Start X coordinate for drag"
            },
            "y1": {
                "type": "INTEGER",
                "description": "Start Y coordinate for drag"
            },
            "x2": {
                "type": "INTEGER",
                "description": "End X coordinate for drag"
            },
            "y2": {
                "type": "INTEGER",
                "description": "End Y coordinate for drag"
            },
            "button": {
                "type": "STRING",
                "description": "Mouse button: left | right | middle"
            },
            "clicks": {
                "type": "INTEGER",
                "description": "Number of clicks (1, 2, or 3)"
            },
            "element_id": {
                "type": "INTEGER",
                "description": "Element ID (#) returned by list_elements"
            },
            "role": {
                "type": "STRING",
                "description": "Optional control role filter: button | link | edit | menuitem | tab | checkbox | listitem"
            },
            "keys": {
                "type": "STRING",
                "description": "Key combination e.g. 'ctrl+c'"
            },
            "key": {
                "type": "STRING",
                "description": "Single key e.g. 'enter'"
            },
            "direction": {
                "type": "STRING",
                "description": "up | down | left | right"
            },
            "amount": {
                "type": "INTEGER",
                "description": "Scroll amount (default: 3) or max items for list_elements"
            },
            "seconds": {
                "type": "NUMBER",
                "description": "Seconds to wait"
            },
            "title": {
                "type": "STRING",
                "description": "Window title for focus_window"
            },
            "description": {
                "type": "STRING",
                "description": "Natural-language element description for screen_click/screen_find/screen_hover/click"
            },
            "type": {
                "type": "STRING",
                "description": "Data type for random_data"
            },
            "field": {
                "type": "STRING",
                "description": "Field for user_data: name|email|city"
            },
            "clear_first": {
                "type": "BOOLEAN",
                "description": "Clear field before typing (default: true)"
            },
            "path": {
                "type": "STRING",
                "description": "Save path for screenshot"
            }
        },
        "required": [
            "action"
        ]
    },
    "handler": computer_control,
}
