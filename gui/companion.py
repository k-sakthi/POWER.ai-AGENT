"""Drawing, physics, and state-sharing logic for POWER's two companions.

- Concept A (``ObsidianOrb``): always-on minimalist smoked-glass orb with
  fluid macOS Siri-like inner luminous waves.
- Concept C (``PebblePod``): app-only matte pearl-graphite pebble with a glossy
  visor and smooth, expressive glowing eyes.

``MiniCompanion`` is preserved as the IPC helper and compatibility wrapper.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import tempfile
import time
from getpass import getuser
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)


def _approach(current: float, target: float, dt: float, tau: float) -> float:
    """Frame-rate independent exponential smoothing."""
    if tau <= 1e-4:
        return target
    alpha = 1.0 - math.exp(-max(0.0, dt) / tau)
    return current + (target - current) * alpha


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _lerp_color(c1: QColor, c2: QColor, t: float) -> QColor:
    t = _clamp(t, 0.0, 1.0)
    return QColor(
        int(c1.red() + (c2.red() - c1.red()) * t),
        int(c1.green() + (c2.green() - c1.green()) * t),
        int(c1.blue() + (c2.blue() - c1.blue()) * t),
        int(c1.alpha() + (c2.alpha() - c1.alpha()) * t),
    )


def _state_palette(state: str) -> tuple[QColor, QColor, QColor, float]:
    """Return (primary, secondary, tertiary, energy) for a normalized state."""
    s = (state or "IDLE").upper()
    if s == "LISTENING":
        return (QColor("#2ef2ff"), QColor("#00ffa6"), QColor("#5d7bff"), 0.78)
    if s == "SPEAKING":
        return (QColor("#00ecff"), QColor("#8f5cff"), QColor("#ff4fd8"), 1.00)
    if s in ("THINKING", "PROCESSING"):
        return (QColor("#ffb85c"), QColor("#ff4fa3"), QColor("#7c5cff"), 0.86)
    if s == "MUTED":
        return (QColor("#ff5d78"), QColor("#b02d48"), QColor("#6e2758"), 0.28)
    if s == "SLEEPING":
        return (QColor("#3c6e99"), QColor("#3e487a"), QColor("#1f2e48"), 0.18)
    # IDLE / INITIALISING / OFFLINE — rich macOS Siri iridescent glow
    return (QColor("#00e5ff"), QColor("#4d7cff"), QColor("#d44dff"), 0.52)


class _CompanionMotion:
    """Shared Siri-smooth spring/state motion shared by both companions."""

    def __init__(self) -> None:
        self.phase = 0.0
        self.clock = 0.0
        self.state = "IDLE"
        self.speaking = False
        self.muted = False

        self.level = 0.0
        self.energy = 0.36
        self.hover = 0.0
        self.hovered = False
        self.moving = False
        self.move_blend = 0.0

        # Cursor parallax / gaze target in [-1, 1]
        self.gaze_tx = 0.0
        self.gaze_ty = 0.0
        self.gaze_x = 0.0
        self.gaze_y = 0.0

        # Drag tilt velocity in degrees-like range [-1, 1]
        self.tilt_t = 0.0
        self.tilt = 0.0

        # Click ripple & playful bounce (0..1 decaying)
        self.ripples: list[float] = []
        self.bounce = 0.0
        self.bounce_v = 0.0

        # Smoothly blended state colors
        p, s, t, _ = _state_palette("IDLE")
        self.c1 = QColor(p)
        self.c2 = QColor(s)
        self.c3 = QColor(t)

    def set_hovered(self, value: bool) -> None:
        self.hovered = bool(value)

    def set_moving(self, value: bool) -> None:
        self.moving = bool(value)
        if not value:
            self.tilt_t = 0.0

    def set_drag_velocity(self, vx: float, vy: float = 0.0) -> None:
        self.tilt_t = _clamp(vx / 18.0, -1.0, 1.0)
        if abs(vx) > 0.5 or abs(vy) > 0.5:
            self.gaze_tx = _clamp(vx / 10.0, -1.0, 1.0)
            self.gaze_ty = _clamp(vy / 10.0, -1.0, 1.0)

    def set_gaze(self, x: float, y: float) -> None:
        self.gaze_tx = _clamp(float(x), -1.0, 1.0)
        self.gaze_ty = _clamp(float(y), -1.0, 1.0)

    def trigger_pulse(self) -> None:
        """Emit a soft Siri-like ripple and gentle spring bounce."""
        if len(self.ripples) >= 3:
            self.ripples.pop(0)
        self.ripples.append(0.0)
        self.bounce_v = 5.4

    def step_common(
        self,
        dt: float,
        state: str,
        speaking: bool,
        muted: bool,
        level: float,
    ) -> None:
        dt = _clamp(float(dt), 0.0, 0.05)
        self.clock += dt
        self.state = str(state or "IDLE").upper()
        self.speaking = bool(speaking)
        self.muted = bool(muted)

        p, s, t, target_energy = _state_palette(self.state)
        color_alpha = 1.0 - math.exp(-dt / 0.28)
        self.c1 = _lerp_color(self.c1, p, color_alpha)
        self.c2 = _lerp_color(self.c2, s, color_alpha)
        self.c3 = _lerp_color(self.c3, t, color_alpha)
        self.energy = _approach(self.energy, target_energy, dt, 0.24)

        lv = _clamp(float(level), 0.0, 1.0)
        if self.muted or self.state == "SLEEPING":
            lv = 0.0
        # Fast attack, silky decay for Siri-like audio responsiveness.
        tau_lv = 0.045 if lv > self.level else 0.14
        self.level = _approach(self.level, lv, dt, tau_lv)

        # Phase speeds up smoothly when active.
        speed = 0.85 + self.energy * 1.45 + self.level * 1.9
        self.phase += dt * speed

        self.hover = _approach(self.hover, 1.0 if self.hovered else 0.0, dt, 0.12)
        self.move_blend = _approach(self.move_blend, 1.0 if self.moving else 0.0, dt, 0.10)
        self.gaze_x = _approach(self.gaze_x, self.gaze_tx, dt, 0.11)
        self.gaze_y = _approach(self.gaze_y, self.gaze_ty, dt, 0.11)
        self.tilt = _approach(self.tilt, self.tilt_t, dt, 0.10)
        self.tilt_t = _approach(self.tilt_t, 0.0, dt, 0.14)

        # Critically damped spring for click bounce.
        k, d = 140.0, 15.0
        acc = -k * self.bounce - d * self.bounce_v
        self.bounce_v += acc * dt
        self.bounce += self.bounce_v * dt
        self.bounce = _clamp(self.bounce, -0.35, 0.45)

        # Advance expanding click ripples.
        next_ripples: list[float] = []
        for r in self.ripples:
            r += dt * 1.45
            if r < 1.0:
                next_ripples.append(r)
        self.ripples = next_ripples


class ObsidianOrb(_CompanionMotion):
    """Concept A: macOS 'Hey Siri'-style smoked-glass orb with fluid iridescent aurora."""

    def __init__(self) -> None:
        super().__init__()
        self._state_thinking = 0.0
        self._state_speaking = 0.0
        self._state_listening = 0.0
        self._state_muted = 0.0
        self._swirl_angle = 0.0
        self._flare = 0.0
        self._c4 = QColor("#ff4fd8")

    def trigger_pulse(self) -> None:
        """Emit staggered Siri ripples, internal light flare, and spring bounce."""
        super().trigger_pulse()
        self._flare = 1.0

    def step(
        self,
        dt: float,
        state: str,
        speaking: bool,
        muted: bool,
        level: float,
    ) -> None:
        dt = _clamp(float(dt), 0.0, 0.05)
        self.step_common(dt, state, speaking, muted, level)
        self._state_thinking = _approach(
            self._state_thinking,
            1.0 if self.state in ("THINKING", "PROCESSING") else 0.0,
            dt,
            0.22,
        )
        self._state_speaking = _approach(
            self._state_speaking,
            1.0 if (self.speaking and not self.muted) else 0.0,
            dt,
            0.14,
        )
        self._state_listening = _approach(
            self._state_listening,
            1.0 if (self.state == "LISTENING" and not self.muted) else 0.0,
            dt,
            0.16,
        )
        self._state_muted = _approach(
            self._state_muted,
            1.0 if self.muted else 0.0,
            dt,
            0.20,
        )

        # Fourth Siri highlight accent (magenta / mint / gold / muted rose)
        s = self.state
        if s == "LISTENING":
            target_c4 = QColor("#7cffd4")
        elif s in ("THINKING", "PROCESSING"):
            target_c4 = QColor("#ffe07d")
        elif s == "MUTED":
            target_c4 = QColor("#ff8fa3")
        elif s == "SLEEPING":
            target_c4 = QColor("#4d6b99")
        else:
            target_c4 = QColor("#ff4fd8")
        self._c4 = _lerp_color(self._c4, target_c4, 1.0 - math.exp(-dt / 0.28))

        # Continuous fluid swirl accelerates smoothly with energy, hover, audio, or click.
        swirl_speed = (
            0.95
            + self.energy * 1.6
            + self._state_thinking * 1.9
            + self._state_speaking * 1.15
            + self.level * 2.6
            + self.hover * 0.9
            + self._flare * 2.8
        )
        self._swirl_angle += dt * swirl_speed
        self._flare = _approach(self._flare, 0.0, dt, 0.36)

    def paint(self, painter: QPainter, cx: float, cy: float, radius: float) -> None:
        # Organic breathing + squash/stretch click bounce + hover lift.
        breath = math.sin(self.clock * 1.9) * 0.024
        squash = self.bounce * 0.06
        scale = 1.0 + breath + self.hover * 0.09 + self.level * 0.075 + self._flare * 0.06
        rx_scale = scale + squash * 0.65
        ry_scale = scale - squash * 0.45
        float_y = math.sin(self.clock * 2.1) * (radius * 0.055) - self.hover * min(2.0, radius * 0.08)

        r = radius * scale
        rx = radius * rx_scale
        ry = radius * ry_scale
        cy_draw = cy + float_y
        small_k = 1.0 if radius >= 18.0 else 1.25  # keep crisp lines on Extra Small

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 1. Staggered expanding macOS Siri click ripples (kept strictly inside window bounds).
        for prog in self.ripples:
            for delay, alpha_k, stroke_k in ((0.0, 1.0, 1.0), (0.18, 0.55, 0.65)):
                sub = (prog - delay) / (1.0 - delay)
                if sub <= 0.0 or sub >= 1.0:
                    continue
                ease = 1.0 - (1.0 - sub) ** 3
                rr = r * (0.94 + ease * 0.48)
                alpha = int(175 * alpha_k * (1.0 - sub) ** 1.55)
                rc = _lerp_color(self.c1, self._c4, sub)
                rc.setAlpha(alpha)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(rc, max(0.9, 1.9 * stroke_k * (1.0 - sub))))
                painter.drawEllipse(QPointF(cx, cy_draw), rr, rr)

        # 2. Dual-tone ambient iridescent outer aura (pulses smoothly with voice).
        halo_r = r * (1.42 + self.level * 0.16 + self.hover * 0.09 + self._flare * 0.12)
        halo_a = int(42 + 40 * self.energy + 48 * self.level + 24 * self.hover + 35 * self._flare)
        halo_off_x = math.cos(self._swirl_angle * 0.65) * r * 0.14
        halo_off_y = math.sin(self._swirl_angle * 0.65) * r * 0.14
        for col, ox, oy, ak in (
            (self.c1, halo_off_x, halo_off_y, 0.72),
            (self.c3, -halo_off_x, -halo_off_y, 0.58),
        ):
            hg = QRadialGradient(cx + ox, cy_draw + oy, halo_r)
            hg.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), int(halo_a * ak)))
            hg.setColorAt(0.55, QColor(col.red(), col.green(), col.blue(), int(halo_a * ak * 0.34)))
            hg.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(hg))
            painter.drawEllipse(QPointF(cx, cy_draw), halo_r, halo_r)

        # 3. Deep smoked obsidian glass sphere shell.
        sphere_path = QPainterPath()
        sphere_path.addEllipse(QPointF(cx, cy_draw), rx, ry)

        px_shift = self.gaze_x * r * 0.14
        py_shift = self.gaze_y * r * 0.14
        body = QRadialGradient(cx - r * 0.28 + px_shift, cy_draw - r * 0.34 + py_shift, r * 1.48)
        body.setColorAt(0.0, QColor(36, 44, 62, 246))
        body.setColorAt(0.32, QColor(14, 18, 30, 250))
        body.setColorAt(0.76, QColor(5, 8, 14, 252))
        body.setColorAt(1.0, QColor(16, 20, 36, 252))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(body))
        painter.drawPath(sphere_path)

        # 4. Internal macOS Siri liquid aurora clipped cleanly inside the sphere.
        painter.save()
        painter.setClipPath(sphere_path)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)

        mute_dim = 1.0 - 0.55 * self._state_muted
        activity = _clamp(
            0.38
            + 0.32 * self.energy
            + 0.42 * self._state_listening
            + 0.55 * self._state_speaking
            + 0.48 * self._state_thinking
            + 0.72 * self.level
            + 0.22 * self.hover
            + 0.45 * self._flare,
            0.22,
            1.35,
        )

        # 4a. Four orbiting liquid aurora lobes (gives the iconic Siri colorful plasma depth).
        lobes = (
            (self.c1, 0.00, 1.00, 0.34, 0.72, 0.78),
            (self.c2, 1.57, -0.82, 0.38, 0.70, 0.72),
            (self.c3, 3.14, 1.18, 0.36, 0.68, 0.76),
            (self._c4, 4.71, -1.05, 0.32, 0.66, 0.68),
        )
        for col, base_a, rate, orbit_k, rad_k, alpha_k in lobes:
            ang = self._swirl_angle * rate + base_a
            ox = math.cos(ang) * r * (orbit_k + 0.08 * math.sin(self.clock * 1.4 + base_a)) + px_shift * 0.6
            oy = math.sin(ang * 1.15 + base_a * 0.5) * r * (orbit_k * 0.88) + py_shift * 0.6
            lr = r * (rad_k + 0.14 * self.level + 0.08 * math.sin(self.clock * 2.2 + base_a))
            la = int(_clamp((42 + 64 * activity) * alpha_k * mute_dim, 16, 148))
            lg = QRadialGradient(cx + ox, cy_draw + oy, lr)
            lg.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), la))
            lg.setColorAt(0.48, QColor(col.red(), col.green(), col.blue(), int(la * 0.42)))
            lg.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(lg))
            painter.drawEllipse(QPointF(cx + ox, cy_draw + oy), lr, lr)

        # 4b. Counter-rotating 3D-tilted Siri glass petal / orbital rings.
        tilt_deg = self.gaze_x * 11.0 + self.tilt * 13.0
        petal_specs = (
            (self.c1, 0.0, 0.34, 0.86, 0.25),
            (self.c3, 62.0, -0.46, 0.82, 0.29),
            (self._c4, -56.0, 0.58, 0.78, 0.23),
        )
        for col, base_deg, rot_speed, rx_k, ry_k in petal_specs:
            painter.save()
            deg = base_deg + tilt_deg + math.degrees(self._swirl_angle * rot_speed)
            wobble = math.sin(self.clock * 2.3 + base_deg * 0.05) * (0.06 + 0.08 * activity)
            painter.translate(cx + px_shift * 0.28, cy_draw + py_shift * 0.28)
            painter.rotate(deg)
            prx = r * rx_k
            pry = r * (ry_k + wobble + 0.14 * self.level)
            pa = int(_clamp((34 + 48 * activity) * mute_dim, 16, 125))
            # Soft glowing liquid petal halo.
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(col.red(), col.green(), col.blue(), int(pa * 0.45)), max(1.4, r * 0.12 * small_k)))
            painter.drawEllipse(QPointF(0, 0), prx, pry)
            # Crisp colored rim (preserves saturated Siri hues without blowing out to white).
            edge_col = _lerp_color(col, QColor(240, 250, 255), 0.30)
            edge_col.setAlpha(min(185, pa + 24))
            painter.setPen(QPen(edge_col, max(0.7, r * 0.030 * small_k)))
            painter.drawEllipse(QPointF(0, 0), prx, pry)
            painter.restore()

        # 4c. Layered Siri harmonic silk wave ribbons sweeping through the core.
        wave_specs = (
            (self.c1, 0.0, 2.0, 1.05, 0.0),
            (self._c4, 1.9, 2.6, 0.90, 13.0),
            (self.c3, 3.8, 1.75, 0.78, -15.0),
        )
        wave_steps = 20 if radius < 18.0 else 30
        base_wave_amp = r * (
            0.095
            + 0.19 * activity * (0.45 + 0.55 * max(self.level, self._state_thinking * 0.65, self._flare * 0.8))
        )
        for col, offset, freq, amp_k, extra_rot in wave_specs:
            painter.save()
            rot = tilt_deg + extra_rot * (0.45 + 0.65 * self._state_thinking + 0.25 * self._state_speaking)
            rot += math.sin(self._swirl_angle * 0.55 + offset) * (8.0 + 18.0 * self._state_thinking)
            painter.translate(cx, cy_draw + py_shift * 0.22)
            painter.rotate(rot)

            pts: list[QPointF] = []
            span = r * 0.94
            for i in range(wave_steps + 1):
                u = i / wave_steps
                x = -span + 2.0 * span * u
                env = math.sin(u * math.pi) ** 1.25
                y = (
                    math.sin(u * math.pi * freq + self._swirl_angle * 1.95 + offset) * base_wave_amp * amp_k * env
                    + math.cos(u * math.pi * (freq + 1.35) - self._swirl_angle * 1.45 + offset) * base_wave_amp * 0.42 * env
                )
                pts.append(QPointF(x, y))

            path = QPainterPath(pts[0])
            for i in range(1, len(pts) - 1):
                mid = QPointF((pts[i].x() + pts[i + 1].x()) * 0.5, (pts[i].y() + pts[i + 1].y()) * 0.5)
                path.quadTo(pts[i], mid)
            path.lineTo(pts[-1])

            wa = int(_clamp((30 + 56 * activity) * mute_dim, 16, 138))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(col.red(), col.green(), col.blue(), int(wa * 0.40)), max(1.4, r * 0.14 * small_k), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(path)
            core_col = _lerp_color(col, QColor(245, 252, 255), 0.34)
            core_col.setAlpha(min(195, wa + 26))
            painter.setPen(QPen(core_col, max(0.7, r * 0.034 * small_k), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawPath(path)
            painter.restore()

        # 4d. Luminous inner Siri core heart (warm-white pearl tint, not overexposed).
        core_r = r * (0.24 + 0.09 * self.level + 0.05 * math.sin(self.clock * 3.1) + 0.16 * self._flare)
        core_a = int(_clamp((42 + 52 * activity + 48 * self._flare) * mute_dim, 18, 148))
        cg = QRadialGradient(cx + px_shift * 0.15, cy_draw + py_shift * 0.15, core_r)
        cg.setColorAt(0.0, QColor(255, 255, 255, core_a))
        cg.setColorAt(0.42, QColor(self.c1.red(), self.c1.green(), self.c1.blue(), int(core_a * 0.55)))
        cg.setColorAt(1.0, QColor(self.c3.red(), self.c3.green(), self.c3.blue(), 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(cg))
        painter.drawEllipse(QPointF(cx + px_shift * 0.15, cy_draw + py_shift * 0.15), core_r, core_r)

        # Orbiting bright shimmer dot while thinking.
        if self._state_thinking > 0.05:
            ang = self._swirl_angle * 1.45
            sx = cx + math.cos(ang) * r * 0.62
            sy = cy_draw + math.sin(ang) * r * 0.34
            sa = int(225 * self._state_thinking)
            dg = QRadialGradient(sx, sy, r * 0.24)
            dg.setColorAt(0.0, QColor(255, 250, 232, sa))
            dg.setColorAt(0.42, QColor(self.c1.red(), self.c1.green(), self.c1.blue(), int(sa * 0.55)))
            dg.setColorAt(1.0, QColor(0, 0, 0, 0))
            painter.setBrush(QBrush(dg))
            painter.drawEllipse(QPointF(sx, sy), r * 0.24, r * 0.24)

        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        # 5. Crystal glass dome reflections (makes the aurora live inside real glass).
        top_glint = QRadialGradient(cx - r * 0.30, cy_draw - r * 0.52, r * 0.62)
        top_glint.setColorAt(0.0, QColor(255, 255, 255, 92))
        top_glint.setColorAt(0.45, QColor(215, 240, 255, 26))
        top_glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(top_glint))
        painter.drawEllipse(QRectF(cx - r * 0.66, cy_draw - r * 0.90, r * 1.24, r * 0.72))

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(225, 246, 255, 50), max(0.8, r * 0.036 * small_k), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(QRectF(cx - rx * 0.86, cy_draw - ry * 0.86, rx * 1.72, ry * 1.72), 35 * 16, 110 * 16)
        painter.setPen(QPen(QColor(self._c4.red(), self._c4.green(), self._c4.blue(), 62), max(0.75, r * 0.028 * small_k), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(QRectF(cx - rx * 0.86, cy_draw - ry * 0.86, rx * 1.72, ry * 1.72), 215 * 16, 110 * 16)

        painter.restore()  # end sphere clip

        # 6. Iridescent liquid-glass outer rim.
        rim_grad = QLinearGradient(cx - rx * 0.8, cy_draw - ry * 0.9, cx + rx * 0.8, cy_draw + ry * 0.9)
        rim_grad.setColorAt(0.0, QColor(235, 248, 255, 165 + int(45 * self.hover)))
        rim_grad.setColorAt(0.35, QColor(self.c1.red(), self.c1.green(), self.c1.blue(), 110 + int(55 * self.energy)))
        rim_grad.setColorAt(0.70, QColor(self.c3.red(), self.c3.green(), self.c3.blue(), 105 + int(50 * self.energy)))
        rim_grad.setColorAt(1.0, QColor(self._c4.red(), self._c4.green(), self._c4.blue(), 125 + int(45 * self.hover)))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QBrush(rim_grad), max(0.95, r * 0.048 * small_k)))
        painter.drawEllipse(QPointF(cx, cy_draw), rx - 0.5, ry - 0.5)

        painter.restore()


class PebblePod(_CompanionMotion):
    """Concept C: smooth matte graphite pebble pod with glossy visor & Siri eyes."""

    def __init__(self) -> None:
        super().__init__()
        self._blink_timer = random.uniform(2.8, 5.2)
        self._blink_phase = 0.0
        self._double_blink = False
        self._eye_open = 1.0
        self._eye_h_scale = 1.0
        self._eye_y_off = 0.0
        self._happy = 0.0
        self._wave_blend = 0.0
        self._think_blend = 0.0

    def trigger_pulse(self) -> None:
        super().trigger_pulse()
        self._happy = 1.0

    def step(
        self,
        dt: float,
        state: str,
        speaking: bool,
        muted: bool,
        level: float,
    ) -> None:
        dt = _clamp(float(dt), 0.0, 0.05)
        self.step_common(dt, state, speaking, muted, level)

        # Natural occasional blinking (including occasional double-blink).
        self._blink_timer -= dt
        if self._blink_timer <= 0.0 and self._blink_phase <= 0.0:
            self._blink_phase = 0.22
            self._double_blink = random.random() < 0.22
            self._blink_timer = random.uniform(3.4, 6.2)

        blink_target = 1.0
        if self._blink_phase > 0.0:
            self._blink_phase = max(0.0, self._blink_phase - dt)
            t = self._blink_phase / 0.22  # 1 -> 0
            # Smooth closed curve.
            blink_target = 0.08 + 0.92 * abs(math.cos(t * math.pi)) ** 1.4
            if self._blink_phase <= 0.0 and self._double_blink:
                self._double_blink = False
                self._blink_phase = 0.20

        if self.state == "SLEEPING":
            blink_target = 0.14
        self._eye_open = _approach(self._eye_open, blink_target, dt, 0.04)

        thinking = self.state in ("THINKING", "PROCESSING")
        listening = self.state == "LISTENING" and not self.muted
        speaking_active = self.speaking and not self.muted

        self._think_blend = _approach(self._think_blend, 1.0 if thinking else 0.0, dt, 0.18)
        self._wave_blend = _approach(
            self._wave_blend,
            1.0 if (speaking_active or listening) else 0.0,
            dt,
            0.16,
        )
        self._happy = _approach(self._happy, 0.0, dt, 0.42)

        target_h = 1.0
        target_y = 0.0
        if thinking:
            target_h = 0.80
            target_y = -0.07
        elif listening:
            target_h = 1.08
            target_y = -0.09
        elif speaking_active:
            target_h = 1.02 + self.level * 0.14
            target_y = -0.09
        elif self.hovered:
            target_h = 1.08
            target_y = -0.04
        if self.state == "SLEEPING":
            target_y = 0.12

        self._eye_h_scale = _approach(self._eye_h_scale, target_h, dt, 0.12)
        self._eye_y_off = _approach(self._eye_y_off, target_y, dt, 0.14)

    def paint(self, painter: QPainter, cx: float, cy: float, width: float) -> None:
        # Compact pebble aspect ratio matching Concept C.
        breath = math.sin(self.clock * 1.75) * 0.015
        scale_x = 1.0 + breath + self.hover * 0.06 - self.bounce * 0.06
        scale_y = 1.0 - breath * 0.5 + self.hover * 0.06 + self.bounce * 0.09 + self.level * 0.03
        float_y = math.sin(self.clock * 1.9) * (width * 0.045) - self.hover * 1.6 - self.bounce * 2.8

        w = width * scale_x
        h = width * 1.14 * scale_y
        cy_draw = cy + float_y
        tilt_deg = self.tilt * 10.0 + math.sin(self.clock * 1.1) * 1.1 + self.gaze_x * 2.8

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 1. Expanding soft click ripple (kept safely inside compact window frame).
        for prog in self.ripples:
            ease = 1.0 - (1.0 - prog) ** 3
            rw = w * (0.55 + ease * 0.24)
            rh = h * (0.53 + ease * 0.22)
            alpha = int(145 * (1.0 - prog) ** 1.55)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(self.c1.red(), self.c1.green(), self.c1.blue(), alpha), max(1.0, 1.8 * (1.0 - prog))))
            painter.drawEllipse(QPointF(cx, cy_draw), rw, rh)

        # 2. Subtle ambient halo behind the pebble.
        halo_r = max(w, h) * (0.68 + self.level * 0.10 + self.hover * 0.06)
        halo_a = int(28 + 26 * self.energy + 34 * self.level + 18 * self.hover)
        halo = QRadialGradient(cx, cy_draw, halo_r)
        halo.setColorAt(0.0, QColor(self.c1.red(), self.c1.green(), self.c1.blue(), halo_a))
        halo.setColorAt(0.6, QColor(self.c2.red(), self.c2.green(), self.c2.blue(), int(halo_a * 0.35)))
        halo.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(halo))
        painter.drawEllipse(QPointF(cx, cy_draw), halo_r, halo_r)

        painter.translate(cx, cy_draw)
        painter.rotate(tilt_deg)

        # 3. Smooth matte pearl-graphite pebble shell (zero limbs/antenna/clutter).
        body = QPainterPath()
        body.moveTo(0.0, -h * 0.50)
        body.cubicTo(w * 0.42, -h * 0.50, w * 0.50, -h * 0.24, w * 0.49, h * 0.04)
        body.cubicTo(w * 0.48, h * 0.34, w * 0.30, h * 0.50, 0.0, h * 0.50)
        body.cubicTo(-w * 0.30, h * 0.50, -w * 0.48, h * 0.34, -w * 0.49, h * 0.04)
        body.cubicTo(-w * 0.50, -h * 0.24, -w * 0.42, -h * 0.50, 0.0, -h * 0.50)
        body.closeSubpath()

        shell_grad = QRadialGradient(-w * 0.18, -h * 0.24, max(w, h) * 0.88)
        shell_grad.setColorAt(0.0, QColor("#67707b"))
        shell_grad.setColorAt(0.32, QColor("#3a4049"))
        shell_grad.setColorAt(0.72, QColor("#1b1f25"))
        shell_grad.setColorAt(1.0, QColor("#29303a"))
        painter.setBrush(QBrush(shell_grad))
        rim_col = QLinearGradient(-w * 0.5, -h * 0.5, w * 0.5, h * 0.5)
        rim_col.setColorAt(0.0, QColor(200, 214, 228, 115))
        rim_col.setColorAt(0.55, QColor(90, 102, 118, 45))
        rim_col.setColorAt(1.0, QColor(self.c1.red(), self.c1.green(), self.c1.blue(), 60 + int(35 * self.energy)))
        painter.setPen(QPen(QBrush(rim_col), max(0.9, width * 0.02)))
        painter.drawPath(body)

        # Soft top crown sheen.
        crown = QRadialGradient(-w * 0.14, -h * 0.34, w * 0.42)
        crown.setColorAt(0.0, QColor(255, 255, 255, 34))
        crown.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(crown))
        painter.drawEllipse(QRectF(-w * 0.36, -h * 0.46, w * 0.66, h * 0.30))

        # 4. Recessed glossy black glass visor shifted with subtle 3D parallax.
        vx = self.gaze_x * w * 0.065
        vy = -h * 0.08 + self.gaze_y * h * 0.045
        vw = w * 0.72
        vh = h * 0.44
        visor_rect = QRectF(vx - vw / 2, vy - vh / 2, vw, vh)
        visor_rad = vh * 0.42

        visor_path = QPainterPath()
        visor_path.addRoundedRect(visor_rect, visor_rad, visor_rad)

        visor_grad = QLinearGradient(visor_rect.left(), visor_rect.top(), visor_rect.right(), visor_rect.bottom())
        visor_grad.setColorAt(0.0, QColor("#0d131a"))
        visor_grad.setColorAt(0.55, QColor("#05080c"))
        visor_grad.setColorAt(1.0, QColor("#090e14"))
        painter.setBrush(QBrush(visor_grad))
        painter.setPen(QPen(QColor(135, 165, 190, 82), max(0.8, width * 0.018)))
        painter.drawPath(visor_path)

        # 5. Inside the visor: luminous pill eyes + subtle Siri voice thread.
        painter.save()
        painter.setClipPath(visor_path)

        # Soft tinted glow cast onto the visor glass from the eyes.
        eye_tint = _lerp_color(self.c1, QColor("#a8f8ff"), 0.25)
        eye_glow_grad = QRadialGradient(vx, vy, vw * 0.52)
        glow_a = int(28 + 38 * self.energy + 36 * self.level)
        eye_glow_grad.setColorAt(0.0, QColor(eye_tint.red(), eye_tint.green(), eye_tint.blue(), glow_a))
        eye_glow_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(eye_glow_grad))
        painter.drawRect(visor_rect)

        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)

        # Eye positions shift slightly further than visor for crisp layered depth.
        ex_off = self.gaze_x * vw * 0.085 + (math.sin(self.phase * 1.4) * vw * 0.04 * self._think_blend)
        ey_off = self.gaze_y * vh * 0.09 + self._eye_y_off * vh
        eye_spacing = vw * 0.22
        ew = vw * 0.135
        eh = vh * 0.34 * self._eye_h_scale * self._eye_open
        eh = max(1.6, eh)

        for idx, side in enumerate((-1.0, 1.0)):
            ecx = vx + side * eye_spacing + ex_off
            ecy = vy + ey_off
            # Alternating soft luminance pulse while thinking.
            pulse = 1.0
            if self._think_blend > 0.05:
                pulse = 0.68 + 0.32 * math.sin(self.phase * 3.0 + idx * math.pi)
                pulse = 1.0 + (pulse - 1.0) * self._think_blend

            if self._happy > 0.15 and self._eye_open > 0.35:
                # Joyful soft curved eyes when clicked.
                arc_p = QPainterPath()
                arc_w = ew * 1.18
                arc_h = eh * (0.48 + 0.22 * self._happy)
                arc_p.moveTo(ecx - arc_w * 0.5, ecy + arc_h * 0.18)
                arc_p.quadTo(ecx, ecy - arc_h * 0.72, ecx + arc_w * 0.5, ecy + arc_h * 0.18)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(eye_tint.red(), eye_tint.green(), eye_tint.blue(), int(120 * pulse)), max(2.0, width * 0.09), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawPath(arc_p)
                painter.setPen(QPen(QColor(225, 252, 255, int(235 * pulse)), max(1.2, width * 0.048), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawPath(arc_p)
            else:
                # Soft bloom pill behind each eye.
                bloom_rect = QRectF(ecx - ew * 0.85, ecy - eh * 0.70, ew * 1.70, eh * 1.40)
                bloom_g = QRadialGradient(ecx, ecy, max(ew, eh) * 0.95)
                bloom_g.setColorAt(0.0, QColor(eye_tint.red(), eye_tint.green(), eye_tint.blue(), int(115 * pulse)))
                bloom_g.setColorAt(1.0, QColor(0, 0, 0, 0))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(bloom_g))
                painter.drawEllipse(bloom_rect)

                # Crisp luminous capsule eye matching Concept C.
                eye_rect = QRectF(ecx - ew / 2, ecy - eh / 2, ew, eh)
                er = min(ew, eh) * 0.48
                eye_col = _lerp_color(eye_tint, QColor(235, 253, 255), 0.35)
                eye_col.setAlpha(int(240 * pulse))
                painter.setBrush(QBrush(eye_col))
                painter.drawRoundedRect(eye_rect, er, er)

        # Delicate Siri voice wave ribbon at the bottom of the visor (listening/speaking only).
        if self._wave_blend > 0.04:
            wy = visor_rect.bottom() - vh * 0.14
            span = vw * 0.34
            amp = vh * (0.025 + 0.095 * self.level) * self._wave_blend
            for col, off in ((self.c1, 0.0), (self.c3, 2.2)):
                pts = []
                for i in range(19):
                    u = i / 18.0
                    env = math.sin(u * math.pi) ** 1.4
                    x = vx - span + 2.0 * span * u
                    y = wy + math.sin(u * math.pi * 2.6 + self.phase * 3.0 + off) * amp * env
                    pts.append(QPointF(x, y))
                wp = QPainterPath(pts[0])
                for i in range(1, len(pts)):
                    wp.lineTo(pts[i])
                wa = int((110 + 115 * self.level) * self._wave_blend)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(QColor(col.red(), col.green(), col.blue(), wa), max(1.0, width * 0.028), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawPath(wp)

        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        # Curved glossy visor highlight across the upper-left corner.
        gloss = QLinearGradient(visor_rect.left(), visor_rect.top(), visor_rect.left() + vw * 0.35, visor_rect.top() + vh * 0.55)
        gloss.setColorAt(0.0, QColor(255, 255, 255, 62))
        gloss.setColorAt(0.55, QColor(220, 238, 255, 16))
        gloss.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(gloss))
        painter.drawEllipse(QRectF(visor_rect.left() - vw * 0.06, visor_rect.top() - vh * 0.16, vw * 0.62, vh * 0.56))

        painter.restore()  # end visor clip
        painter.restore()


class MiniCompanion(ObsidianOrb):
    """Shared IPC helper and backwards-compatible wrapper around ObsidianOrb."""

    WIDTH = 72.0
    HEIGHT = 72.0
    SCALE = 1.0

    @staticmethod
    def state_file() -> Path:
        """Per-user IPC file shared by the main HUD and detached desktop orb."""
        app_dir = Path(__file__).resolve().parent.parent
        key = hashlib.sha256(f"{app_dir}|{getuser()}".encode("utf-8")).hexdigest()[:12]
        return Path(tempfile.gettempdir()) / f"jarvis_companion_{key}.json"

    @classmethod
    def publish_state(cls, state: str, level: float | None = None) -> None:
        """Publish a small UI state + optional live audio level snapshot."""
        path = cls.state_file()
        temp = path.with_suffix(".tmp")
        payload = {
            "state": str(state or "IDLE").upper(),
            "level": round(_clamp(float(level or 0.0), 0.0, 1.0), 3),
            "updated": time.time(),
        }
        try:
            temp.write_text(json.dumps(payload), encoding="utf-8")
            os.replace(temp, path)
        except OSError:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

    @classmethod
    def read_live_info(cls) -> tuple[str, float, bool]:
        """Return ``(state, level, app_running)`` from the IPC heartbeat."""
        try:
            data = json.loads(cls.state_file().read_text(encoding="utf-8"))
            if time.time() - float(data.get("updated", 0)) <= 3.5:
                st = str(data.get("state") or "IDLE").upper()
                lv = _clamp(float(data.get("level", 0.0) or 0.0), 0.0, 1.0)
                return st, lv, True
        except (OSError, ValueError, TypeError):
            pass
        return "IDLE", 0.0, False

    @classmethod
    def read_snapshot(cls) -> tuple[str, float]:
        """Return ``(state, level)`` or ``('IDLE', 0.0)`` when the app is closed."""
        st, lv, _ = cls.read_live_info()
        return st, lv

    @classmethod
    def is_app_running(cls) -> bool:
        """True if the main POWER window sent a heartbeat within the last 3.5s."""
        _, _, running = cls.read_live_info()
        return running

    @classmethod
    def read_state(cls) -> str:
        """Return the live POWER state, or IDLE after its process has exited."""
        state, _ = cls.read_snapshot()
        return state

    def wave(self) -> None:
        self.trigger_pulse()
