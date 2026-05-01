"""Glass pill STT with click-to-start/stop and a transcript bubble.

- Pill stays at the bottom-center of the screen with a ▶ start / ■ stop button.
- Hotkey (Ctrl+Shift+Space) also toggles recording.
- Final transcript appears in a glass bubble above the pill, then fades.
- Right-click the pill to quit.
"""
import sys
import math
import time
import threading
import ctypes

import numpy as np
import sounddevice as sd
import keyboard
import pyperclip

# ---- Win32 foreground-window helpers --------------------------------------
# The pill is a non-activating overlay, but we still snapshot the foreground
# window when recording starts and re-assert it right before pasting. This
# guarantees Ctrl+V lands in the text field that was active before we showed
# any UI, even if focus drifted for any reason.
if sys.platform == "win32":
    _user32 = ctypes.windll.user32

    def get_foreground_hwnd():
        try:
            return _user32.GetForegroundWindow()
        except Exception:
            return 0

    def restore_foreground(hwnd):
        if not hwnd:
            return
        try:
            # AttachThreadInput trick to bypass Windows' SetForegroundWindow
            # restrictions when we're not the active thread.
            cur_thread = _user32.GetCurrentThreadId()
            target_thread = _user32.GetWindowThreadProcessId(hwnd, None)
            if target_thread and target_thread != cur_thread:
                _user32.AttachThreadInput(cur_thread, target_thread, True)
                _user32.SetForegroundWindow(hwnd)
                _user32.AttachThreadInput(cur_thread, target_thread, False)
            else:
                _user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
else:
    def get_foreground_hwnd():
        return 0

    def restore_foreground(_hwnd):
        pass
# ---------------------------------------------------------------------------
from PyQt6.QtCore import Qt, QTimer, QObject, QPoint, QPointF, QRectF, pyqtSignal
from PyQt6.QtGui import (
    QPainter, QColor, QBrush, QPen, QFont, QFontMetrics, QGuiApplication,
    QLinearGradient, QPainterPath, QPolygonF,
)
from PyQt6.QtWidgets import QApplication, QWidget
from faster_whisper import WhisperModel

# ---- Config ---------------------------------------------------------------
HOTKEY        = "ctrl+shift+space"
SAMPLE_RATE   = 16000
CHANNELS      = 1
MODEL_SIZE    = "base"
DEVICE        = "cpu"
COMPUTE_TYPE  = "int8"
LANGUAGE      = None
APPEND_SPACE  = True
PILL_W, PILL_H = 360, 64
PILL_BOTTOM_MARGIN = 80
BUBBLE_MIN_W   = 240
BUBBLE_MAX_W   = 580
BUBBLE_GAP     = 14
BUBBLE_HOLD_MS = 3500
# ---------------------------------------------------------------------------


class GlassPill(QWidget):
    IDLE, RECORDING, TRANSCRIBING = 0, 1, 2

    button_clicked = pyqtSignal()
    quit_requested = pyqtSignal()

    BTN_RADIUS = 17
    BTN_RIGHT_PAD = 26
    X_RADIUS = 10
    X_TOP_PAD = 14
    X_LEFT_PAD = 18  # distance from left edge of pill body

    def __init__(self):
        super().__init__()
        self.state = self.IDLE
        self.text = "Click  to start"
        self.level = 0.0
        self.phase = 0.0
        self._hover_btn = False
        self._press_btn = False
        self._hover_pill = False
        self._hover_x = False
        self._press_x = False
        self._x_opacity = 0.0  # animated 0..1, target = 1 when hovering pill
        self._drag_origin = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.resize(PILL_W, PILL_H)
        self._reposition()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(33)

    def _reposition(self):
        screen = QGuiApplication.primaryScreen().geometry()
        x = (screen.width() - self.width()) // 2
        y = screen.height() - self.height() - PILL_BOTTOM_MARGIN
        self.move(x, y)

    def _tick(self):
        self.phase += 0.08
        self.level *= 0.85
        target = 1.0 if self._hover_pill else 0.0
        self._x_opacity += (target - self._x_opacity) * 0.22
        if abs(self._x_opacity - target) < 0.005:
            self._x_opacity = target
        self.update()

    def enterEvent(self, _e):
        self._hover_pill = True

    def leaveEvent(self, _e):
        self._hover_pill = False
        self._hover_btn = False
        self._hover_x = False

    def set_state(self, state, text=None):
        self.state = state
        if text is not None:
            self.text = text
        self.update()

    def set_level(self, lv):
        self.level = max(self.level, min(float(lv), 1.0))

    def _button_center(self):
        rect = self.rect().adjusted(8, 8, -8, -8)
        return QPoint(rect.right() - self.BTN_RIGHT_PAD, rect.center().y())

    def _hit_button(self, pos):
        c = self._button_center()
        dx = pos.x() - c.x()
        dy = pos.y() - c.y()
        return dx * dx + dy * dy <= self.BTN_RADIUS * self.BTN_RADIUS

    def _x_center(self):
        rect = self.rect().adjusted(8, 8, -8, -8)
        return QPoint(rect.left() + self.X_LEFT_PAD, rect.top() + self.X_TOP_PAD)

    def _hit_x(self, pos):
        if self._x_opacity < 0.4:
            return False
        c = self._x_center()
        dx = pos.x() - c.x()
        dy = pos.y() - c.y()
        # slightly larger hit radius than visual radius for forgiveness
        r = self.X_RADIUS + 3
        return dx * dx + dy * dy <= r * r

    def mouseMoveEvent(self, e):
        if self._drag_origin is not None:
            delta = e.globalPosition().toPoint() - self._drag_origin
            self._drag_origin = e.globalPosition().toPoint()
            self.move(self.x() + delta.x(), self.y() + delta.y())
            return
        pos = e.position().toPoint()
        hb = self._hit_button(pos)
        hx = self._hit_x(pos)
        if hb != self._hover_btn or hx != self._hover_x:
            self._hover_btn = hb
            self._hover_x = hx
            self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.RightButton:
            self.quit_requested.emit()
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pos = e.position().toPoint()
        if self._hit_x(pos):
            self._press_x = True
            self.update()
        elif self._hit_button(pos):
            self._press_btn = True
            self.update()
        else:
            # drag-to-move on body
            self._drag_origin = e.globalPosition().toPoint()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:
            return
        pos = e.position().toPoint()
        if self._press_x and self._hit_x(pos):
            self._press_x = False
            self.update()
            self.quit_requested.emit()
            return
        if self._press_btn and self._hit_button(pos):
            self.button_clicked.emit()
        self._press_btn = False
        self._press_x = False
        self._drag_origin = None
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect().adjusted(8, 8, -8, -8)
        radius = rect.height() / 2

        # Red outer glow
        for i in range(7, 0, -1):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(255, 40, 50, 11)))
            p.drawRoundedRect(
                rect.adjusted(-i, -i, i, i), radius + i, radius + i
            )

        # Black body with subtle red tint
        body = QLinearGradient(0, rect.top(), 0, rect.bottom())
        body.setColorAt(0.0, QColor(28, 8, 12, 235))
        body.setColorAt(1.0, QColor(6, 2, 4, 245))
        p.setBrush(QBrush(body))
        p.setPen(QPen(QColor(255, 60, 70, 130), 1.2))
        p.drawRoundedRect(rect, radius, radius)

        # Glass top highlight (kept subtle white for the glassy feel)
        shine = QLinearGradient(0, rect.top(), 0, rect.center().y())
        shine.setColorAt(0.0, QColor(255, 220, 225, 38))
        shine.setColorAt(1.0, QColor(255, 255, 255, 0))
        path = QPainterPath()
        path.addRoundedRect(
            float(rect.x()), float(rect.y()),
            float(rect.width()), float(rect.height() / 2),
            radius, radius,
        )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(shine))
        p.drawPath(path)

        cx = rect.left() + 24
        cy = rect.center().y()

        if self.state == self.RECORDING:
            pulse = 0.6 + 0.4 * math.sin(self.phase * 2.2)
            r = int(6 + 2 * pulse)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(255, 90, 95, int(220 * pulse))))
            p.drawEllipse(QPoint(cx, cy), r, r)

            bx = cx + 18
            for i in range(5):
                amp = max(
                    0.12,
                    self.level * (1 - i * 0.13)
                    * (0.55 + 0.45 * math.sin(self.phase * 1.6 + i)),
                )
                h = int(6 + 24 * amp)
                p.setBrush(QBrush(QColor(255, 130, 140, 220)))
                p.drawRoundedRect(bx + i * 7, cy - h // 2, 4, h, 2, 2)
            text_x = bx + 5 * 7 + 14

        elif self.state == self.TRANSCRIBING:
            for i in range(8):
                ang = self.phase * 2.2 + i * (math.pi / 4)
                alpha = int(40 + 215 * (i / 8))
                px = cx + 8 * math.cos(ang)
                py = cy + 8 * math.sin(ang)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(255, 90, 100, alpha)))
                p.drawEllipse(QPoint(int(px), int(py)), 2, 2)
            text_x = cx + 26

        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(255, 70, 80, 210)))
            p.drawEllipse(QPoint(cx, cy), 5, 5)
            text_x = cx + 18

        # Status text — leave room on the right for the button
        btn_c = self._button_center()
        right_pad = self.width() - btn_c.x() + self.BTN_RADIUS + 10
        p.setPen(QColor(245, 230, 232, 245))
        font = QFont("Segoe UI", 11)
        font.setWeight(QFont.Weight.Medium)
        p.setFont(font)
        p.drawText(
            rect.adjusted(text_x, 0, -right_pad, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self.text,
        )

        self._draw_button(p, btn_c)
        self._draw_close(p, rect)

    def _draw_button(self, p, c):
        if self.state == self.RECORDING:
            base = QColor(230, 30, 40, 240)
            ring = QColor(255, 110, 120, 220)
        elif self.state == self.TRANSCRIBING:
            base = QColor(110, 12, 22, 235)
            ring = QColor(220, 80, 90, 200)
        else:
            base = QColor(180, 18, 28, 235)
            ring = QColor(255, 90, 100, 220)

        if self._press_btn:
            base = base.darker(112)
        elif self._hover_btn:
            base = base.lighter(115)

        # Halo when recording or hovered
        if self.state == self.RECORDING or self._hover_btn:
            for i in range(4, 0, -1):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(base.red(), base.green(), base.blue(), 28)))
                p.drawEllipse(c, self.BTN_RADIUS + i, self.BTN_RADIUS + i)

        p.setPen(QPen(ring, 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, self.BTN_RADIUS, self.BTN_RADIUS)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(base))
        p.drawEllipse(c, self.BTN_RADIUS - 4, self.BTN_RADIUS - 4)

        # Icon
        p.setBrush(QBrush(QColor(255, 255, 255, 245)))
        p.setPen(Qt.PenStyle.NoPen)
        if self.state == self.RECORDING:
            s = 10
            p.drawRoundedRect(QRectF(c.x() - s/2, c.y() - s/2, s, s), 2.5, 2.5)
        elif self.state == self.TRANSCRIBING:
            for i in range(3):
                a = 0.45 + 0.55 * (0.5 + 0.5 * math.sin(self.phase * 3 + i))
                p.setBrush(QBrush(QColor(255, 255, 255, int(255 * a))))
                p.drawEllipse(QPoint(c.x() + (i - 1) * 6, c.y()), 2, 2)
        else:
            tri = QPolygonF([
                QPointF(c.x() - 4, c.y() - 6),
                QPointF(c.x() - 4, c.y() + 6),
                QPointF(c.x() + 6, c.y()),
            ])
            p.drawPolygon(tri)

    def _draw_close(self, p, _rect):
        """Hover-only X button at the top-left of the pill body."""
        if self._x_opacity < 0.02:
            return
        p.save()
        p.setOpacity(self._x_opacity)
        c = self._x_center()
        r = self.X_RADIUS

        if self._press_x:
            base = QColor(255, 70, 80, 250)
            mark = QColor(255, 255, 255, 250)
            ring = QColor(255, 200, 205, 230)
            # press halo
            for i in range(5, 0, -1):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(255, 60, 70, 22)))
                p.drawEllipse(c, r + i, r + i)
        elif self._hover_x:
            base = QColor(220, 35, 45, 240)
            mark = QColor(255, 255, 255, 250)
            ring = QColor(255, 150, 160, 220)
            # subtle hover glow
            for i in range(4, 0, -1):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(255, 60, 70, 18)))
                p.drawEllipse(c, r + i, r + i)
        else:
            base = QColor(20, 6, 10, 230)
            mark = QColor(255, 200, 205, 230)
            ring = QColor(255, 80, 90, 200)

        # ring
        p.setPen(QPen(ring, 1.3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, r, r)

        # fill
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(base))
        p.drawEllipse(c, r - 1, r - 1)

        # X marks
        pen = QPen(mark, 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        s = 4
        p.drawLine(c.x() - s, c.y() - s, c.x() + s, c.y() + s)
        p.drawLine(c.x() - s, c.y() + s, c.x() + s, c.y() - s)
        p.restore()


class TranscriptBubble(QWidget):
    """Glass bubble that hovers above the pill to display the final transcript."""

    def __init__(self):
        super().__init__()
        self._lines = [""]
        self._opacity = 0.0
        self._dir = 0           # +1 fading in, -1 fading out, 0 idle
        self._anchor_top = None # screen y of the pill's top edge

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.resize(BUBBLE_MIN_W, 80)

        self._anim = QTimer(self)
        self._anim.timeout.connect(self._step)

        self._auto = QTimer(self)
        self._auto.setSingleShot(True)
        self._auto.timeout.connect(self.fade_out)

    def show_transcript(self, text, anchor_top_y):
        text = (text or "").strip()
        if not text:
            return
        self._anchor_top = anchor_top_y
        self._layout(text)
        self.show()
        self._dir = 1
        if not self._anim.isActive():
            self._anim.start(16)
        self._auto.start(BUBBLE_HOLD_MS)

    def fade_out(self):
        self._dir = -1
        if not self._anim.isActive():
            self._anim.start(16)

    def _layout(self, text):
        font = QFont("Segoe UI", 12)
        font.setWeight(QFont.Weight.Medium)
        fm = QFontMetrics(font)
        max_text_w = BUBBLE_MAX_W - 40
        words = text.split(" ")
        lines, cur = [], ""
        for w in words:
            trial = (cur + " " + w).strip()
            if fm.horizontalAdvance(trial) <= max_text_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        self._lines = lines or [""]

        text_w = max(fm.horizontalAdvance(l) for l in self._lines)
        bw = max(BUBBLE_MIN_W, min(BUBBLE_MAX_W, text_w + 40))
        line_h = fm.height() + 4
        body_h = line_h * len(self._lines) + 26
        self.resize(bw, body_h + 18)  # +18 for tail + glow padding

        screen = QGuiApplication.primaryScreen().geometry()
        x = (screen.width() - self.width()) // 2
        anchor = self._anchor_top if self._anchor_top is not None else (screen.height() - 200)
        y = anchor - self.height() - BUBBLE_GAP
        self.move(x, max(8, y))

    def _step(self):
        step = 0.09 if self._dir > 0 else -0.07
        self._opacity = max(0.0, min(1.0, self._opacity + step))
        self.update()
        if self._dir > 0 and self._opacity >= 1.0:
            self._dir = 0
            self._anim.stop()
        elif self._dir < 0 and self._opacity <= 0.0:
            self._dir = 0
            self._anim.stop()
            self.hide()

    def paintEvent(self, _e):
        if not self._lines:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(self._opacity)

        body = QRectF(8, 8, self.width() - 16, self.height() - 22)
        radius = 18

        # red outer glow
        for i in range(8, 0, -1):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor(255, 40, 50, 10)))
            p.drawRoundedRect(body.adjusted(-i, -i, i, i), radius + i, radius + i)

        # black body with red tint
        grad = QLinearGradient(0, body.top(), 0, body.bottom())
        grad.setColorAt(0.0, QColor(30, 10, 14, 232))
        grad.setColorAt(1.0, QColor(8, 3, 5, 245))
        p.setBrush(QBrush(grad))
        p.setPen(QPen(QColor(255, 60, 70, 130), 1.2))
        p.drawRoundedRect(body, radius, radius)

        # subtle white shine for the glass feel
        shine = QLinearGradient(0, body.top(), 0, body.top() + body.height() * 0.55)
        shine.setColorAt(0.0, QColor(255, 220, 225, 38))
        shine.setColorAt(1.0, QColor(255, 255, 255, 0))
        path = QPainterPath()
        path.addRoundedRect(
            body.x(), body.y(),
            body.width(), body.height() * 0.55,
            radius, radius,
        )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(shine))
        p.drawPath(path)

        # tail pointing down to pill
        tail = QPolygonF([
            QPointF(self.width() / 2 - 9, body.bottom() - 0.5),
            QPointF(self.width() / 2 + 9, body.bottom() - 0.5),
            QPointF(self.width() / 2,     body.bottom() + 10),
        ])
        p.setBrush(QBrush(QColor(10, 4, 6, 245)))
        p.setPen(QPen(QColor(255, 60, 70, 120), 1))
        p.drawPolygon(tail)

        # red left accent strip
        accent = QLinearGradient(body.left() + 16, body.top() + 12, body.left() + 16, body.bottom() - 12)
        accent.setColorAt(0.0, QColor(255, 90, 100, 245))
        accent.setColorAt(1.0, QColor(180, 30, 40, 200))
        p.setBrush(QBrush(accent))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(body.left() + 14, body.top() + 14, 3, body.height() - 28), 1.5, 1.5)

        # text
        p.setPen(QColor(248, 234, 236, 250))
        font = QFont("Segoe UI", 12)
        font.setWeight(QFont.Weight.Medium)
        p.setFont(font)
        fm = QFontMetrics(font)
        y = body.top() + 14 + fm.ascent()
        for line in self._lines:
            p.drawText(QPointF(body.left() + 26, y), line)
            y += fm.height() + 4


class Recorder:
    def __init__(self, on_level=None):
        self.frames = []
        self.stream = None
        self.recording = False
        self.on_level = on_level

    def _cb(self, indata, _frames, _t, _status):
        if not self.recording:
            return
        self.frames.append(indata.copy())
        if self.on_level is not None:
            rms = float(np.sqrt(np.mean(indata.astype(np.float32) ** 2)))
            self.on_level(min(rms * 6.0, 1.0))

    def start(self):
        self.frames = []
        self.recording = True
        self.stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="float32",
            callback=self._cb,
        )
        self.stream.start()

    def stop(self):
        self.recording = False
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        if not self.frames:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate(self.frames, axis=0).flatten().astype(np.float32)


class Bridge(QObject):
    set_state       = pyqtSignal(int, str)
    set_level       = pyqtSignal(float)
    toggle          = pyqtSignal()
    show_transcript = pyqtSignal(str)


def paste_text(text, target_hwnd=0):
    if not text:
        return
    try:
        prev = pyperclip.paste()
    except Exception:
        prev = ""
    try:
        pyperclip.copy(text)
        # Re-assert the saved foreground window so Ctrl+V lands in the right input.
        if target_hwnd:
            restore_foreground(target_hwnd)
            time.sleep(0.06)
        else:
            time.sleep(0.05)
        for k in ("ctrl", "shift", "alt", "windows"):
            try:
                keyboard.release(k)
            except Exception:
                pass
        keyboard.send("ctrl+v")
        time.sleep(0.18)
    finally:
        try:
            pyperclip.copy(prev)
        except Exception:
            pass


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    pill = GlassPill()
    bubble = TranscriptBubble()
    bridge = Bridge()
    recorder = Recorder(on_level=lambda lv: bridge.set_level.emit(lv))

    print(f"[stt-pill] loading faster-whisper: {MODEL_SIZE} ({DEVICE}/{COMPUTE_TYPE})")
    model = WhisperModel(MODEL_SIZE, device=DEVICE, compute_type=COMPUTE_TYPE)
    print(f"[stt-pill] ready. hotkey: {HOTKEY}  (right-click pill to quit)")

    state = {"recording": False, "busy": False, "target_hwnd": 0}

    bridge.set_state.connect(lambda s, t: pill.set_state(s, t))
    bridge.set_level.connect(pill.set_level)
    bridge.show_transcript.connect(
        lambda t: bubble.show_transcript(t, pill.geometry().top())
    )

    def transcribe_async(audio):
        if audio.size < int(SAMPLE_RATE * 0.3):
            bridge.set_state.emit(GlassPill.IDLE, "Too short")
            time.sleep(0.7)
            bridge.set_state.emit(GlassPill.IDLE, "Click  to start")
            state["busy"] = False
            return
        bridge.set_state.emit(GlassPill.TRANSCRIBING, "Transcribing...")
        text = ""
        try:
            segments, _info = model.transcribe(
                audio, language=LANGUAGE, beam_size=1, vad_filter=True,
            )
            text = "".join(seg.text for seg in segments).strip()
        except Exception as e:
            print("[stt-pill] transcription error:", e)
        if text:
            bridge.show_transcript.emit(text)
            paste_text(
                text + (" " if APPEND_SPACE else ""),
                target_hwnd=state.get("target_hwnd", 0),
            )
            bridge.set_state.emit(GlassPill.IDLE, "Pasted ✓")
            time.sleep(1.1)
        else:
            bridge.set_state.emit(GlassPill.IDLE, "No speech")
            time.sleep(0.8)
        bridge.set_state.emit(GlassPill.IDLE, "Click  to start")
        state["busy"] = False

    def on_toggle():
        if state["busy"]:
            return
        if not state["recording"]:
            # Snapshot the active window NOW so we can paste back into it later,
            # regardless of whether the user used the hotkey or clicked the button.
            hwnd = get_foreground_hwnd()
            pill_hwnd = int(pill.winId()) if pill.isVisible() else 0
            bubble_hwnd = int(bubble.winId()) if bubble.isVisible() else 0
            if hwnd and hwnd not in (pill_hwnd, bubble_hwnd):
                state["target_hwnd"] = hwnd
            state["recording"] = True
            bridge.set_state.emit(GlassPill.RECORDING, "Listening...")
            try:
                recorder.start()
            except Exception as e:
                print("[stt-pill] mic error:", e)
                state["recording"] = False
                bridge.set_state.emit(GlassPill.IDLE, "Mic error")
        else:
            state["recording"] = False
            state["busy"] = True
            audio = recorder.stop()
            threading.Thread(
                target=transcribe_async, args=(audio,), daemon=True
            ).start()

    bridge.toggle.connect(on_toggle)
    pill.button_clicked.connect(lambda: bridge.toggle.emit())
    pill.quit_requested.connect(app.quit)
    keyboard.add_hotkey(HOTKEY, lambda: bridge.toggle.emit())

    pill.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
