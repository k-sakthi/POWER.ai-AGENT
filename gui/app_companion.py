"""App-only Concept C (Pebble Visor Pod) companion window.

Owned by ``MainWindow`` so it appears only after the POWER app starts and
closes automatically when the app exits. Reads live state and smoothed audio
amplitude directly in-process at 60 FPS for zero-latency Siri-smooth motion.
"""
from __future__ import annotations

import math
import time

from PyQt6.QtCore import QPoint, QSettings, Qt, QTimer
from PyQt6.QtGui import QAction, QCursor, QPainter
from PyQt6.QtWidgets import QApplication, QMenu, QWidget

from gui.companion import PebblePod


# Compact pebble widths (px).
_SIZES = {"Small": 38.0, "Medium": 48.0, "Large": 60.0}


class PebblePodWindow(QWidget):
    """Floating matte-graphite visor pod that runs only while POWER is open."""

    def __init__(self, main_window) -> None:
        super().__init__(None)
        self._main = main_window
        self.setWindowTitle("POWER Pod")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setToolTip("POWER — click to say hi, drag to move, double-click to focus")

        self._settings = QSettings("MarkLVII", "JARVISPebblePod")
        self._pod = PebblePod()
        self._size_name = str(self._settings.value("pod_size", "Medium"))
        if self._size_name not in _SIZES:
            self._size_name = "Medium"
        self._pod_width = _SIZES[self._size_name]
        self._resize_for_pod()

        self._last_step = time.monotonic()
        self._drag_offset: QPoint | None = None
        self._last_drag_pos: QPoint | None = None
        self._dragged = False

        self._restore_position()

        # Subtle entrance pulse when the app starts.
        self._pod.trigger_pulse()

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._timer.start(16)  # ~60 FPS

    def _restore_position(self) -> None:
        point = self._settings.value("position")
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        if isinstance(point, QPoint) and area.adjusted(4, 4, -4, -4).contains(point):
            self.move(point)
        else:
            # Sit neatly just to the left of the always-on Obsidian Orb.
            self.move(
                area.right() - self.width() - 96,
                area.bottom() - self.height() - 14,
            )

    def _live_state(self) -> tuple[str, bool, bool, float]:
        hud = getattr(self._main, "hud", None)
        if hud is None:
            return "IDLE", False, False, 0.0
        state = str(getattr(hud, "state", "IDLE") or "IDLE").upper()
        muted = bool(getattr(hud, "muted", False))
        speaking = bool(getattr(hud, "speaking", False)) or state == "SPEAKING"
        level = float(getattr(hud, "_amp_disp", 0.0) or 0.0)
        return state, speaking, muted, level

    def _update_cursor_gaze(self) -> None:
        if self._drag_offset is not None:
            return
        cursor = QCursor.pos()
        center = self.frameGeometry().center()
        dx = cursor.x() - center.x()
        dy = cursor.y() - center.y()
        dist = math.hypot(dx, dy)
        reach = 300.0
        if dist < reach and dist > 1.0:
            strength = 1.0 - (dist / reach) ** 1.35
            self._pod.set_gaze((dx / reach) * 2.0 * strength, (dy / reach) * 2.0 * strength)
        else:
            self._pod.set_gaze(0.0, 0.0)

    def _tick(self) -> None:
        now = time.monotonic()
        dt = min(0.05, max(0.0, now - self._last_step))
        self._last_step = now

        state, speaking, muted, level = self._live_state()
        self._update_cursor_gaze()
        self._pod.step(dt, state, speaking, muted, level)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._pod.paint(painter, self.width() / 2.0, self.height() / 2.0, self._pod_width)
        painter.end()

    def enterEvent(self, event) -> None:
        self._pod.set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._pod.set_hovered(False)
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
                self._pod.set_drag_velocity(float(delta.x()), float(delta.y()))
            self._last_drag_pos = gp
            if (pos - self.pos()).manhattanLength() > 3:
                self._dragged = True
                self._pod.set_moving(True)
            self.move(pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_offset is not None:
            self._drag_offset = None
            self._last_drag_pos = None
            self._pod.set_moving(False)
            if self._dragged:
                self._settings.setValue("position", self.pos())
            else:
                self._pod.trigger_pulse()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pod.trigger_pulse()
            self._focus_main()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _focus_main(self) -> None:
        if self._main is None:
            return
        try:
            self._main.showNormal()
            self._main.raise_()
            self._main.activateWindow()
        except Exception:
            pass

    def _show_menu(self, point: QPoint) -> None:
        menu = QMenu(self)
        menu.addAction("Show POWER Window", self._focus_main)
        size_menu = menu.addMenu("Pod size")
        for name, width in _SIZES.items():
            action = QAction(name, size_menu)
            action.setCheckable(True)
            action.setChecked(name == self._size_name)
            action.triggered.connect(lambda _checked=False, n=name, w=width: self._set_size(n, w))
            size_menu.addAction(action)
        menu.addSeparator()
        menu.addAction("Hide Pod", self.hide)
        menu.exec(point)

    def _set_size(self, name: str, width: float) -> None:
        center = self.frameGeometry().center()
        self._size_name = name
        self._pod_width = width
        self._settings.setValue("pod_size", name)
        self._resize_for_pod()
        self.move(center.x() - self.width() // 2, center.y() - self.height() // 2)
        self.update()

    def _resize_for_pod(self) -> None:
        w = int(math.ceil(self._pod_width * 1.62))
        h = int(math.ceil(self._pod_width * 1.76))
        self.resize(w, h)

    def shutdown(self) -> None:
        try:
            self._timer.stop()
        except Exception:
            pass
        self.close()
