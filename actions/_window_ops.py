"""Window management with automatic Direct → Verify → Mouse Fallback → Verify.

Underscore-prefixed helper module (not registered as a standalone tool).
Shared by ``actions/computer_settings.py`` and ``actions/multi_step.py``.
"""
from __future__ import annotations

import os
import platform
import time
from typing import Any

_OS = platform.system()


def _own_pids() -> set[int]:
    pids = {os.getpid()}
    try:
        import psutil
        me = psutil.Process(os.getpid())
        for child in me.children(recursive=True):
            pids.add(child.pid)
    except Exception:
        pass
    return pids


def _win32():
    import win32con
    import win32gui
    import win32process
    return win32gui, win32con, win32process


def _hwnd_info(hwnd: int) -> tuple[str, int, str]:
    """Return ``(title, pid, proc_name)`` for a window handle."""
    win32gui, _win32con, win32process = _win32()
    title = ""
    pid = 0
    proc = ""
    try:
        title = win32gui.GetWindowText(hwnd) or ""
    except Exception:
        pass
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
    except Exception:
        pass
    if pid:
        try:
            import psutil
            proc = psutil.Process(pid).name() or ""
        except Exception:
            pass
    return title, pid, proc


def find_target_hwnd(target_name: str = "") -> tuple[int, str]:
    """Find the best visible top-level window handle and its title.

    Never selects POWER's own window when minimizing/maximizing so commands
    always act on the user's application window.
    """
    if _OS != "Windows":
        return 0, ""

    win32gui, win32con, _win32process = _win32()
    own = _own_pids()
    want = (target_name or "").strip().lower()

    candidates: list[tuple[int, int, str]] = []

    def _collect(hwnd: int, _extra) -> bool:
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            if win32gui.GetWindow(hwnd, win32con.GW_OWNER):
                return True
            title, pid, proc = _hwnd_info(hwnd)
            if pid in own:
                return True
            if not title.strip():
                return True
            if want:
                # Match by process name, alias, or title substring.
                tl = title.lower()
                pl = proc.lower()
                p_stem = pl[:-4] if pl.endswith(".exe") else pl
                score = 0
                if want == p_stem or want == pl:
                    score = 100
                elif want in p_stem or p_stem in want:
                    score = 80
                elif want in tl:
                    score = 70
                else:
                    # Try appidentity alias match (e.g. "chrome" <-> "google chrome").
                    try:
                        from core import appidentity
                        norm_want = appidentity.fold(want)
                        norm_title = appidentity.fold(title)
                        norm_proc = appidentity.fold(p_stem)
                        if norm_want and (norm_want in norm_proc or norm_want in norm_title):
                            score = 75
                        elif appidentity.launcher_name(want).lower().replace(".exe", "") in (norm_proc, norm_title):
                            score = 72
                    except Exception:
                        pass
                if score > 0:
                    candidates.append((score, hwnd, title))
            else:
                # Skip minimized windows when guessing "current active window".
                if not win32gui.IsIconic(hwnd):
                    candidates.append((1, hwnd, title))
        except Exception:
            pass
        return True

    # If no explicit name, check foreground window first.
    if not want:
        try:
            fg = win32gui.GetForegroundWindow()
            if fg:
                title, pid, _proc = _hwnd_info(fg)
                if pid not in own and title.strip() and not win32gui.IsIconic(fg):
                    return int(fg), title
        except Exception:
            pass

    try:
        win32gui.EnumWindows(_collect, None)
    except Exception:
        return 0, ""

    if not candidates:
        return 0, ""
    if want:
        candidates.sort(key=lambda t: t[0], reverse=True)
    return int(candidates[0][1]), candidates[0][2]


def check_window_state(hwnd: int, mode: str) -> bool:
    """Verify whether ``hwnd`` is currently in the requested window state."""
    if _OS != "Windows" or not hwnd:
        return False
    win32gui, _win32con, _win32process = _win32()
    try:
        if not win32gui.IsWindow(hwnd):
            return False
        if mode == "minimize":
            return bool(win32gui.IsIconic(hwnd))
        if mode == "maximize":
            return bool(win32gui.IsZoomed(hwnd))
        if mode == "restore":
            return (not win32gui.IsIconic(hwnd)) and (not win32gui.IsZoomed(hwnd))
    except Exception:
        return False
    return False


def _mouse_fallback_window_button(hwnd: int, title: str, mode: str) -> tuple[bool, str]:
    """Fallback: observe the screen and click Minimize/Maximize/Restore button."""
    btn_label = {"minimize": "Minimize", "maximize": "Maximize", "restore": "Restore"}.get(mode, mode.title())
    try:
        # Bring target visible so its title bar button is clickable.
        if _OS == "Windows" and hwnd:
            win32gui, win32con, _win32process = _win32()
            try:
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(hwnd)
                time.sleep(0.25)
            except Exception:
                pass

        # 1. Exact OS accessibility tree lookup on the active window.
        from core import screenact, screenview
        view = screenview.look(budget_s=1.8, allow_ocr=False)
        if view is not None and not view.degraded and view.elements:
            if not (view.pid and screenview.is_own_pid(view.pid)):
                el = view.first(btn_label, role="button", interactable_only=True)
                if el is None:
                    el = view.first(btn_label, interactable_only=True)
                if el is not None and el.enabled and el.width >= 2 and el.height >= 2:
                    res = screenact.click(el)
                    if res.ok:
                        time.sleep(0.28)
                        return True, f"clicked '{el.label}' via accessibility mouse"

        # 2. DPI-safe vision mouse click fallback.
        from actions import computer_control as cc
        desc = (
            f"the {btn_label.lower()} button in the top-right title bar "
            f"of the '{title[:40]}' window"
        )
        coords = cc._screen_find_vision(desc)
        if coords is not None:
            cc._click(coords[0], coords[1], button="left", clicks=1, duration=0.18)
            time.sleep(0.28)
            return True, f"clicked {btn_label.lower()} button at {coords} via vision mouse"
    except Exception as exc:
        return False, f"mouse fallback error: {exc}"

    return False, f"could not locate {btn_label.lower()} button"


def _hotkey_fallback(hwnd: int, mode: str) -> bool:
    """Last-resort system menu hotkey (Alt+Space → N/X/R on Windows)."""
    try:
        import pyautogui
        if _OS == "Windows":
            if hwnd:
                win32gui, _win32con, _win32process = _win32()
                try:
                    win32gui.SetForegroundWindow(hwnd)
                    time.sleep(0.15)
                except Exception:
                    pass
            key_map = {"minimize": "n", "maximize": "x", "restore": "r"}
            pyautogui.hotkey("alt", "space")
            time.sleep(0.18)
            pyautogui.press(key_map.get(mode, "n"))
            time.sleep(0.25)
            return True
        if _OS == "Darwin":
            if mode == "minimize":
                pyautogui.hotkey("command", "m")
                return True
        else:
            if mode == "minimize":
                pyautogui.hotkey("alt", "f9")
                return True
            if mode == "maximize":
                pyautogui.hotkey("alt", "f10")
                return True
    except Exception:
        return False
    return False


def set_window_state(
    mode: str,
    target_name: str = "",
    *,
    allow_mouse_fallback: bool = True,
) -> dict[str, Any]:
    """Direct execution → verify → automatic mouse fallback → verify.

    Returns a dict with keys: ``ok``, ``verified``, ``method``, ``title``,
    ``target``, ``trace``.
    """
    mode = (mode or "").lower().strip()
    if mode not in ("minimize", "maximize", "restore"):
        return {"ok": False, "verified": False, "method": "invalid", "error": f"Unknown mode: {mode}"}

    trace: list[str] = []
    if _OS != "Windows":
        # Non-Windows fallback path using OS shortcut + optional mouse fallback.
        ok = _hotkey_fallback(0, mode)
        trace.append(f"direct_hotkey={ok}")
        return {"ok": ok, "verified": False, "method": "direct_hotkey", "title": target_name, "target": target_name, "trace": trace}

    hwnd, title = find_target_hwnd(target_name)
    if not hwnd:
        trace.append(f"no window matched '{target_name or 'foreground'}'")
        if allow_mouse_fallback and target_name:
            # Try observing screen directly even when handle lookup missed.
            ok_m, msg = _mouse_fallback_window_button(0, target_name, mode)
            trace.append(msg)
            return {"ok": ok_m, "verified": False, "method": "mouse_fallback", "title": target_name, "target": target_name, "trace": trace}
        return {"ok": False, "verified": False, "method": "lookup_failed", "title": "", "target": target_name, "trace": trace,
                "error": f"No open window found matching '{target_name}'" if target_name else "No active application window found."}

    # Already in desired state?
    if check_window_state(hwnd, mode):
        trace.append("already_in_state")
        return {"ok": True, "verified": True, "method": "already", "title": title, "target": target_name or title, "trace": trace}

    win32gui, win32con, _win32process = _win32()
    sw_map = {
        "minimize": win32con.SW_MINIMIZE,
        "maximize": win32con.SW_MAXIMIZE,
        "restore": win32con.SW_RESTORE,
    }

    # Stage 1: Direct Win32 execution.
    try:
        if mode in ("maximize", "restore"):
            try:
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
        win32gui.ShowWindow(hwnd, sw_map[mode])
        time.sleep(0.22)
        trace.append("direct_showwindow")
    except Exception as exc:
        trace.append(f"direct_error={exc}")

    # Stage 2: Verify direct result.
    if check_window_state(hwnd, mode):
        return {"ok": True, "verified": True, "method": "direct", "title": title, "target": target_name or title, "trace": trace}

    # Stage 3: Automatic mouse fallback (accessibility click → vision click).
    if allow_mouse_fallback:
        ok_m, msg = _mouse_fallback_window_button(hwnd, title, mode)
        trace.append(msg)
        if check_window_state(hwnd, mode):
            return {"ok": True, "verified": True, "method": "mouse_fallback", "title": title, "target": target_name or title, "trace": trace}

    # Stage 4: System-menu hotkey fallback (Alt+Space → N/X/R).
    if _hotkey_fallback(hwnd, mode):
        trace.append("hotkey_fallback")
        if check_window_state(hwnd, mode):
            return {"ok": True, "verified": True, "method": "hotkey_fallback", "title": title, "target": target_name or title, "trace": trace}

    return {
        "ok": False,
        "verified": False,
        "method": "exhausted",
        "title": title,
        "target": target_name or title,
        "trace": trace,
        "error": f"Could not verify {mode} on '{title}' after direct command, mouse click, and hotkey fallback.",
    }


def focus_window_verified(target_name: str, timeout_s: float = 1.5) -> tuple[bool, str]:
    """Bring matching window to foreground and verify it's active."""
    if _OS != "Windows":
        return False, ""
    deadline = time.monotonic() + max(0.2, float(timeout_s))
    hwnd, title = find_target_hwnd(target_name)
    if not hwnd:
        return False, ""
    win32gui, win32con, _win32process = _win32()
    while time.monotonic() < deadline:
        try:
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.SetForegroundWindow(hwnd)
            time.sleep(0.15)
            if win32gui.GetForegroundWindow() == hwnd:
                return True, title
        except Exception:
            pass
        time.sleep(0.1)
    return (win32gui.GetForegroundWindow() == hwnd), title
