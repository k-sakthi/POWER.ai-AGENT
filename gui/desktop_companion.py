"""Standalone always-on-top POWER pet window.

Run with ``python main.py --desktop-companion``. The main app launches this as
a detached process so the pet can remain visible after the HUD closes.
"""
from __future__ import annotations

import math
import subprocess
import sys
import time
from pathlib import Path

from PyQt6.QtCore import QPoint, QRect, Qt, QTimer, QLockFile, QSettings
from PyQt6.QtGui import QAction, QFont, QPainter, QColor
from PyQt6.QtWidgets import QApplication, QMenu, QWidget

from gui.companion import MiniCompanion
from gui.style import px_font


BASE_DIR = Path(__file__).resolve().parent.parent
_SIZES = {"Small": 0.60, "Medium": 0.78, "Large": 0.96}


class DesktopCompanion(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("POWER")
        self.setWindowFlags(
            Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
            Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setToolTip("POWER — click to wave, drag to move, double-click to open POWER")

        self._settings = QSettings("MarkLVII", "JARVISCompanion")
        self._pet = MiniCompanion()
        self._size_name = str(self._settings.value("size", "Medium"))
        if self._size_name not in _SIZES:
            self._size_name = "Medium"
        self._pet.SCALE = _SIZES[self._size_name]
        self._resize_for_pet()

        self._state = MiniCompanion.read_state()
        self._last_step = time.monotonic()
        self._last_state_read = 0.0
        self._drag_offset: QPoint | None = None
        self._dragged = False

        self._restore_position()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)

    def _restore_position(self) -> None:
        point = self._settings.value("position")
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        if isinstance(point, QPoint) and area.adjusted(8, 8, -8, -8).contains(point):
            self.move(point)
        else:
            self.move(area.right() - self.width() - 26,
                      area.bottom() - self.height() - 54)

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(0.1, max(0.0, now - self._last_step))
        self._last_step = now
        if now - self._last_state_read >= 0.4:
            self._state = MiniCompanion.read_state()
            self._last_state_read = now
        speaking = self._state == "SPEAKING"
        muted = self._state == "MUTED"
        level = (0.25 + 0.2 * abs(math.sin(now * 13))) if speaking else 0.0
        self._pet.step(dt, self._state, speaking, muted, level)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = self._pet.SCALE
        self._pet.paint(painter, self.width() / 2, 4 + 60 * scale)
        painter.setPen(QColor("#ff9baa"))
        painter.setFont(px_font(9, QFont.Weight.Bold, spacing=1.1))
        painter.drawText(QRect(0, int(6 + 120 * scale), self.width(), 16),
                         Qt.AlignmentFlag.AlignCenter, "P O W E R")
        status_y = int(22 + 120 * scale)
        painter.setPen(self._status_color())
        painter.setFont(px_font(7, QFont.Weight.DemiBold, spacing=0.8))
        painter.drawText(QRect(0, status_y, self.width(), 12),
                         Qt.AlignmentFlag.AlignCenter, self._status_label())
        painter.end()

    def enterEvent(self, event) -> None:
        self._pet.set_hovered(True)
        self._pet.wave()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._pet.set_hovered(False)
        self._pet.set_gaze(0, 0)
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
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
            pos = event.globalPosition().toPoint() - self._drag_offset
            if (pos - self.pos()).manhattanLength() > 3:
                self._dragged = True
                self._pet.set_moving(True)
            self.move(pos)
            event.accept()
            return
        self._pet.set_gaze((event.position().x() - self.width() / 2) / 12,
                           (event.position().y() - self.height() / 2) / 18)
        self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            self._pet.set_moving(False)
            if self._dragged:
                self._settings.setValue("position", self.pos())
            else:
                self._pet.wave()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._open_jarvis()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _show_menu(self, point: QPoint) -> None:
        menu = QMenu(self)
        menu.addAction("Open POWER", self._open_jarvis)
        size_menu = menu.addMenu("Companion size")
        for name, scale in _SIZES.items():
            action = QAction(name, size_menu)
            action.setCheckable(True)
            action.setChecked(name == self._size_name)
            action.triggered.connect(lambda _checked=False, n=name, s=scale: self._set_size(n, s))
            size_menu.addAction(action)
        menu.addSeparator()
        menu.addAction("Quit POWER", QApplication.quit)
        menu.exec(point)

    def _set_size(self, name: str, scale: float) -> None:
        self._size_name = name
        self._pet.SCALE = scale
        self._settings.setValue("size", name)
        self._resize_for_pet()
        self.update()

    def _resize_for_pet(self) -> None:
        scale = self._pet.SCALE
        self.resize(int(100 * scale + 24), int(120 * scale + 54))

    def _status_label(self) -> str:
        labels = {"IDLE": "READY", "INITIALISING": "READY", "OFFLINE": "READY",
                  "LISTENING": "LISTENING", "SPEAKING": "SPEAKING",
                  "THINKING": "THINKING", "PROCESSING": "THINKING",
                  "SLEEPING": "RESTING", "MUTED": "MUTED"}
        return labels.get(self._state, "READY")

    def _status_color(self) -> QColor:
        if self._state == "SPEAKING":
            return QColor("#71f7ff")
        if self._state in ("THINKING", "PROCESSING"):
            return QColor("#ffc16b")
        if self._state == "LISTENING":
            return QColor("#9affc6")
        if self._state == "MUTED":
            return QColor("#ff91a0")
        return QColor("#ad7881")

    def _open_jarvis(self) -> None:
        log_path = BASE_DIR / "reports" / "jarvis-companion.log"
        try:
            (BASE_DIR / "reports").mkdir(parents=True, exist_ok=True)
            log = open(log_path, "a", encoding="utf-8", errors="replace")
            if getattr(sys, "frozen", False):
                command = [sys.executable]
            else:
                command = [sys.executable, str(BASE_DIR / "main.py")]
            kwargs = {"cwd": str(BASE_DIR), "stdin": subprocess.DEVNULL,
                      "stdout": log, "stderr": subprocess.STDOUT, "close_fds": True}
            if sys.platform == "win32":
                kwargs["creationflags"] = (subprocess.CREATE_NO_WINDOW |
                                            subprocess.DETACHED_PROCESS |
                                            subprocess.CREATE_NEW_PROCESS_GROUP)
            else:
                kwargs["start_new_session"] = True
            subprocess.Popen(command, **kwargs)
            log.close()
        except Exception as exc:
            print(f"[Companion] Could not open POWER: {exc}", file=sys.stderr)


def run() -> None:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("POWER Companion")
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
