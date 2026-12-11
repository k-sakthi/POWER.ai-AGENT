"""Drawing and state-sharing logic for the red POWER desktop companion."""
from __future__ import annotations

import math
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from getpass import getuser

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen,
    QRadialGradient,
)


class MiniCompanion:
    """Lightweight QPainter character with state-aware expressions and motion."""

    WIDTH = 100.0
    HEIGHT = 120.0
    SCALE = 0.68

    def __init__(self):
        self.phase = 0.0
        self.state = "INITIALISING"
        self.speaking = False
        self.muted = False
        self.level = 0.0
        self.wave_until = 0.0
        self._clock = 0.0
        self.hovered = False
        self.moving = False
        self.gaze_x = 0.0
        self.gaze_y = 0.0

    def set_hovered(self, value: bool) -> None:
        self.hovered = bool(value)

    def set_moving(self, value: bool) -> None:
        self.moving = bool(value)

    def set_gaze(self, x: float, y: float) -> None:
        self.gaze_x = max(-2.0, min(2.0, float(x)))
        self.gaze_y = max(-1.5, min(1.5, float(y)))

    @staticmethod
    def state_file() -> Path:
        """Per-user IPC file shared by the main HUD and detached desktop pet."""
        app_dir = Path(__file__).resolve().parent.parent
        key = hashlib.sha256(f"{app_dir}|{getuser()}".encode("utf-8")).hexdigest()[:12]
        return Path(tempfile.gettempdir()) / f"jarvis_companion_{key}.json"

    @classmethod
    def publish_state(cls, state: str) -> None:
        """Publish a small, non-sensitive UI state snapshot for the pet process."""
        path = cls.state_file()
        temp = path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps({"state": str(state or "IDLE").upper(),
                                        "updated": time.time()}), encoding="utf-8")
            os.replace(temp, path)
        except OSError:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

    @classmethod
    def read_state(cls) -> str:
        """Return the live POWER state, or idle after its process has exited."""
        try:
            data = json.loads(cls.state_file().read_text(encoding="utf-8"))
            if time.time() - float(data.get("updated", 0)) <= 3.5:
                return str(data.get("state") or "IDLE").upper()
        except (OSError, ValueError, TypeError):
            pass
        return "IDLE"

    def step(self, dt: float, state: str, speaking: bool, muted: bool,
             level: float) -> None:
        self._clock += max(0.0, min(0.1, float(dt)))
        self.phase += max(0.0, min(0.1, float(dt)))
        self.state = str(state or "").upper()
        self.speaking = bool(speaking)
        self.muted = bool(muted)
        self.level += (max(0.0, min(1.0, float(level))) - self.level) * 0.32

    def wave(self) -> None:
        self.wave_until = self._clock + 2.2

    def bounds(self, x: float, y: float) -> QRectF:
        w, h = self.WIDTH * self.SCALE, self.HEIGHT * self.SCALE
        return QRectF(x - w / 2, y - h / 2, w, h)

    def paint(self, painter: QPainter, x: float, y: float) -> None:
        scale = self.SCALE
        bob = math.sin(self.phase * 2.3) * 3.6
        talking = self.speaking and not self.muted
        thinking = self.state in ("THINKING", "PROCESSING")
        listening = self.state == "LISTENING" and not self.muted
        sleeping = self.state in ("SLEEPING", "OFFLINE")
        waving = self._clock < self.wave_until
        blink_phase = self._clock % 4.4
        blinking = blink_phase < 0.16
        bob += (abs(math.sin(self.phase * 9.0)) * 3.5 if waving else 0.0)
        bob += (math.sin(self.phase * 15.0) * 4.0 if self.moving else 0.0)
        bob += self.level * 2.5 if talking else 0.0
        if self.hovered:
            bob -= 2.5

        painter.save()
        painter.translate(x - self.WIDTH * scale / 2,
                          y - self.HEIGHT * scale / 2 + bob * scale)
        painter.scale(scale, scale)
        tilt = (math.sin(self.phase * 12) * 5 if waving else
                math.sin(self.phase * 2.5) * 2.2 if self.hovered else
                math.sin(self.phase * 1.3) * 0.8)
        painter.translate(50, 60)
        painter.rotate(tilt)
        painter.translate(-50, -60)

        # Halo color follows POWER's current mood.
        halo = (QColor("#36eaff") if listening else
                QColor("#ffc166") if thinking else
                QColor("#ff4772") if talking or waving or self.hovered else
                QColor("#e9274b"))
        glow = QRadialGradient(50, 58, 58)
        glow.setColorAt(0.0, QColor(halo.red(), halo.green(), halo.blue(),
                                    95 if self.hovered or waving else 62))
        glow.setColorAt(1.0, QColor(255, 35, 75, 0))
        painter.setPen(QPen(Qt.PenStyle.NoPen))
        painter.setBrush(QBrush(glow))
        painter.drawEllipse(QPointF(50, 59), 58, 58)

        # Listening sends out soft sonar rings; thinking gets a rotating spark.
        if listening:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for i in range(3):
                radius = 43 + ((self.phase * 18 + i * 12) % 24)
                alpha = int(125 * (1 - (radius - 43) / 24))
                painter.setPen(QPen(QColor(80, 237, 255, max(0, alpha)), 1.4))
                painter.drawArc(QRectF(50 - radius, 47 - radius,
                                       2 * radius, 2 * radius),
                                25 * 16, 130 * 16)
                painter.drawArc(QRectF(50 - radius, 47 - radius,
                                       2 * radius, 2 * radius),
                                205 * 16, 130 * 16)
        elif thinking:
            angle = self.phase * 2.8
            sx, sy = 50 + math.cos(angle) * 48, 44 + math.sin(angle) * 39
            painter.setPen(QPen(QColor("#ffc166"), 1.5))
            painter.setBrush(QColor("#ffe0a6"))
            painter.drawEllipse(QPointF(sx, sy), 2.3, 2.3)
        elif talking:
            for side in (-1, 1):
                for i in range(3):
                    bar_h = 3 + self.level * 9 * abs(math.sin(self.phase * 15 + i))
                    bx = 9 + i * 4 if side < 0 else 79 + i * 4
                    painter.setPen(QPen(QColor(113, 247, 255, 185), 1))
                    painter.drawLine(QPointF(bx, 45 - bar_h / 2),
                                     QPointF(bx, 45 + bar_h / 2))

        # Stubby feet and arms give POWER the compact mini-robot silhouette.
        for cx, phase in ((42, 0.0), (60, math.pi)):
            painter.save()
            painter.translate(cx, 98)
            angle = math.sin(self.phase * 15 + phase) * 17 if self.moving else 0
            painter.rotate(angle)
            self._rounded(painter, QRectF(-7, -1, 14, 17), QColor("#a91834"), 4)
            self._rounded(painter, QRectF(-10, 10, 18, 7), QColor("#f34360"), 2)
            painter.restore()

        # The raised arm has a broad, unmistakable wave when clicked.
        painter.save()
        painter.translate(69, 79)
        if waving:
            painter.rotate(-132 + math.sin(self.phase * 15) * 17)
        self._rounded(painter, QRectF(0, -3, 12, 29), QColor("#b31937"), 4)
        self._rounded(painter, QRectF(1, 20, 12, 10), QColor("#ff536c"), 3)
        painter.restore()
        painter.save()
        painter.translate(19, 79)
        painter.rotate(8 + math.sin(self.phase * 2.3) * 4)
        self._rounded(painter, QRectF(-1, -3, 12, 29), QColor("#b31937"), 4)
        self._rounded(painter, QRectF(-2, 20, 12, 10), QColor("#ff536c"), 3)
        painter.restore()

        # Sculpted, tapered armor body with shoulder plates and a pulsing core.
        body_grad = QLinearGradient(28, 67, 72, 108)
        body_grad.setColorAt(0.0, QColor("#ff7c8c"))
        body_grad.setColorAt(0.30, QColor("#f44360"))
        body_grad.setColorAt(0.72, QColor("#ca2443"))
        body_grad.setColorAt(1.0, QColor("#74152c"))
        torso = QPainterPath()
        torso.moveTo(32, 69)
        torso.cubicTo(36, 65, 64, 65, 68, 69)
        torso.lineTo(74, 94)
        torso.cubicTo(74, 102, 67, 107, 60, 108)
        torso.lineTo(40, 108)
        torso.cubicTo(33, 107, 26, 102, 26, 94)
        torso.closeSubpath()
        painter.setPen(QPen(QColor("#ff9aa4"), 1.8))
        painter.setBrush(QBrush(body_grad))
        painter.drawPath(torso)

        # Shoulder armor caps with a bright top edge.
        self._rounded(painter, QRectF(21, 72, 18, 15), QColor("#f84e68"), 6,
                      QColor("#ff9aa4"), 1.2)
        self._rounded(painter, QRectF(61, 72, 18, 15), QColor("#f84e68"), 6,
                      QColor("#ff9aa4"), 1.2)
        self._rounded(painter, QRectF(24, 75, 5, 3), QColor("#ffd1d5"), 1.5)
        self._rounded(painter, QRectF(71, 75, 5, 3), QColor("#ffd1d5"), 1.5)

        # Chest plate tapers into a segmented waist instead of a plain block.
        chest = QPainterPath()
        chest.moveTo(37, 73)
        chest.lineTo(63, 73)
        chest.lineTo(67, 90)
        chest.lineTo(61, 96)
        chest.lineTo(39, 96)
        chest.lineTo(33, 90)
        chest.closeSubpath()
        self._rounded(painter, QRectF(32, 72, 36, 24), QColor("#a91e39"), 7,
                      QColor(255, 164, 174, 190), 1)
        painter.setPen(QPen(QColor("#ff7689"), 1))
        painter.setBrush(QColor("#d72a49"))
        painter.drawPath(chest)
        painter.setPen(QPen(QColor(255, 210, 215, 170), 1.1))
        painter.drawLine(QPointF(37, 76), QPointF(43, 76))
        painter.drawLine(QPointF(57, 76), QPointF(63, 76))

        # Reactive reactor jewel: its glow breathes while listening or speaking.
        core_pulse = (1 + 0.18 * abs(math.sin(self.phase * 8))) if listening or talking else 1
        core_r = 5.8 * core_pulse
        painter.setPen(QPen(QColor("#ff9aa7"), 1.2))
        painter.setBrush(QColor("#74162f"))
        painter.drawEllipse(QPointF(50, 86), 8.2, 8.2)
        painter.setPen(QPen(QColor("#ffd2d8"), 1.1))
        painter.setBrush(QColor("#62f2ff" if listening or talking else "#ffb1bb"))
        painter.drawEllipse(QPointF(50, 86), core_r, core_r)
        painter.setPen(QPen(QColor(255, 255, 255, 205), 1.2))
        painter.setBrush(QColor("#dfffff"))
        painter.drawEllipse(QPointF(48, 84), 1.5, 1.5)

        # Waist vents and belt light complete the layered body design.
        self._rounded(painter, QRectF(38, 98, 24, 5), QColor("#75162e"), 2.5)
        for i in range(3):
            self._rounded(painter, QRectF(42 + i * 6, 99, 3, 2),
                          QColor("#ff91a0" if self.moving or talking else "#d64a60"), 1)

        # Pixel-like cloud helmet, echoing the reference's tiny rounded bot.
        self._rounded(painter, QRectF(10, 28, 22, 25), QColor("#b51b39"), 9)
        self._rounded(painter, QRectF(68, 28, 22, 25), QColor("#b51b39"), 9)
        self._rounded(painter, QRectF(20, 16, 60, 48), QColor("#cf2442"), 15,
                      QColor("#ff8794"), 2)
        self._rounded(painter, QRectF(29, 8, 42, 20), QColor("#ed3655"), 9)
        self._rounded(painter, QRectF(37, 5, 27, 17), QColor("#f84a64"), 8)
        self._rounded(painter, QRectF(16, 29, 15, 20), QColor("#e33150"), 7)
        self._rounded(painter, QRectF(69, 29, 15, 20), QColor("#e33150"), 7)
        self._rounded(painter, QRectF(23, 20, 54, 40), QColor("#a91e39"), 11)
        self._rounded(painter, QRectF(31, 16, 34, 3), QColor(255, 205, 211, 125), 1.5)

        # Wide dark screen with the same terminal-like cyan face language.
        self._rounded(painter, QRectF(25, 26, 50, 29), QColor("#210e1b"), 8,
                      QColor(255, 147, 163, 190), 1.2)
        cyan = QColor("#71f7ff")
        painter.save()
        painter.translate(self.gaze_x, self.gaze_y)
        if sleeping or blinking:
            painter.setPen(QPen(QColor(113, 247, 255, 210), 2.4))
            painter.drawLine(QPointF(36, 41), QPointF(43, 41))
            painter.drawLine(QPointF(59, 41), QPointF(66, 41))
            self._rounded(painter, QRectF(47, 47, 7, 2), QColor("#40dce9"), 1)
        elif thinking:
            for i in range(3):
                alpha = 70 if int(self._clock * 5) % 3 == i else 255
                self._rounded(painter, QRectF(38 + i * 12, 37, 5, 5),
                              QColor(113, 247, 255, alpha), 2)
            self._rounded(painter, QRectF(47, 47, 7, 2), QColor("#40dce9"), 1)
        elif talking:
            for i in range(4):
                bar_h = 3 + self.level * 7 * abs(math.sin(self.phase * 17 + i * 0.8))
                self._rounded(painter, QRectF(35 + i * 9, 45 - bar_h, 5, bar_h),
                              cyan, 2)
        else:
            # The chevron and blinking cursor make the visor lively while idle.
            painter.setPen(QPen(cyan, 3.0, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawLine(QPointF(36, 35), QPointF(43, 41))
            painter.drawLine(QPointF(43, 41), QPointF(36, 47))
            if listening:
                self._rounded(painter, QRectF(59, 38, 7, 6), cyan, 2)
                self._rounded(painter, QRectF(48, 47, 8, 2.5), cyan, 1)
            else:
                self._rounded(painter, QRectF(58, 41, 9, 2.5), cyan, 1)
        painter.restore()

        # Tiny antenna light responds to the current assistant state.
        antenna = (QColor("#ffb24a") if thinking else
                   QColor("#71f7ff") if talking or listening else QColor("#ff9baa"))
        painter.setPen(QPen(QColor("#a91c39"), 3, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(50, 12), QPointF(50, 6))
        painter.setPen(QPen(QColor(255, 255, 255, 150), 1))
        painter.setBrush(antenna)
        painter.drawEllipse(QPointF(50, 5), 3.2, 3.2)

        # Small state sparks make a wave or hover feel like a response.
        if waving or self.hovered:
            spark_alpha = 155 + int(90 * abs(math.sin(self.phase * 9)))
            painter.setPen(QPen(QColor(255, 131, 151, spark_alpha), 1.8))
            for sx, sy, r in ((13, 21, 2), (86, 60, 2.5), (18, 67, 1.7)):
                painter.drawLine(QPointF(sx - r, sy), QPointF(sx + r, sy))
                painter.drawLine(QPointF(sx, sy - r), QPointF(sx, sy + r))

        painter.restore()

    @staticmethod
    def _rounded(painter: QPainter, rect: QRectF, color, radius: float,
                 outline=None, outline_width: float = 1.0) -> None:
        painter.setBrush(color if isinstance(color, QBrush) else QBrush(color))
        if outline is None:
            painter.setPen(QPen(Qt.PenStyle.NoPen))
        else:
            painter.setPen(QPen(outline, outline_width))
        painter.drawRoundedRect(rect, radius, radius)

