"""Standalone always-on-top Concept A (Obsidian Glass Orb) desktop companion.

Run with ``python main.py --desktop-companion``. The main app launches this as
a detached process so the orb stays on the desktop even after the HUD closes.
When POWER is closed and voice wake is ready, saying "Hello Power" pulses the
orb and launches POWER automatically.
"""
from __future__ import annotations

import math
import subprocess
import sys
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QLockFile, QPoint, QSettings, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QCursor, QPainter
from PyQt6.QtWidgets import QApplication, QMenu, QWidget

from core.wake_word import (
    SAMPLE_RATE as WAKE_SAMPLE_RATE,
    WAKE_PHRASE,
    WakeWordDetector,
    install_and_download as wake_install,
    is_ready as wake_is_ready,
)
from gui.companion import MiniCompanion, ObsidianOrb


BASE_DIR = Path(__file__).resolve().parent.parent

# Compact orb radii (px) — Extra Small is a crisp 26 px Siri jewel.
_SIZES = {"Extra Small": 13.0, "Small": 18.0, "Medium": 23.0, "Large": 30.0}


class _VoiceWakeController:
    """Owns the mic stream + WakeWordDetector off the Qt UI thread."""

    def __init__(self, on_wake) -> None:
        self._on_wake = on_wake
        self._lock = threading.Lock()
        self._detector: WakeWordDetector | None = None
        self._stream = None
        self._running = False
        self._busy = False

    @property
    def active(self) -> bool:
        return self._running

    def start_async(self) -> None:
        if self._running or self._busy:
            return
        self._busy = True
        threading.Thread(target=self._start, daemon=True, name="OrbWakeStart").start()

    def stop_async(self) -> None:
        if not self._running and self._stream is None and self._detector is None:
            return
        threading.Thread(target=self.stop, daemon=True, name="OrbWakeStop").start()

    def _start(self) -> None:
        try:
            with self._lock:
                if self._running:
                    return
                if not wake_is_ready():
                    return
                import sounddevice as sd

                det = WakeWordDetector(
                    on_detect=self._on_wake,
                    logger=lambda m: print(f"[OrbWake] {m}", file=sys.stderr),
                )
                if not det.start():
                    return

                def _cb(indata, _frames, _time_info, _status) -> None:
                    det.feed(indata)

                stream = sd.InputStream(
                    samplerate=WAKE_SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                    blocksize=2048,
                    callback=_cb,
                )
                stream.start()
                self._detector = det
                self._stream = stream
                self._running = True
        except Exception as exc:
            print(f"[OrbWake] Could not start microphone listener: {exc}", file=sys.stderr)
            self._cleanup_locked()
        finally:
            self._busy = False

    def stop(self) -> None:
        with self._lock:
            self._cleanup_locked()

    def _cleanup_locked(self) -> None:
        self._running = False
        stream, self._stream = self._stream, None
        det, self._detector = self._detector, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        if det is not None:
            try:
                det.stop()
            except Exception:
                pass


class DesktopCompanion(QWidget):
    """Always-on sleek obsidian glass orb with Siri-smooth motion & voice wake."""

    _wake_sig = pyqtSignal()
    _install_done_sig = pyqtSignal(bool, str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("POWER Orb")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)

        self._settings = QSettings("MarkLVII", "JARVISCompanion")
        self._orb = ObsidianOrb()
        self._size_name = str(self._settings.value("orb_size", "Medium"))
        if self._size_name not in _SIZES:
            self._size_name = "Medium"
        self._radius = _SIZES[self._size_name]
        self._resize_for_orb()

        self._voice_wake_enabled = bool(self._settings.value("voice_wake_enabled", True, type=bool))
        self._installing_wake = False
        self._wake_flash_until = 0.0
        self._launch_cooldown_until = 0.0
        self._last_app_running = False
        self._last_app_seen = 0.0
        self._wake_sig.connect(self._on_wake_phrase)
        self._install_done_sig.connect(self._on_wake_install_done)
        self._voice = _VoiceWakeController(on_wake=self._wake_sig.emit)

        self._state, self._live_level, self._app_running = MiniCompanion.read_live_info()
        self._last_app_running = self._app_running
        if self._app_running:
            self._last_app_seen = time.monotonic()
        self._last_step = time.monotonic()
        self._last_state_read = 0.0
        self._last_wake_check = 0.0
        self._drag_offset: QPoint | None = None
        self._last_drag_pos: QPoint | None = None
        self._dragged = False

        self._restore_position()
        self._update_tooltip()

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)  # ~60 FPS for silky Siri-like animation

    def _update_tooltip(self) -> None:
        if self._installing_wake:
            self.setToolTip(f'POWER — downloading "{WAKE_PHRASE}" voice model…')
        elif self._app_running:
            self.setToolTip("POWER — running (click to pulse, drag to move)")
        elif not self._voice_wake_enabled:
            self.setToolTip(f'POWER — right-click to enable "{WAKE_PHRASE}"')
        elif not wake_is_ready():
            self.setToolTip(f'POWER — right-click to set up "{WAKE_PHRASE}" voice wake')
        else:
            self.setToolTip(f'POWER — say "{WAKE_PHRASE}" or double-click to open')

    def _restore_position(self) -> None:
        point = self._settings.value("position")
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        if isinstance(point, QPoint) and area.adjusted(4, 4, -4, -4).contains(point):
            self.move(point)
        else:
            self.move(area.right() - self.width() - 18, area.bottom() - self.height() - 18)

    def _manage_voice_wake(self, now: float) -> None:
        if now - self._last_wake_check < 0.8:
            return
        self._last_wake_check = now

        if self._app_running:
            self._last_app_seen = now
            if self._voice.active:
                self._voice.stop_async()
            return

        # Wait briefly after app closes / launch request before reclaiming mic.
        if now < self._launch_cooldown_until or (now - self._last_app_seen) < 3.0 and self._last_app_seen > 0:
            return

        if self._voice_wake_enabled and not self._installing_wake and wake_is_ready():
            if not self._voice.active:
                self._voice.start_async()
        elif self._voice.active:
            self._voice.stop_async()

    def _on_wake_phrase(self) -> None:
        now = time.monotonic()
        if self._app_running or now < self._launch_cooldown_until:
            return
        self._launch_cooldown_until = now + 8.0
        self._wake_flash_until = now + 3.2
        self._orb.trigger_pulse()
        self._voice.stop_async()
        self._open_jarvis()

    def _on_wake_install_done(self, ok: bool, msg: str) -> None:
        self._installing_wake = False
        if ok:
            self._voice_wake_enabled = True
            self._settings.setValue("voice_wake_enabled", True)
            self._orb.trigger_pulse()
            self._last_wake_check = 0.0
        else:
            print(f"[OrbWake] {msg}", file=sys.stderr)
        self._update_tooltip()

    def _start_wake_install(self) -> None:
        if self._installing_wake:
            return
        self._installing_wake = True
        self._update_tooltip()

        def _worker() -> None:
            ok, msg = wake_install(logger=lambda m: print(f"[OrbWake] {m}", file=sys.stderr))
            self._install_done_sig.emit(ok, msg)

        threading.Thread(target=_worker, daemon=True, name="OrbWakeInstall").start()

    def _toggle_voice_wake(self, checked: bool) -> None:
        self._voice_wake_enabled = bool(checked)
        self._settings.setValue("voice_wake_enabled", self._voice_wake_enabled)
        if not self._voice_wake_enabled:
            self._voice.stop_async()
        else:
            self._last_wake_check = 0.0
        self._update_tooltip()

    def _update_cursor_parallax(self) -> None:
        if self._drag_offset is not None:
            return
        cursor = QCursor.pos()
        center = self.frameGeometry().center()
        dx = cursor.x() - center.x()
        dy = cursor.y() - center.y()
        dist = math.hypot(dx, dy)
        reach = 260.0
        if dist < reach and dist > 1.0:
            strength = 1.0 - (dist / reach) ** 1.4
            self._orb.set_gaze((dx / reach) * 1.8 * strength, (dy / reach) * 1.8 * strength)
        else:
            self._orb.set_gaze(0.0, 0.0)

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(0.05, max(0.0, now - self._last_step))
        self._last_step = now

        if now - self._last_state_read >= 0.04:
            self._state, self._live_level, self._app_running = MiniCompanion.read_live_info()
            self._last_state_read = now
            if self._app_running != self._last_app_running:
                self._last_app_running = self._app_running
                self._update_tooltip()

        self._manage_voice_wake(now)

        draw_state = self._state
        level = self._live_level
        if not self._app_running and now < self._wake_flash_until:
            draw_state = "LISTENING"
            level = 0.42 + 0.22 * abs(math.sin(now * 9.0))
        elif draw_state == "SPEAKING" and level < 0.05:
            # Smooth rhythmic vocal pulse fallback so the orb visibly breathes while speaking.
            level = 0.30 + 0.28 * abs(math.sin(now * 7.8)) * (0.65 + 0.35 * abs(math.cos(now * 3.1)))

        speaking = draw_state == "SPEAKING"
        muted = draw_state == "MUTED"

        self._update_cursor_parallax()
        self._orb.step(dt, draw_state, speaking, muted, level)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._orb.paint(painter, self.width() / 2.0, self.height() / 2.0, self._radius)
        painter.end()

    def enterEvent(self, event) -> None:
        self._orb.set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._orb.set_hovered(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._last_drag_pos = event.globalPosition().toPoint()
            self._dragged = False
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._show_menu(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            gp = event.globalPosition().toPoint()
            pos = gp - self._drag_offset
            if self._last_drag_pos is not None:
                delta = gp - self._last_drag_pos
                self._orb.set_drag_velocity(float(delta.x()), float(delta.y()))
            self._last_drag_pos = gp
            if (pos - self.pos()).manhattanLength() > 3:
                self._dragged = True
                self._orb.set_moving(True)
            self.move(pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            self._last_drag_pos = None
            self._orb.set_moving(False)
            if self._dragged:
                self._settings.setValue("position", self.pos())
            else:
                self._orb.trigger_pulse()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._orb.trigger_pulse()
            self._open_jarvis()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _show_menu(self, point: QPoint) -> None:
        menu = QMenu(self)
        menu.addAction("Open POWER", self._open_jarvis)
        if wake_is_ready():
            wake_act = QAction(f'Listen for "{WAKE_PHRASE}"', menu)
            wake_act.setCheckable(True)
            wake_act.setChecked(self._voice_wake_enabled)
            wake_act.toggled.connect(self._toggle_voice_wake)
            menu.addAction(wake_act)
        elif self._installing_wake:
            busy_act = QAction(f'Setting up "{WAKE_PHRASE}"…', menu)
            busy_act.setEnabled(False)
            menu.addAction(busy_act)
        else:
            menu.addAction(f'Set up "{WAKE_PHRASE}" voice wake…', self._start_wake_install)
        size_menu = menu.addMenu("Orb size")
        for name, radius in _SIZES.items():
            action = QAction(name, size_menu)
            action.setCheckable(True)
            action.setChecked(name == self._size_name)
            action.triggered.connect(lambda _checked=False, n=name, r=radius: self._set_size(n, r))
            size_menu.addAction(action)
        menu.addSeparator()
        menu.addAction("Quit Orb", QApplication.quit)
        menu.exec(point)

    def _set_size(self, name: str, radius: float) -> None:
        center = self.frameGeometry().center()
        self._size_name = name
        self._radius = radius
        self._settings.setValue("orb_size", name)
        self._resize_for_orb()
        self.move(center.x() - self.width() // 2, center.y() - self.height() // 2)
        self.update()

    def _resize_for_orb(self) -> None:
        # Generous padding so the orb can expand up to ~1.42x while speaking + emit ripples without clipping.
        dim = max(64, int(math.ceil(self._radius * 4.2)))
        self.resize(dim, dim)

    def _focus_existing_power(self) -> bool:
        """If POWER's main window is already open, raise/focus it instead of spawning a duplicate."""
        if sys.platform != "win32":
            return False
        try:
            import win32con
            import win32gui
            found = []
            def _cb(hwnd, _):
                if win32gui.IsWindowVisible(hwnd):
                    t = win32gui.GetWindowText(hwnd) or ""
                    if "POWER" in t and "MARK LVII" in t:
                        found.append(hwnd)
                return True
            win32gui.EnumWindows(_cb, None)
            if found:
                hwnd = found[0]
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(hwnd)
                return True
        except Exception:
            pass
        return False

    def _open_jarvis(self) -> None:
        if self._app_running or MiniCompanion.is_app_running():
            if self._focus_existing_power():
                return
            if self._app_running:
                return
        log_path = BASE_DIR / "reports" / "jarvis-companion.log"
        try:
            (BASE_DIR / "reports").mkdir(parents=True, exist_ok=True)
            log = open(log_path, "a", encoding="utf-8", errors="replace")
            if getattr(sys, "frozen", False):
                command = [sys.executable]
            else:
                command = [sys.executable, str(BASE_DIR / "main.py")]
            kwargs = {
                "cwd": str(BASE_DIR),
                "stdin": subprocess.DEVNULL,
                "stdout": log,
                "stderr": subprocess.STDOUT,
                "close_fds": True,
            }
            if sys.platform == "win32":
                kwargs["creationflags"] = (
                    subprocess.CREATE_NO_WINDOW
                    | subprocess.DETACHED_PROCESS
                    | subprocess.CREATE_NEW_PROCESS_GROUP
                )
            else:
                kwargs["start_new_session"] = True
            subprocess.Popen(command, **kwargs)
            log.close()
        except Exception as exc:
            print(f"[Companion] Could not open POWER: {exc}", file=sys.stderr)

    def closeEvent(self, event) -> None:
        try:
            self._timer.stop()
        except Exception:
            pass
        try:
            self._voice.stop()
        except Exception:
            pass
        super().closeEvent(event)


def run() -> None:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("POWER Orb")
    lock_path = MiniCompanion.state_file().with_suffix(".lock")
    lock = QLockFile(str(lock_path))
    lock.setStaleLockTime(30_000)
    if not lock.tryLock(0):
        return
    window = DesktopCompanion()
    window.show()
    app.exec()
    lock.unlock()


if __name__ == "__main__":
    run()
