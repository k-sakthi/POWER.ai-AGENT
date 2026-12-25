"""General multi-step desktop task planner & sequential executor for POWER.

Solves two gaps in single-turn tool execution:
  1. When a user gives several actions in one sentence (e.g.
     "Open Notepad, maximize it, and write Hello World in it"), POWER executes
     every step in order, waits for newly launched windows to appear and gain
     focus, tracks completed/pending steps, verifies key outcomes, and recovers
     automatically instead of stopping after step 1.
  2. When a direct command fails or cannot be verified, automatically falls
     back to mouse/keyboard interaction (via ``_window_ops`` and
     ``computer_control``) before reporting failure.

No sentences are hardcoded — ``instruction`` mode plans dynamically via
``core.gemini.as_json`` across POWER's existing tools.
"""
from __future__ import annotations

import json
import time
from typing import Any, Callable

from core import appidentity, outcome

_MAX_STEPS = 12


def _log(player, text: str) -> None:
    print(f"[MultiStep] {text}")
    if player is not None:
        fn = getattr(player, "write_log", None)
        if callable(fn):
            try:
                fn(f"SYS: {text}")
            except Exception:
                pass


def _is_step_ok(result_text: str) -> tuple[bool, bool]:
    """Return ``(ok, unverified)`` parsed from a tool's return string."""
    s = str(result_text or "").strip()
    low = s.lower()
    if low.startswith("status=failed") or "failed:" in low[:40] or low.startswith("error:"):
        return False, False
    if "not found" in low[:50] or low.startswith("unknown action") or low.startswith("drawing failed"):
        return False, False
    if low.startswith("status=unverified"):
        return False, True
    return True, False


def _load_handlers() -> dict[str, Callable[..., str]]:
    """Lazy-load existing action handlers without circular startup cost."""
    from actions.computer_control import computer_control
    from actions.computer_settings import computer_settings
    from actions.open_app import open_app

    handlers: dict[str, Callable[..., str]] = {
        "open_app": open_app,
        "computer_settings": computer_settings,
        "computer_control": computer_control,
    }
    try:
        from actions.desktop import desktop_control
        handlers["desktop_control"] = desktop_control
    except Exception:
        pass
    return handlers


def _invoke_handler(
    tool_name: str,
    args: dict[str, Any],
    handlers: dict[str, Callable[..., str]],
    player=None,
) -> str:
    fn = handlers.get(tool_name)
    if fn is None:
        return outcome.failed("run_steps", f"unknown tool '{tool_name}'")
    try:
        return str(fn(dict(args or {}), player=player))
    except TypeError:
        try:
            return str(fn(dict(args or {})))
        except Exception as exc:
            return outcome.failed(tool_name, str(exc))
    except Exception as exc:
        return outcome.failed(tool_name, str(exc))


def _execute_open_app_sync(
    args: dict[str, Any],
    handlers: dict[str, Callable[..., str]],
    player=None,
    timeout_s: float = 12.0,
) -> tuple[bool, str, str]:
    """Open an app AND wait until its window exists and is focused.

    Returns ``(ok, result_text, resolved_app_name)``.
    """
    from actions import _window_ops

    app_name = str(args.get("app_name") or args.get("app") or "").strip()
    if not app_name:
        return False, outcome.failed("open_app", "no application name provided"), ""

    before = appidentity.snapshot()
    raw_res = _invoke_handler("open_app", {"app_name": app_name}, handlers, player=player)

    # Already running and focused?
    if raw_res.lower().startswith("status=done"):
        ok_f, title = _window_ops.focus_window_verified(app_name, timeout_s=1.2)
        if not ok_f:
            time.sleep(0.3)
        return True, raw_res, title or app_name

    # Wait for the new process/window to actually appear before step 2 runs.
    appeared = appidentity.wait_for_launch(app_name, before, timeout=timeout_s)
    if appeared is not None:
        time.sleep(0.45)  # give window frame + UI thread a moment to render
        ok_f, title = _window_ops.focus_window_verified(app_name, timeout_s=2.0)
        label = title or appeared.label or app_name
        return True, outcome.done("open_app", app=app_name, matched=label, focused=ok_f, verified=True), label

    # Fallback: maybe a window opened under a different title/process (e.g. Store app).
    ok_f, title = _window_ops.focus_window_verified(app_name, timeout_s=2.0)
    if ok_f:
        return True, outcome.done("open_app", app=app_name, matched=title, focused=True, verified=True), title

    return False, raw_res, app_name


def _plan_steps_with_ai(instruction: str) -> list[dict[str, Any]]:
    """Decompose a general multi-step natural-language instruction into tool steps."""
    from core import gemini

    prompt = f"""Break the user's request into a strict, ordered list of executable desktop actions.
User request: "{instruction}"

Available tools and exact parameter names:
1. "open_app": {{"app_name": "<real app name, e.g. Notepad, Paint, Chrome>"}}
   (Our runner automatically waits until the app opens and is focused before running the next step.)
2. "computer_settings":
   - window state (auto-falls back to clicking title bar button with mouse if direct command fails):
     {{"action": "minimize" | "maximize" | "restore", "app_name": "<app name>"}}
   - volume/brightness/media/shortcuts:
     {{"action": "volume_set"|"volume_up"|"volume_down"|"mute"|"unmute"|"brightness_set"|"save"|"new_tab"|"close_window"|"press_key"|"type_text"|"scroll_up"|"scroll_down", "value": "<val>"}}
3. "computer_control":
   - typing into focused editor: {{"action": "type", "text": "<exact text>"}}
   - clicking visible button/link/icon: {{"action": "screen_click", "description": "<element>"}}
   - double/right click: {{"action": "screen_double_click"|"screen_right_click", "description": "<element>"}}
   - drawing ANY subject on an open canvas like Paint: {{"action": "draw_on_canvas", "description": "<subject to draw>"}}
   - drawing a geometric shape: {{"action": "draw_shape", "shape": "circle|rect|triangle|star|line|ellipse", "x": ..., "y": ..., "width": ..., "height": ...}}
   - mouse drag path: {{"action": "drag_path", "points": "x1,y1;x2,y2;...", "smooth": true}}
   - hotkey / single key: {{"action": "hotkey", "keys": "ctrl+s"}} or {{"action": "press", "key": "enter"}}
   - wait: {{"action": "wait", "seconds": 0.5}}
   - close app: {{"action": "close_app", "app_name": "<app name>"}}

Rules:
- Include EVERY requested step in exact chronological order.
- Never stop after opening an app if the user also asked to maximize, minimize, type, click, draw, save, etc.
- Keep each step minimal and self-contained.
- Return ONLY valid JSON with no markdown:
{{"steps": [{{"tool": "...", "args": {{...}}, "label": "short step summary"}}]}}"""

    data = gemini.as_json(prompt, tier=gemini.SMART, timeout_ms=20_000)
    if not isinstance(data, dict):
        return []
    steps = data.get("steps")
    if not isinstance(steps, list):
        return []
    clean = []
    for st in steps[:_MAX_STEPS]:
        if isinstance(st, dict) and st.get("tool"):
            clean.append({
                "tool": str(st["tool"]).strip(),
                "args": dict(st.get("args") or {}),
                "label": str(st.get("label") or st["tool"]).strip(),
            })
    return clean


def _attempt_mouse_recovery(
    step: dict[str, Any],
    error_text: str,
    last_app: str,
    handlers: dict[str, Callable[..., str]],
    player=None,
) -> tuple[bool, str]:
    """Automatic mouse/keyboard fallback when a step fails or is unverified."""
    from actions import _window_ops

    tool = step.get("tool", "")
    args = step.get("args") or {}
    action = str(args.get("action") or "").lower().strip()

    # Window state fallback -> guaranteed mouse title-bar button attempt.
    if tool == "computer_settings" and action in ("minimize", "maximize", "restore"):
        target = str(args.get("app_name") or args.get("target") or last_app or "").strip()
        res = _window_ops.set_window_state(action, target_name=target, allow_mouse_fallback=True)
        if res.get("ok") and res.get("verified"):
            return True, f"Recovered via {res.get('method')} on '{res.get('title')}'"
        return False, res.get("error") or error_text

    # Typing fallback -> refocus last opened app, click editor center, paste/type via smart_type.
    if (tool == "computer_control" and action in ("type", "smart_type")) or (
        tool == "computer_settings" and action == "type_text"
    ):
        text = str(args.get("text") or args.get("value") or "")
        if text:
            if last_app:
                _window_ops.focus_window_verified(last_app, timeout_s=1.5)
                time.sleep(0.2)
            # Click inside the active window's text area so cursor has focus.
            try:
                from core import screenview
                view = screenview.look(budget_s=1.2, allow_ocr=False)
                if view is not None:
                    wl, wt, ww, wh = view.window_rect
                    if ww >= 150 and wh >= 150 and not (view.pid and screenview.is_own_pid(view.pid)):
                        _invoke_handler(
                            "computer_control",
                            {"action": "click", "x": int(wl + ww * 0.5), "y": int(wt + wh * 0.5)},
                            handlers,
                            player=player,
                        )
                        time.sleep(0.15)
            except Exception:
                pass
            r = _invoke_handler(
                "computer_control",
                {"action": "smart_type", "text": text, "clear_first": False},
                handlers,
                player=player,
            )
            ok, _ = _is_step_ok(r)
            return ok, r

    # Explicit fallback dict provided on the step.
    fb = step.get("fallback")
    if isinstance(fb, dict) and fb.get("tool"):
        r = _invoke_handler(str(fb["tool"]), dict(fb.get("args") or {}), handlers, player=player)
        ok, _ = _is_step_ok(r)
        return ok, r

    return False, error_text


def run_steps(
    parameters: dict | None = None,
    response=None,
    player=None,
    session_memory=None,
) -> str:
    """Execute a complete multi-step desktop instruction with tracking & recovery."""
    from actions import _window_ops

    params = dict(parameters or {})
    raw_steps = params.get("steps")
    instruction = str(params.get("instruction") or params.get("task") or "").strip()

    steps: list[dict[str, Any]] = []
    if isinstance(raw_steps, str):
        try:
            raw_steps = json.loads(raw_steps)
        except Exception:
            raw_steps = None
    if isinstance(raw_steps, list):
        for item in raw_steps[:_MAX_STEPS]:
            if isinstance(item, dict) and item.get("tool"):
                steps.append({
                    "tool": str(item["tool"]).strip(),
                    "args": dict(item.get("args") or {}),
                    "label": str(item.get("label") or item["tool"]).strip(),
                    "wait_after": float(item.get("wait_after", 0.0) or 0.0),
                    "fallback": item.get("fallback"),
                })

    if not steps and instruction:
        steps = _plan_steps_with_ai(instruction)

    if not steps:
        return outcome.failed(
            "run_steps",
            "no steps could be planned — provide either 'steps' or a clear 'instruction'",
        )

    handlers = _load_handlers()
    tracker = [
        {"index": i + 1, "label": st["label"], "status": "pending", "detail": ""}
        for i, st in enumerate(steps)
    ]
    last_app = ""
    completed = 0
    failed = 0

    for i, st in enumerate(steps):
        tool = st["tool"]
        args = dict(st["args"])
        label = st["label"]
        tracker[i]["status"] = "running"
        _log(player, f"Step {i + 1}/{len(steps)}: {label}")

        # Propagate last opened app into window actions that didn't specify one.
        if tool == "computer_settings" and str(args.get("action") or "").lower() in ("minimize", "maximize", "restore"):
            if not (args.get("app_name") or args.get("target") or args.get("window")) and last_app:
                args["app_name"] = last_app

        # Ensure typing / drawing / shortcuts target the app just opened.
        if last_app and tool == "computer_control" and str(args.get("action") or "").lower() in (
            "type", "smart_type", "draw_on_canvas", "draw", "draw_shape", "drag_path", "draw_stroke"
        ):
            _window_ops.focus_window_verified(last_app, timeout_s=1.2)
            time.sleep(0.2)

        if tool == "open_app":
            ok, res, resolved = _execute_open_app_sync(args, handlers, player=player)
            if resolved:
                last_app = resolved
            unverified = False
        else:
            res = _invoke_handler(tool, args, handlers, player=player)
            ok, unverified = _is_step_ok(res)

        if not ok:
            _log(player, f"Step {i + 1} needs recovery — trying mouse/keyboard fallback…")
            rec_ok, rec_res = _attempt_mouse_recovery(
                {"tool": tool, "args": args, "fallback": st.get("fallback")},
                res,
                last_app,
                handlers,
                player=player,
            )
            if rec_ok:
                ok = True
                unverified = False
                res = rec_res
            else:
                res = f"{res} | recovery failed: {rec_res}"

        if ok:
            tracker[i]["status"] = "done"
            tracker[i]["detail"] = str(res)[:120]
            completed += 1
        else:
            tracker[i]["status"] = "unverified" if unverified else "failed"
            tracker[i]["detail"] = str(res)[:120]
            failed += 1

        wait_after = st.get("wait_after", 0.0)
        if wait_after > 0:
            time.sleep(min(5.0, float(wait_after)))
        elif i + 1 < len(steps):
            time.sleep(0.25)

    lines = [
        f"Multi-step summary: {completed}/{len(steps)} completed"
        + (f", {failed} failed/unverified" if failed else "")
        + ":"
    ]
    for item in tracker:
        lines.append(f"  {item['index']}. [{item['status']}] {item['label']} — {item['detail']}")

    summary = "\n".join(lines)
    if failed == 0:
        return outcome.done("run_steps", completed=completed, total=len(steps), verified=True) + "\n" + summary
    if completed > 0:
        return outcome.unverified("run_steps", f"{completed} of {len(steps)} steps completed", completed=completed, total=len(steps)) + "\n" + summary
    return outcome.failed("run_steps", f"0 of {len(steps)} steps completed") + "\n" + summary


TOOL = {
    "name": "run_steps",
    "description": (
        "Executes a COMPLETE multi-step desktop instruction sequentially with "
        "step tracking, waiting for launched apps to open and focus, outcome "
        "verification, and automatic mouse/keyboard fallback if any step fails. "
        "USE THIS whenever the user gives 2 or more desktop actions in one "
        "request — e.g. 'Open Notepad, maximize it, and write Hello World in it', "
        "'Open Paint and draw an elephant', 'Focus Chrome, open a new tab, and "
        "save the page'. Pass either 'instruction' (the full user request) or "
        "an ordered JSON list in 'steps' ([{\"tool\", \"args\", \"label\"}, ...]). "
        "Never stop after just opening the app when the user asked for follow-up actions."
    ),
    "brief": (
        "Runs multi-step desktop instructions in order (waits for apps, tracks steps, verifies, auto-falls back to mouse on failure)."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "instruction": {
                "type": "STRING",
                "description": "The full multi-step user request (auto-planned into sequential steps)."
            },
            "steps": {
                "type": "STRING",
                "description": "Optional explicit JSON array of steps: [{\"tool\": \"open_app|computer_settings|computer_control|desktop_control\", \"args\": {...}, \"label\": \"...\"}]."
            }
        },
        "required": []
    },
    "handler": run_steps,
}
