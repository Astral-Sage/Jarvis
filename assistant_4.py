"""Jarvis 3: PyQt6 window with an animated, lip-syncing avatar and live subtitles.

Run it with:  py -3.12 assistant_3.py   (or double-click Jarvis.bat)

Custom avatar (optional): make a folder called "avatar" next to this file and put closed.png and open.png in it
(half.png and blink.png are optional extras). If they exist they replace the drawn character.
"""
from __future__ import annotations

import ctypes
import html
import importlib
import json
import math
import os
import queue
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import wave
import webbrowser
import winsound
from datetime import datetime
from functools import partial
from pathlib import Path

from PyQt6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtGui import (QBrush, QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                         QRadialGradient, QTextCharFormat, QTextCursor, QFontMetricsF, QCursor, QKeySequence, QShortcut)
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QMenu, QSlider, QTabWidget, QInputDialog, QLabel, QLineEdit, QPushButton,
                             QTextEdit, QVBoxLayout, QWidget)

VOICE_FILE = str(Path.home() / "en_GB-jenny_dioco-medium.onnx")  # Piper lady voice

def known_folder(name: str) -> Path:
    home = Path.home()
    for base in (home / "OneDrive", home):  # Documents/Desktop may live inside OneDrive
        if (base / name).exists():
            return base / name
    return home / name


WORK_DIR = known_folder("Documents") / "Jarvis Projects"  # code files and new files go here
WORK_DIR.mkdir(parents=True, exist_ok=True)

# never killed by "close <app>"
PROTECTED = {"explorer", "system", "svchost", "winlogon", "csrss", "services", "lsass", "dwm",
             "python", "pythonw", "py", "cmd", "conhost"}
SCRIPT_TYPES = {".py", ".pyw", ".bat", ".cmd", ".ps1", ".vbs", ".js"}  # opened in an editor, never executed

CODE_PROMPT = (
    "You write complete, working code files. Reply format: the first line exactly 'FILENAME: <name>.<ext>', "
    "then ONLY the code. No markdown fences, no explanation. Use Python 3 unless the user names another language."
)

APP_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PersonalAssistant"
CONFIG_FILE = APP_DIR / "config.json"
NOTES_DIR = APP_DIR / "notes"
APP_DIR.mkdir(parents=True, exist_ok=True)
NOTES_DIR.mkdir(exist_ok=True)

# All of Jarvis's memory lives in one visible folder next to this script.
MEMORY_DIR = Path(__file__).resolve().parent / "Jarvis Memory"
MEMORY_DIR.mkdir(exist_ok=True)
MEMORY_FILE = MEMORY_DIR / "facts.json"  # "remember my name is X" style facts
for _old, _new in ((APP_DIR / "memory.json", MEMORY_FILE), (APP_DIR / "memory.db", MEMORY_DIR / "chat_memory.db")):
    if _old.exists() and not _new.exists():  # bring over anything saved by earlier versions
        shutil.move(str(_old), str(_new))

DEFAULT_CONFIG = {
    "online_provider": "groq",  # "groq" (free tier) or "anthropic"
    "groq_model": "openai/gpt-oss-20b",
    "online_model": "claude-sonnet-5-5",  # used when provider is anthropic
    "ollama_model": "llama3.2:3b",  # use "llama3.2:1b" if your RAM is 4 GB or less
    "ollama_url": "http://localhost:11434",
    "api_key": "",  # or set the ANTHROPIC_API_KEY environment variable (safer)
    "personality": (
        "You are Jarvis, the user's laptop assistant and close friend. Talk casually like a buddy. "
        "Be witty and a bit savage when the user says something dumb, but roast the idea, never the person. "
        "Be honest, no sugar coating. Replies are spoken aloud, so keep them to 1-3 short sentences, "
        "with no markdown, no lists and no emoji, unless the user asks for more detail."
    ),
}

APPS = {
    "calculator": "calc.exe", "notepad": "notepad.exe", "paint": "mspaint.exe", "settings": "ms-settings:",
    "task manager": "taskmgr.exe", "file explorer": "explorer.exe", "explorer": "explorer.exe",
    "command prompt": "cmd.exe",
}

# keys: (virtual key codes pressed together, repeat count, spoken reply)
ACTION_PROMPT = (
    "You are also the operator of this laptop. Work out what the user MEANS, not their exact words. When they want "
    "something done, reply with one short friendly line, then a new line: DO: followed by exactly one command. "
    "Commands: open <app>, close <app>, go to <site>.com, search for <topic>, volume up, volume down, mute, pause music, "
    "next song, screenshot, lock computer, battery, cpu usage, find file <name>, open folder <name>, "
    "write code <what to build>, play chess. Examples: 'it is way too quiet' -> Turning it up. DO: volume up | "
    "'my laptop feels slow' -> Let me check. DO: cpu usage | 'I need to jot something down' -> Opening Notepad. "
    "DO: open notepad | 'how do I make biryani' -> Here you go. DO: search for how to make biryani | "
    "'I want a board game' -> Chess it is. DO: play chess. Normal conversation gets no DO line. "
    "When the wish is vague (bored, hungry), suggest something and ask; only act once it is clear."
)
# the brain may only trigger commands that start with one of these
ALLOWED_ACTIONS = ("open ", "go to ", "close ", "search for ", "volume ", "mute", "screenshot", "lock", "battery",
                   "cpu usage", "find file ", "write code ", "play chess", "show desktop", "pause music", "play music",
                   "next song", "previous song", "time", "date")


def split_actions(reply: str) -> tuple[str, list[str]]:
    """'Sure, opening it.\nDO: open chrome'  ->  ('Sure, opening it.', ['open chrome'])"""
    text, _, tail = reply.partition("DO:")
    commands = [c.strip().strip("`*. ") for c in re.split(r"\n|DO:", tail) if c.strip()]
    return text.strip(), commands[:2]


KEY_COMMANDS = {
    ("volume up", "louder", "turn it up"): ([0xAF], 5, ""),
    ("volume down", "quieter", "turn it down"): ([0xAE], 5, ""),
    ("mute", "unmute"): ([0xAD], 1, ""),
    ("pause music", "resume music", "play music"): ([0xB3], 1, ""),
    ("next song", "skip song", "next track"): ([0xB0], 1, ""),
    ("previous song", "previous track"): ([0xB1], 1, ""),
    ("screenshot", "take a screenshot"): ([0x5B, 0x10, 0x53], 1, "Drag over the area you want."),
    ("show desktop", "minimize everything", "minimise everything"): ([0x5B, 0x44], 1, "Desktop."),
}

HELP_TEXT = (
    "Try: open <any app>, go to youtube.com, search for <thing>, volume up/down, mute, pause music, next song, "
    "screenshot, show desktop, lock computer, shutdown, restart, remember my name is X, note <text>, time. "
    "Apps: close <app>, switch window, close/minimize/maximize window, type <text>, press <keys>, scroll down/up, "
    "battery, cpu usage. Files: open folder <downloads>, find file <name>, open file <name>, create folder/file <name>. "
    "Code: write code <what you want>, run it, run file <name>. "
    "Chess: play chess, then click, drag or say moves like e4 or knight to f3; also hint, undo, new game, resign, flip the board, "
    "who is winning, strength 1700, easier, harder, talk more, talk less. "
    "Memory: I remember every chat. search memory <topic>, memory stats. "
    "Or just talk naturally, like 'could we go to chrome' or 'I am bored'. Anything else, we just talk."
)

SETUP_TEXT = (
    "Setup: 1) Offline brain: install Ollama from ollama.com, then run: ollama pull llama3.2:3b. "
    "2) Free online brain: make a free key at console.groq.com, then click the Key button and paste it."
)


def press_keys(codes: list[int], repeat: int = 1) -> None:
    user32 = ctypes.windll.user32  # type: ignore[attr-defined]
    for _ in range(repeat):
        for code in codes:
            user32.keybd_event(code, 0, 0, 0)
        for code in reversed(codes):
            user32.keybd_event(code, 0, 2, 0)


def find_shortcuts() -> dict[str, Path]:
    roots = [Path(os.environ.get("ProgramData", "")) / "Microsoft/Windows/Start Menu/Programs",
             Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs"]
    found: dict[str, Path] = {}
    for root in roots:
        if root.exists():
            for link in root.rglob("*.lnk"):
                found[link.stem.lower()] = link
    return found


# ======================= look & feel =======================
STYLE = """
QWidget { background: #0b0e1c; color: #e6e9ff; font-family: 'Segoe UI'; font-size: 13px; }
QTextEdit { background: #121733; border: 1px solid #232a52; border-radius: 14px; padding: 12px; font-size: 14px; }
QLineEdit { background: #121733; border: 1px solid #2c3566; border-radius: 12px; padding: 10px 14px; font-size: 14px; }
QLineEdit:focus { border: 1px solid #5aa9ff; }
QPushButton { background: #1b2350; border: 1px solid #2c3566; border-radius: 12px; padding: 10px 16px; }
QPushButton:hover { background: #27327a; }
QPushButton#talk { background: #2b6cff; border: none; font-weight: 600; }
QPushButton#talk:hover { background: #4a82ff; }
QCheckBox { spacing: 8px; color: #9aa3cf; }
QComboBox { background: #1b2350; border: 1px solid #2c3566; border-radius: 12px; padding: 9px 14px; }
QComboBox QAbstractItemView { background: #121733; color: #e6e9ff; selection-background-color: #2b6cff; }
"""
SUB_ON = "background: rgba(0, 0, 0, 160); border-radius: 14px; padding: 10px 16px; font-size: 17px; color: #ffffff;"
SUB_OFF = "background: transparent; color: transparent;"

STATE_COLORS = {"idle": "#5aa9ff", "listening": "#3ddc97", "thinking": "#ffc857", "speaking": "#ff7ac6"}
STATE_LABELS = {"idle": "Ready", "listening": "Listening", "thinking": "Thinking", "speaking": "Speaking"}
SPEAKER_COLORS = {"You": "#7fd1ff", "Assistant": "#ff9ad5", "Assistant (online)": "#ff9ad5",
                  "Assistant (offline)": "#ffc27a", "System": "#8b93b5"}
SKIN, SKIN_SHADE = "#f8d9c6", "#e9b9a2"
HAIR, HAIR_DARK, HAIR_LIGHT = "#3b2f7a", "#2a2058", "#6a5bd1"


class Bridge(QObject):
    """Lets background threads run a function on the window's own thread."""
    call = pyqtSignal(object)

    def __init__(self) -> None:
        super().__init__()
        self.call.connect(self._run)

    @pyqtSlot(object)
    def _run(self, func) -> None:
        func()


class Root:
    """Tiny stand-in so the old logic (root.after / root.title) keeps working unchanged."""

    def __init__(self, bridge: Bridge, window: QWidget) -> None:
        self.bridge, self.window = bridge, window

    def after(self, _ms: int, func, *args) -> None:
        self.bridge.call.emit(partial(func, *args))

    def title(self) -> str:
        return self.window.windowTitle()


class MainWindow(QWidget):
    def closeEvent(self, event) -> None:  # noqa: N802
        winsound.PlaySound(None, winsound.SND_PURGE)
        event.accept()
        os._exit(0)  # background threads (whisper, ollama) shouldn't keep the process alive


def with_alpha(color: QColor, alpha: float) -> QColor:
    new = QColor(color)
    new.setAlpha(int(max(0, min(255, alpha))))
    return new


class AvatarWidget(QWidget):
    """The animated character: idle breathing, blinking, eye movement, lip-sync, and a state ring."""

    def __init__(self, app: "Assistant") -> None:
        super().__init__()
        self.app = app
        self.setMinimumSize(360, 420)
        self.t0 = time.time()
        self.mouth = 0.0
        self.tilt = 0.0
        self.look = [0.0, 0.0]
        self.look_target = [0.0, 0.0]
        self.next_look = 0.0
        self.blink_start = 0.0
        self.next_blink = time.time() + 2.5
        self.particles = [[random.random(), random.random(), random.uniform(1.0, 3.2), random.uniform(0.015, 0.06)]
                          for _ in range(38)]  # x, y, size, speed
        self.images = self.load_images()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(33)  # ~30 fps

    def load_images(self) -> dict[str, QPixmap]:
        folder = Path(__file__).resolve().parent / "avatar"
        images: dict[str, QPixmap] = {}
        for name in ("closed", "half", "open", "blink"):
            path = folder / f"{name}.png"
            if path.exists():
                pixmap = QPixmap(str(path))
                if not pixmap.isNull():
                    images[name] = pixmap
        return images if "closed" in images and "open" in images else {}

    def state(self) -> str:
        if self.app.speaking:
            return "speaking"
        if self.app.listening:
            return "listening"
        if self.app.busy:
            return "thinking"
        return "idle"

    def tick(self) -> None:
        now, state = time.time(), self.state()
        target = self.app.mouth_level() if state == "speaking" else 0.0
        self.mouth += (target - self.mouth) * 0.55
        tilt_target = {"listening": 6.0, "thinking": -4.0}.get(state, 0.0)
        self.tilt += (tilt_target - self.tilt) * 0.1
        if now > self.next_blink:
            self.blink_start = now
            self.next_blink = now + random.choice((random.uniform(2.5, 6.0), 0.35))  # sometimes a double blink
        if state == "thinking":
            self.look_target = [6.0, -5.0]
        elif now > self.next_look:
            self.look_target = [0.0, 0.0] if state == "listening" else [random.uniform(-3, 3), random.uniform(-2, 2)]
            self.next_look = now + random.uniform(1.2, 3.5)
        for i in (0, 1):
            self.look[i] += (self.look_target[i] - self.look[i]) * 0.15
        for particle in self.particles:
            particle[1] -= particle[3] * 0.033
            if particle[1] < -0.05:
                particle[1], particle[0] = 1.05, random.random()
        self.update()

    def blink_open(self, now: float) -> float:
        phase = (now - self.blink_start) / 0.18
        return abs(2 * phase - 1) if 0 <= phase <= 1 else 1.0

    # ---------- painting ----------
    def paintEvent(self, _event) -> None:  # noqa: N802
        now = time.time()
        t = now - self.t0
        state = self.state()
        accent = QColor(STATE_COLORS[state])
        w, h = self.width(), self.height()
        s = min(w / 430.0, h / 500.0)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, w, h), 18, 18)
        p.setClipPath(clip)
        background = QLinearGradient(0, 0, 0, h)
        background.setColorAt(0, QColor("#151b36"))
        background.setColorAt(1, QColor("#0a0d1a"))
        p.fillRect(QRectF(0, 0, w, h), QBrush(background))
        self.draw_particles(p, w, h, t, accent, s)
        cx, cy = w / 2, h * 0.53
        self.draw_ring(p, cx, cy - 10 * s, s, t, state, accent)
        sway = math.sin(t * 0.7) * 5
        bob = math.sin(t * 1.1) * 3 - (self.mouth * 4 if state == "speaking" else 0)
        breath = 1 + 0.012 * math.sin(t * 1.7)
        p.save()
        p.translate(cx + sway * s, cy + bob * s)
        p.rotate(self.tilt + math.sin(t * 0.5) * 1.2)
        p.scale(s * breath, s * breath)
        if self.images:
            self.draw_image(p, now)
        else:
            self.draw_character(p, state, accent, t, now)
        p.restore()
        font = QFont("Segoe UI", 11)
        font.setBold(True)
        p.setFont(font)
        p.setPen(accent)
        p.drawText(QPointF(20, 32), "● " + STATE_LABELS[state])
        p.end()

    def draw_particles(self, p: QPainter, w: float, h: float, t: float, accent: QColor, s: float) -> None:
        p.setPen(Qt.PenStyle.NoPen)
        for x, y, size, _speed in self.particles:
            alpha = 40 + 50 * (0.5 + 0.5 * math.sin(t * 1.5 + x * 12))
            p.setBrush(with_alpha(accent, alpha))
            radius = size * max(0.8, s)
            p.drawEllipse(QPointF(x * w + math.sin(t * 0.8 + y * 9) * 10, y * h), radius, radius)

    def draw_ring(self, p: QPainter, cx: float, cy: float, s: float, t: float, state: str, accent: QColor) -> None:
        r = 170 * s
        level = self.mouth
        glow = QRadialGradient(QPointF(cx, cy), r * 1.5)
        glow.setColorAt(0.0, with_alpha(accent, 70 + 90 * level))
        glow.setColorAt(0.65, with_alpha(accent, 25 + 25 * level))
        glow.setColorAt(1.0, with_alpha(accent, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(glow))
        p.drawEllipse(QPointF(cx, cy), r * 1.5, r * 1.5)
        p.setBrush(Qt.BrushStyle.NoBrush)
        base = r + (4 + 3 * math.sin(t * 1.4)) * s if state == "idle" else r
        p.setPen(QPen(with_alpha(accent, 90), max(1.5, 2 * s)))
        p.drawEllipse(QPointF(cx, cy), base, base)
        if state == "listening":  # bars that dance with your voice
            mic = self.app.mic_level
            p.setPen(QPen(with_alpha(accent, 220), max(2.0, 3 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for i in range(56):
                angle = i / 56 * 2 * math.pi
                amp = (4 + 34 * mic * (0.45 + 0.55 * abs(math.sin(t * 7 + i * 0.8)))) * s
                inner = r + 4 * s
                p.drawLine(QPointF(cx + math.cos(angle) * inner, cy + math.sin(angle) * inner),
                           QPointF(cx + math.cos(angle) * (inner + amp), cy + math.sin(angle) * (inner + amp)))
        elif state == "thinking":  # three spinning arcs
            p.setPen(QPen(with_alpha(accent, 230), max(3.0, 4 * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            rect = QRectF(cx - r, cy - r, 2 * r, 2 * r)
            for k in range(3):
                p.drawArc(rect, int(((t * 160) + k * 120) % 360 * 16), 70 * 16)
        elif state == "speaking":  # ripples
            for k in range(3):
                phase = (t * 1.2 + k / 3) % 1.0
                ripple = r + (10 + 36 * phase) * s
                p.setPen(QPen(with_alpha(accent, 150 * (1 - phase)), max(1.5, 2 * s)))
                p.drawEllipse(QPointF(cx, cy), ripple, ripple)

    def draw_image(self, p: QPainter, now: float) -> None:
        m = self.mouth
        if "blink" in self.images and self.blink_open(now) < 0.3:
            key = "blink"
        elif m > 0.55:
            key = "open"
        elif m > 0.2:
            key = "half" if "half" in self.images else ("open" if m > 0.35 else "closed")
        else:
            key = "closed"
        pixmap = self.images[key]
        height = 440.0
        width = height * pixmap.width() / pixmap.height()
        p.drawPixmap(QRectF(-width / 2, -215, width, height), pixmap, QRectF(pixmap.rect()))

    def draw_eye(self, p: QPainter, ex: float, ey: float, openness: float) -> None:
        w, h = 40.0, 46.0 * openness
        if openness < 0.18:  # closed: a little curve
            p.setPen(QPen(QColor(HAIR_DARK), 3.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawArc(QRectF(ex - w / 2, ey - 8, w, 16), 200 * 16, 140 * 16)
            return
        rect = QRectF(ex - w / 2, ey - h / 2, w, h)
        shape = QPainterPath()
        shape.addEllipse(rect)
        ix, iy = ex + self.look[0], ey + self.look[1]
        p.save()
        p.setClipPath(shape)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(rect)
        iris = QRadialGradient(QPointF(ix, iy - 4), 20)
        iris.setColorAt(0.0, QColor("#8fe0ff"))
        iris.setColorAt(0.6, QColor("#3a7bd5"))
        iris.setColorAt(1.0, QColor("#1a3f8a"))
        p.setBrush(QBrush(iris))
        p.drawEllipse(QPointF(ix, iy), 14, 18)
        p.setBrush(QColor("#0d1330"))
        p.drawEllipse(QPointF(ix, iy), 6.5, 8.5)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QPointF(ix - 6, iy - 8), 5, 5)
        p.setBrush(QColor(255, 255, 255, 200))
        p.drawEllipse(QPointF(ix + 6, iy + 7), 2.5, 2.5)
        p.restore()
        p.setPen(QPen(QColor(HAIR_DARK), 3.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(rect, 12 * 16, 156 * 16)  # upper lash line

    def draw_character(self, p: QPainter, state: str, accent: QColor, t: float, now: float) -> None:
        m = self.mouth
        none, no_brush = Qt.PenStyle.NoPen, Qt.BrushStyle.NoBrush
        round_cap = Qt.PenCapStyle.RoundCap
        p.setPen(none)
        # hair behind the head
        p.setBrush(QColor(HAIR_DARK))
        p.drawEllipse(QRectF(-125, -175, 250, 290))
        p.drawRoundedRect(QRectF(-128, 10, 44, 200), 22, 22)
        p.drawRoundedRect(QRectF(84, 10, 44, 200), 22, 22)
        # neck and shoulders
        p.setBrush(QColor(SKIN_SHADE))
        p.drawRoundedRect(QRectF(-24, 70, 48, 90), 14, 14)
        body = QLinearGradient(0, 140, 0, 330)
        body.setColorAt(0, QColor("#33449e"))
        body.setColorAt(1, QColor("#1a2260"))
        p.setBrush(QBrush(body))
        p.drawRoundedRect(QRectF(-150, 145, 300, 220), 90, 90)
        collar = QPainterPath()
        collar.moveTo(-34, 150)
        collar.lineTo(0, 205)
        collar.lineTo(34, 150)
        collar.closeSubpath()
        p.setBrush(QColor("#f1f3ff"))
        p.drawPath(collar)
        # ears, then the face
        p.setBrush(QColor(SKIN_SHADE))
        p.drawEllipse(QRectF(-94, -12, 20, 32))
        p.drawEllipse(QRectF(74, -12, 20, 32))
        face = QRadialGradient(QPointF(-15, -40), 140)
        face.setColorAt(0, QColor("#fff0e6"))
        face.setColorAt(1, QColor(SKIN))
        p.setBrush(QBrush(face))
        p.drawEllipse(QRectF(-84, -100, 168, 188))
        p.setBrush(QColor(255, 120, 140, 70))  # blush
        p.drawEllipse(QRectF(-70, 28, 36, 18))
        p.drawEllipse(QRectF(34, 28, 36, 18))
        # headset: the glowing dot follows the state colour
        p.setBrush(QColor("#1b1f3d"))
        p.drawEllipse(QPointF(90, 6), 14, 14)
        p.setBrush(with_alpha(accent, 235))
        p.drawEllipse(QPointF(90, 6), 7, 7)
        boom = QPainterPath()
        boom.moveTo(88, 20)
        boom.quadTo(96, 62, 56, 66)
        p.setPen(QPen(QColor("#1b1f3d"), 3, Qt.PenStyle.SolidLine, round_cap))
        p.setBrush(no_brush)
        p.drawPath(boom)
        p.setPen(none)
        p.setBrush(with_alpha(accent, 235))
        p.drawEllipse(QPointF(56, 66), 4.5, 4.5)
        # eyes
        openness = self.blink_open(now)
        for side in (-1, 1):
            self.draw_eye(p, side * 35, 6, openness)
        # nose
        p.setPen(QPen(QColor(SKIN_SHADE), 2.5, Qt.PenStyle.SolidLine, round_cap))
        p.drawLine(QPointF(-1, 24), QPointF(2, 31))
        # mouth
        if m < 0.07:
            p.setPen(QPen(QColor("#b4575a"), 3.2, Qt.PenStyle.SolidLine, round_cap))
            p.setBrush(no_brush)
            p.drawArc(QRectF(-13, 46, 26, 14), 200 * 16, 140 * 16)
        else:
            mw, mh = 18 + 16 * m, 5 + 32 * m
            rect = QRectF(-mw / 2, 50, mw, mh)
            mouth_shape = QPainterPath()
            mouth_shape.addRoundedRect(rect, mw * 0.35, mh * 0.5)
            p.save()
            p.setClipPath(mouth_shape)
            p.setPen(none)
            p.setBrush(QColor("#6b1d2e"))
            p.drawRect(rect)
            if m > 0.25:
                p.setBrush(QColor("#ffffff"))
                p.drawRect(QRectF(-mw * 0.38, 50, mw * 0.76, min(6.0, mh * 0.28)))
            p.setBrush(QColor("#ff8a9a"))
            p.drawEllipse(QRectF(-mw * 0.28, 50 + mh * 0.55, mw * 0.56, mh * 0.6))
            p.restore()
            p.setPen(QPen(QColor("#b4575a"), 2.2))
            p.setBrush(no_brush)
            p.drawPath(mouth_shape)
        # front hair (drawn after the face so the fringe overlaps the forehead)
        hair = QLinearGradient(0, -130, 0, -30)
        hair.setColorAt(0, QColor(HAIR_LIGHT))
        hair.setColorAt(0.35, QColor(HAIR))
        hair.setColorAt(1, QColor(HAIR_DARK))
        p.setPen(none)
        p.setBrush(QBrush(hair))
        p.drawEllipse(QRectF(-96, -130, 192, 92))
        for x in (-72, -45, -18, 10, 38, 66):
            p.drawEllipse(QRectF(x - 20, -62, 40, 32))
        p.drawRoundedRect(QRectF(-100, -70, 28, 112), 14, 14)
        p.drawRoundedRect(QRectF(72, -70, 28, 112), 14, 14)
        p.setPen(QPen(QColor(255, 255, 255, 70), 5, Qt.PenStyle.SolidLine, round_cap))
        p.setBrush(no_brush)
        p.drawArc(QRectF(-66, -122, 132, 64), 35 * 16, 110 * 16)
        # eyebrows (raise when thinking, bounce a little when talking)
        brow = -6.0 if state == "thinking" else -m * 3.0
        p.setPen(QPen(QColor(HAIR_DARK), 4.5, Qt.PenStyle.SolidLine, round_cap))
        for side in (-1, 1):
            path = QPainterPath()
            path.moveTo(side * 56, -24 + brow)
            path.quadTo(side * 36, -38 + brow, side * 15, -30 + brow)
            p.drawPath(path)
        if state == "thinking":  # bobbing dots above the head
            p.setPen(none)
            p.setBrush(with_alpha(accent, 230))
            for i in range(3):
                p.drawEllipse(QPointF(-22 + i * 22, -196 + math.sin(t * 5 + i * 0.9) * 5), 6, 6)


# ======================= chess =======================
_STOCKFISH_CACHE: list[str] = []
CHESS_SETTINGS_FILE = MEMORY_DIR / "chess_settings.json"
CHESS_DEFAULTS = {"theme": "Ocean", "piece_scale": 92, "coordinates": True, "legal_dots": True, "last_move": True,
                  "animate": True, "anim_ms": 220, "commentary": "Occasional", "ai_commentary": True,
                  "speak_moves": True, "strength": "1500", "color": "White", "time": "Normal (0.5s)"}
THEMES = {"Ocean": ("#dfe3f7", "#6d7bc2"), "Classic green": ("#eeeed2", "#769656"), "Wood": ("#f0d9b5", "#b58863"),
          "Slate": ("#cfd3d8", "#5d6b7a"), "Rose": ("#f7e1e7", "#b86b84"), "Midnight": ("#8d96b8", "#2d3354")}
START_COUNT = {1: 8, 2: 2, 3: 2, 4: 2, 5: 1}
PIECE_VALUE = {1: 1, 2: 3, 3: 3, 4: 5, 5: 9}

QUIPS = {
    "blunder": ["Ooh, buddy, that one hurts.", "I think you just hung something. I'm not complaining.",
                "That was a gift, thank you.", "Hmm, are you sure about that one?"],
    "mistake": ["Interesting choice. I like it, for me.", "That loosened things up a bit.",
                "Not your best, but we keep going."],
    "great": ["Nice move, I felt that one.", "Okay, now you're making me think.", "Strong. I didn't love that."],
    "player_capture": ["You took my piece, noted.", "Hey, that one was mine!", "Fair trade, maybe."],
    "player_check": ["Check, huh? Bold.", "Alright, I'll deal with that."],
    "engine_capture": ["Thanks for the piece.", "Mine now.", "I'll take that, thanks."],
    "engine_check": ["Check. Watch your king.", "Check!"],
    "winning": ["I think I'm getting ahead here.", "The position is looking good for me.", "I like where this is going."],
    "losing": ["You're doing well, I'll admit it.", "Okay, I might be in trouble.", "Alright, you have the upper hand."],
    "opening": ["Classic opening.", "A fine start.", "Let's see where this goes."],
    "neutral": ["Your move, buddy.", "Let's see what you do.", "Solid.", "Hmm, interesting.", "Take your time."],
}


def classify_move(delta, engine_cp, player_captured, player_checked, engine_captured, engine_checked, ply) -> str:
    """What was interesting about the last exchange? delta is your move's swing in centipawns (negative = bad for you)."""
    if delta is not None:
        if delta <= -300:
            return "blunder"
        if delta <= -150:
            return "mistake"
        if delta >= 150:
            return "great"
    if engine_checked:
        return "engine_check"
    if engine_cp is not None and engine_cp >= 500:
        return "winning"
    if engine_cp is not None and engine_cp <= -500:
        return "losing"
    if player_checked:
        return "player_check"
    if player_captured:
        return "player_capture"
    if engine_captured:
        return "engine_capture"
    return "opening" if ply <= 2 else "neutral"


def should_comment(mode: str, category: str, quiet_moves: int) -> bool:
    if mode == "Off":
        return False
    if mode == "Chatty":
        return True
    if category in {"blunder", "mistake", "great", "winning", "losing", "player_check"}:
        return quiet_moves >= 1
    return quiet_moves >= 4


def random_quip(category: str, recent: list[str]) -> str:
    pool = QUIPS[category]
    choice = random.choice([q for q in pool if q not in recent] or pool)
    recent.append(choice)
    del recent[:-6]
    return choice


def captured_by(board, color) -> list[int]:
    """Piece types of the opponent that `color` has taken (queens first)."""
    out: list[int] = []
    for piece_type in (5, 4, 3, 2, 1):
        out += [piece_type] * max(0, START_COUNT[piece_type] - len(board.pieces(piece_type, not color)))
    return out


def material(board, color) -> int:
    return sum(value * len(board.pieces(piece_type, color)) for piece_type, value in PIECE_VALUE.items())


def find_stockfish(config: dict) -> str | None:
    """Finds the engine by itself: your Stockfish folder first, then Downloads, then next to this script."""
    saved = config.get("stockfish_path")
    if saved and Path(saved).is_file():
        return str(saved)
    if _STOCKFISH_CACHE and Path(_STOCKFISH_CACHE[0]).is_file():
        return _STOCKFISH_CACHE[0]
    home = Path.home()
    name = "stockfish-windows-x86-64-universal"
    folders = [home / "Downloads" / name, home / "OneDrive" / "Downloads" / name, Path(__file__).resolve().parent,
               home / "Downloads", home / "OneDrive" / "Downloads", Path("C:/Stockfish"), home]
    for base in folders:
        for pattern in ("stockfish*.exe", "*/stockfish*.exe", "stockfish*/stockfish*.exe", "stockfish*/*/stockfish*.exe"):
            for match in sorted(base.glob(pattern)):
                if match.is_file():
                    _STOCKFISH_CACHE[:] = [str(match)]
                    return str(match)
    return None


def spoken_to_candidates(text: str) -> list[str]:
    """'knight to f three' -> ['Nf3', ...]. Several spellings are returned; the board picks the legal one."""
    t = re.sub(r"[,.!?]", " ", text.lower())
    for word, digit in (("one", "1"), ("two", "2"), ("three", "3"), ("four", "4"), ("five", "5"), ("six", "6"),
                        ("seven", "7"), ("eight", "8")):
        t = re.sub(rf"\b{word}\b", digit, t)
    if re.search(r"\bcastl\w*", t):
        return ["O-O-O"] if re.search(r"queen|long", t) else ["O-O"]
    for word in ("takes", "captures", "capture", "take"):
        t = re.sub(rf"\b{word}\b", "x", t)
    for word, letter in (("knight", "N"), ("night", "N"), ("bishop", "B"), ("rook", "R"), ("queen", "Q"), ("king", "K")):
        t = re.sub(rf"\b{word}\b", letter, t)
    t = re.sub(r"\b(pawn|move|moves|play|my|i|the|go|to|on|at|with|and|then)\b", " ", t)
    s = re.sub(r"\s+", "", t).replace("-", "")
    if not s:
        return []
    out = [s, s[0].upper() + s[1:]]
    if re.search(r"[a-h][18]$", s):
        out += [s + "=Q", s[0].upper() + s[1:] + "=Q"]
    return list(dict.fromkeys(out))


# ---- vector pieces (designed on a 100x100 canvas, shared by the board, captured trays and promotion menu) ----
# Piece shapes on a 100x100 canvas (y points down). Elements:
#   ("fill", path)   filled + outlined      ("line", path)  outline-colour stroke only
#   ("ball", x, y, r) filled circle + outline   ("dot", x, y, r) small outline-colour dot
BASE = [("fill", "M 26 78 L 74 78 L 76 84 L 24 84 Z"),
        ("fill", "M 22 84 L 78 84 Q 80 84 80 86 L 80 90 Q 80 92 78 92 L 22 92 Q 20 92 20 90 L 20 86 Q 20 84 22 84 Z")]

PIECES = {
    1: [  # pawn
        ("fill", "M 42 52 C 42 64 35 71 31 78 L 69 78 C 65 71 58 64 58 52 Z"),
        ("fill", "M 36 50 Q 50 44 64 50 L 62 56 Q 50 60 38 56 Z"),
        ("ball", 50, 34, 12),
    ] + BASE,
    4: [  # rook
        ("fill", "M 33 42 L 36 70 L 64 70 L 67 42 Z"),
        ("fill", "M 28 20 L 38 20 L 38 26 L 45 26 L 45 20 L 55 20 L 55 26 L 62 26 L 62 20 L 72 20 L 72 38 Q 50 44 28 38 Z"),
        ("fill", "M 31 70 L 69 70 L 74 78 L 26 78 Z"),
        ("line", "M 30 38 Q 50 44 70 38"),
    ] + BASE,
    3: [  # bishop
        ("fill", "M 41 52 C 41 64 33 70 29 78 L 71 78 C 67 70 59 64 59 52 Z"),
        ("fill", "M 36 50 Q 50 44 64 50 L 62 56 Q 50 60 38 56 Z"),
        ("fill", "M 50 20 C 66 30 64 48 60 50 L 40 50 C 36 48 34 30 50 20 Z"),
        ("ball", 50, 16, 5),
        ("line", "M 44 30 L 54 40"),
    ] + BASE,
    5: [  # queen
        ("fill", "M 40 52 C 40 64 33 70 29 78 L 71 78 C 67 70 60 64 60 52 Z"),
        ("fill", "M 26 28 L 38 56 L 38 30 L 50 56 L 62 30 L 62 56 L 74 28 L 70 62 Q 50 70 30 62 Z"),
        ("ball", 26, 24, 5), ("ball", 38, 20, 5), ("ball", 50, 18, 5), ("ball", 62, 20, 5), ("ball", 74, 24, 5),
        ("line", "M 33 62 Q 50 68 67 62"),
    ] + BASE,
    6: [  # king
        ("fill", "M 40 52 C 40 64 33 70 29 78 L 71 78 C 67 70 60 64 60 52 Z"),
        ("fill", "M 32 36 C 32 28 68 28 68 36 L 68 62 Q 50 70 32 62 Z"),
        ("fill", "M 46 8 L 54 8 L 54 14 L 60 14 L 60 21 L 54 21 L 54 30 L 46 30 L 46 21 L 40 21 L 40 14 L 46 14 Z"),
        ("line", "M 34 52 Q 50 58 66 52"),
    ] + BASE,
    2: [  # knight (faces left)
        ("fill", "M 30 78 C 30 62 34 52 44 46 C 38 44 30 46 24 50 C 20 48 20 42 24 38 C 30 34 34 28 36 20 L 42 14 L 46 22 C 62 24 74 38 74 58 C 74 66 72 72 74 78 Z"),
        ("line", "M 56 28 C 62 36 62 48 58 58"),
        ("dot", 40, 31, 2.6), ("dot", 25, 43, 1.8),
    ] + BASE,
}




def tokens(path: str):
    out, cur = [], None
    for part in path.replace(",", " ").split():
        if part.isalpha():
            cur = [part, []]
            out.append(cur)
        else:
            cur[1].append(float(part))
    return out


_PIECE_PATHS: dict[int, list] = {}


def _build_piece_paths(piece_type: int) -> list:
    out = []
    for element in PIECES[piece_type]:
        kind = element[0]
        path = QPainterPath()
        if kind in ("ball", "dot"):
            path.addEllipse(QPointF(element[1], element[2]), element[3], element[3])
        else:
            for command, n in tokens(element[1]):
                if command == "M":
                    path.moveTo(n[0], n[1])
                elif command == "L":
                    path.lineTo(n[0], n[1])
                elif command == "C":
                    path.cubicTo(n[0], n[1], n[2], n[3], n[4], n[5])
                elif command == "Q":
                    path.quadTo(n[0], n[1], n[2], n[3])
                elif command == "Z":
                    path.closeSubpath()
        out.append((kind, path))
    return out


def draw_piece_shape(p: QPainter, piece_type: int, white: bool, x: float, y: float, size: float, opacity: float = 1.0) -> None:
    if piece_type not in _PIECE_PATHS:
        _PIECE_PATHS[piece_type] = _build_piece_paths(piece_type)
    fill = QColor("#f7f7f7" if white else "#34374a")
    edge = QColor("#17181f" if white else "#0a0b12")
    detail = QColor("#17181f" if white else "#9aa0c8")
    p.save()
    p.translate(x, y)
    p.scale(size / 100.0, size / 100.0)
    p.setOpacity(opacity)
    line_width = max(1.6, 140.0 / max(size, 1.0))  # ~1.4 px on screen, even for the small captured pieces
    outline = QPen(edge, line_width)
    outline.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    outline.setCapStyle(Qt.PenCapStyle.RoundCap)
    detail_pen = QPen(detail, line_width)
    detail_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    for kind, path in _PIECE_PATHS[piece_type]:
        if kind in ("fill", "ball"):
            p.setPen(outline)
            p.setBrush(fill)
        elif kind == "line":
            p.setPen(detail_pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
        else:  # dot
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(detail)
        p.drawPath(path)
    p.restore()


class EvalBar(QWidget):
    """Slim bar showing who is ahead. Slides smoothly when the evaluation changes."""

    def __init__(self, game: "ChessWindow") -> None:
        super().__init__()
        self.game = game
        self.target = 0.5
        self.shown = 0.5
        self.text = "0.0"
        self.setFixedWidth(26)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(30)

    def set_eval(self, cp: int | None) -> None:
        if cp is None:
            return
        self.target = 1 / (1 + math.exp(-cp / 400.0))  # 0 = black winning, 1 = white winning
        self.text = f"M{'+' if cp > 0 else '-'}" if abs(cp) >= 9000 else f"{cp / 100:+.1f}"

    def tick(self) -> None:
        if abs(self.target - self.shown) > 0.002:
            self.shown += (self.target - self.shown) * 0.2
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, w, h), 8, 8)
        p.setClipPath(clip)
        white_bottom = self.game.white_bottom()
        white_h = h * self.shown
        p.fillRect(QRectF(0, 0, w, h), QColor("#1a1d33"))
        if white_bottom:
            p.fillRect(QRectF(0, h - white_h, w, white_h), QColor("#f1f3ff"))
        else:
            p.fillRect(QRectF(0, 0, w, white_h), QColor("#f1f3ff"))
        font = QFont("Segoe UI")
        font.setPixelSize(10)
        font.setBold(True)
        p.setFont(font)
        white_on_bottom_half = self.shown > 0.5
        p.setPen(QColor("#10132a" if white_on_bottom_half else "#cfd6ff"))
        p.drawText(QRectF(0, (h - 20) if white_bottom == white_on_bottom_half else 4, w, 16), Qt.AlignmentFlag.AlignCenter, self.text)
        p.end()


class CapturedBar(QWidget):
    """Row of pieces one side has captured, plus the material lead."""

    def __init__(self, game: "ChessWindow") -> None:
        super().__init__()
        self.game = game
        self.color = True  # whose captures this row shows
        self.name = ""
        self.setFixedHeight(34)

    def paintEvent(self, _event) -> None:  # noqa: N802
        game = self.game
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont("Segoe UI")
        font.setPixelSize(14)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor("#cfd6ff"))
        p.drawText(QRectF(2, 0, 190, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.name)
        x = 190
        board = game.board
        for piece_type in captured_by(board, self.color):
            draw_piece_shape(p, piece_type, not self.color, x, 4, 26)
            x += 15
        lead = material(board, self.color) - material(board, not self.color)
        if lead > 0:
            font.setPixelSize(12)
            p.setFont(font)
            p.setPen(QColor("#3ddc97"))
            p.drawText(QRectF(x + 14, 0, 50, self.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, f"+{lead}")
        p.end()


class ChessBoard(QWidget):
    """The board: themes, vector pieces, sliding animation, drag-and-drop and click-to-move."""

    def __init__(self, game: "ChessWindow") -> None:
        super().__init__()
        self.game = game
        self.setMinimumSize(420, 420)
        self.anim: dict | None = None
        self.drag_from: int | None = None
        self.drag_pos: QPointF | None = None
        self.dragging = False
        self.skip_anim = False
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self.anim_tick)

    # ---- geometry ----
    def layout_info(self) -> tuple[float, float, float]:
        size = min(self.width(), self.height())
        return (self.width() - size) / 2, (self.height() - size) / 2, size / 8

    def square_xy(self, square: int) -> tuple[float, float]:
        ox, oy, sq = self.layout_info()
        file, rank = square % 8, square // 8
        col, row = (file, 7 - rank) if self.game.white_bottom() else (7 - file, rank)
        return ox + col * sq, oy + row * sq

    def square_at(self, pos) -> int | None:
        ox, oy, sq = self.layout_info()
        col, row = int((pos.x() - ox) // sq), int((pos.y() - oy) // sq)
        if not (0 <= col < 8 and 0 <= row < 8):
            return None
        file, rank = (col, 7 - row) if self.game.white_bottom() else (7 - col, row)
        return rank * 8 + file

    # ---- animation ----
    def animate(self, move, piece) -> None:
        if not self.game.settings["animate"] or piece is None or self.skip_anim:
            return
        self.anim = {"from": move.from_square, "to": move.to_square, "piece": piece, "t0": time.time(),
                     "dur": max(0.05, self.game.settings["anim_ms"] / 1000)}
        self.anim_timer.start(16)

    def anim_tick(self) -> None:
        if self.anim and time.time() - self.anim["t0"] >= self.anim["dur"]:
            self.anim = None
            self.anim_timer.stop()
        self.update()

    # ---- mouse ----
    def mousePressEvent(self, event) -> None:  # noqa: N802
        square = self.square_at(event.position())
        if square is None:
            return
        game = self.game
        game.click(square)
        if game.selected == square and not game.over and not game.thinking:  # picked up one of my pieces: may drag it
            self.drag_from, self.drag_pos, self.dragging = square, event.position(), False

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self.drag_from is None:
            return
        start_x, start_y = self.square_xy(self.drag_from)
        sq = self.layout_info()[2]
        if not self.dragging and (abs(event.position().x() - (start_x + sq / 2)) > 8 or abs(event.position().y() - (start_y + sq / 2)) > 8):
            self.dragging = True
        self.drag_pos = event.position()
        if self.dragging:
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self.drag_from is not None and self.dragging:
            target = self.square_at(event.position())
            origin = self.drag_from
            self.drag_from, self.dragging = None, False
            if target is not None and target != origin and target in self.game.targets:
                self.skip_anim = True  # the piece is already where you dropped it
                self.game.click(target)
                self.skip_anim = False
        self.drag_from, self.dragging, self.drag_pos = None, False, None
        self.update()

    # ---- painting ----
    def paintEvent(self, _event) -> None:  # noqa: N802
        game = self.game
        board, settings = game.board, game.settings
        light, dark = (QColor(c) for c in THEMES.get(settings["theme"], THEMES["Ocean"]))
        ox, oy, sq = self.layout_info()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        check_square = board.king(board.turn) if board.is_check() else None
        label_font = QFont("Segoe UI")
        label_font.setPixelSize(max(8, int(sq * 0.16)))
        label_font.setBold(True)
        p.setFont(label_font)
        hint = (game.hint_move.from_square, game.hint_move.to_square) if game.hint_move else ()
        size = sq * settings["piece_scale"] / 100.0
        anim = self.anim
        hide = {self.drag_from} if self.dragging else set()
        if anim:
            hide.add(anim["to"])
        for square in range(64):
            x, y = self.square_xy(square)
            rect = QRectF(x, y, sq, sq)
            is_dark = (square % 8 + square // 8) % 2 == 0
            p.fillRect(rect, dark if is_dark else light)
            if settings["last_move"] and game.last_move and square in (game.last_move.from_square, game.last_move.to_square):
                p.fillRect(rect, QColor(255, 214, 80, 120))
            if square in hint:
                p.fillRect(rect, QColor(70, 140, 255, 150))
            if square == game.selected:
                p.fillRect(rect, QColor(61, 220, 151, 140))
            if square == check_square:
                glow = QRadialGradient(QPointF(x + sq / 2, y + sq / 2), sq * 0.7)
                glow.setColorAt(0.0, QColor(255, 60, 60, 220))
                glow.setColorAt(1.0, QColor(255, 60, 60, 0))
                p.fillRect(rect, QBrush(glow))
            if settings["coordinates"]:
                p.setPen(light if is_dark else dark)
                if (game.white_bottom() and square // 8 == 0) or (not game.white_bottom() and square // 8 == 7):
                    p.drawText(QPointF(x + sq * 0.82, y + sq * 0.95), "abcdefgh"[square % 8])
                if (game.white_bottom() and square % 8 == 0) or (not game.white_bottom() and square % 8 == 7):
                    p.drawText(QPointF(x + sq * 0.05, y + sq * 0.2), str(square // 8 + 1))
        for square in range(64):
            piece = board.piece_at(square)
            if piece and square not in hide:
                x, y = self.square_xy(square)
                draw_piece_shape(p, piece.piece_type, piece.color, x + (sq - size) / 2, y + (sq - size) / 2, size)
        if settings["legal_dots"]:
            for square in game.targets:
                x, y = self.square_xy(square)
                center = QPointF(x + sq / 2, y + sq / 2)
                if board.piece_at(square):
                    p.setPen(QPen(QColor(20, 24, 50, 150), sq * 0.08))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawEllipse(center, sq * 0.44, sq * 0.44)
                else:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(20, 24, 50, 105))
                    p.drawEllipse(center, sq * 0.15, sq * 0.15)
        if anim:  # the piece that just moved glides from its old square to its new one
            progress = min(1.0, (time.time() - anim["t0"]) / anim["dur"])
            eased = 1 - (1 - progress) ** 3
            x0, y0 = self.square_xy(anim["from"])
            x1, y1 = self.square_xy(anim["to"])
            piece = anim["piece"]
            draw_piece_shape(p, piece.piece_type, piece.color, x0 + (x1 - x0) * eased + (sq - size) / 2,
                             y0 + (y1 - y0) * eased + (sq - size) / 2, size)
        if self.dragging and self.drag_pos is not None and self.drag_from is not None:
            piece = board.piece_at(self.drag_from)
            if piece:
                big = size * 1.12
                draw_piece_shape(p, piece.piece_type, piece.color, self.drag_pos.x() - big / 2, self.drag_pos.y() - big / 2, big)
        p.end()


CHESS_STYLE = """
QTabWidget::pane { border: 1px solid #232a52; border-radius: 12px; background: #0f1330; top: -1px; }
QTabBar::tab { background: #151a3a; color: #9aa3cf; padding: 8px 18px; border-top-left-radius: 10px;
               border-top-right-radius: 10px; margin-right: 2px; }
QTabBar::tab:selected { background: #27327a; color: #ffffff; }
QSlider::groove:horizontal { height: 6px; background: #232a52; border-radius: 3px; }
QSlider::handle:horizontal { background: #5aa9ff; width: 16px; margin: -5px 0; border-radius: 8px; }
"""


class ChessWindow(QWidget):
    """You against Stockfish, with a talkative Jarvis. Click, drag, or say your moves."""
    # strength -> ("elo", rating) uses Stockfish's built-in rating limiter; ("skill", n) is its 0-20 skill scale
    STRENGTHS = {"Beginner (~800)": ("skill", 0), "1350": ("elo", 1350), "1500": ("elo", 1500), "1700": ("elo", 1700),
                 "1900": ("elo", 1900), "2100": ("elo", 2100), "2400": ("elo", 2400), "Maximum": ("skill", 20)}
    TIMES = {"Fast (0.2s)": 0.2, "Normal (0.5s)": 0.5, "Deep (1.5s)": 1.5}

    def __init__(self, assistant: "Assistant") -> None:
        super().__init__()
        import chess
        import chess.engine
        self.chess = chess
        self.assistant = assistant
        self.settings = dict(CHESS_DEFAULTS)
        try:
            self.settings.update(json.loads(CHESS_SETTINGS_FILE.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
        self.board = chess.Board()
        self.player_color = chess.WHITE
        self.flip = False
        self.sans: list[str] = []
        self.last_move = None
        self.hint_move = None
        self.selected: int | None = None
        self.targets: set[int] = set()
        self.thinking = False
        self.over = False
        self.game_id = 0
        self.engine = None
        self.engine_strength: str | None = None
        self.prev_eval: int | None = 0
        self.last_cp: int | None = 0
        self.quiet_moves = 2  # so the first big moment can already get a comment
        self.recent_quips: list[str] = []
        self.player_captured = False
        self.player_checked = False
        self.last_player_san = ""
        self.bubble_token = 0
        self.engine_lock = threading.Lock()
        self.skip_announce = False
        self.build_ui()
        for keys, action in (("Ctrl+Z", self.undo), ("Ctrl+N", self.new_game), ("F", self.flip_board), ("H", self.hint)):
            QShortcut(QKeySequence(keys), self).activated.connect(action)
        self.skip_announce = True  # the assistant introduces the game itself
        self.new_game()
        self.skip_announce = False

    # ---------- window ----------
    def build_ui(self) -> None:
        self.setWindowTitle("Jarvis Chess")
        self.resize(1080, 820)
        self.setMinimumSize(920, 680)
        self.setStyleSheet(STYLE + CHESS_STYLE)
        self.view = ChessBoard(self)
        self.eval_bar = EvalBar(self)
        self.top_bar, self.bottom_bar = CapturedBar(self), CapturedBar(self)
        self.status = QLabel("Your move. You are white.")
        self.status.setStyleSheet("font-size: 15px; font-weight: 600; color: #cfd6ff;")
        self.bubble = QLabel("")
        self.bubble.setWordWrap(True)
        self.bubble.setMinimumHeight(40)
        self.bubble.setStyleSheet("color: #ff9ad5; font-size: 14px; font-style: italic;")
        board_row = QHBoxLayout()
        board_row.setSpacing(8)
        board_row.addWidget(self.eval_bar)
        board_row.addWidget(self.view, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(self.top_bar)
        left.addLayout(board_row, 1)
        left.addWidget(self.bottom_bar)
        left.addWidget(self.status)
        left.addWidget(self.bubble)
        tabs = QTabWidget()
        tabs.setFixedWidth(350)
        tabs.addTab(self.build_game_tab(), "Game")
        tabs.addTab(self.build_settings_tab(), "Settings")
        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(14)
        outer.addLayout(left, 1)
        outer.addWidget(tabs)

    def build_game_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(10)
        self.moves_view = QTextEdit()
        self.moves_view.setReadOnly(True)
        self.moves_view.setFont(QFont("Consolas", 12))
        layout.addWidget(self.moves_view, 1)
        grid = QGridLayout()
        grid.setSpacing(8)
        talk = QPushButton("🎙 Talk to Jarvis")
        talk.setObjectName("talk")
        talk.clicked.connect(self.assistant.listen)
        grid.addWidget(talk, 0, 0, 1, 3)
        for index, (label, action) in enumerate((("New game", self.new_game), ("Undo", self.undo), ("💡 Hint", self.hint),
                                                 ("Flip board", self.flip_board), ("Resign", self.resign))):
            button = QPushButton(label)
            button.clicked.connect(action)
            grid.addWidget(button, 1 + index // 3, index % 3)
        layout.addLayout(grid)
        tip = QLabel("Click or drag pieces, or say a move: “knight to f3”. Shortcuts: Ctrl+Z undo, Ctrl+N new, F flip, H hint.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color: #7e87b5; font-size: 12px;")
        layout.addWidget(tip)
        return page

    def build_settings_tab(self) -> QWidget:
        page = QWidget()
        grid = QGridLayout(page)
        grid.setSpacing(10)
        grid.setColumnStretch(1, 1)
        s = self.settings
        row = [0]

        def add(label: str, widget: QWidget) -> None:
            grid.addWidget(QLabel(label), row[0], 0)
            grid.addWidget(widget, row[0], 1)
            row[0] += 1

        def combo(key: str, items: list[str]) -> QComboBox:
            box = QComboBox()
            box.addItems(items)
            box.setCurrentText(str(s[key]) if str(s[key]) in items else items[0])
            box.currentTextChanged.connect(lambda text, k=key: self.change(k, text))
            return box

        def check(key: str, text: str) -> None:
            box = QCheckBox(text)
            box.setChecked(bool(s[key]))
            box.toggled.connect(lambda on, k=key: self.change(k, on))
            grid.addWidget(box, row[0], 0, 1, 2)
            row[0] += 1

        def heading(text: str) -> None:
            label = QLabel(text)
            label.setStyleSheet("font-weight: 700; color: #cfd6ff; padding-top: 6px;")
            grid.addWidget(label, row[0], 0, 1, 2)
            row[0] += 1

        heading("Opponent")
        add("Strength", combo("strength", list(self.STRENGTHS)))
        add("Play as", combo("color", ["White", "Black", "Random"]))
        add("Think time", combo("time", list(self.TIMES)))
        heading("Board")
        add("Theme", combo("theme", list(THEMES)))
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(70, 100)
        slider.setValue(int(s["piece_scale"]))
        slider.valueChanged.connect(lambda value: self.change("piece_scale", value))
        add("Piece size", slider)
        check("coordinates", "Show coordinates")
        check("legal_dots", "Show legal moves")
        check("last_move", "Highlight last move")
        check("animate", "Animate moves")
        heading("Jarvis talks")
        add("Commentary", combo("commentary", ["Off", "Occasional", "Chatty"]))
        check("ai_commentary", "Use the online brain for witty comments")
        check("speak_moves", "Speak his moves and comments aloud")
        grid.setRowStretch(row[0], 1)
        return page

    def change(self, key: str, value) -> None:
        self.settings[key] = value
        try:
            CHESS_SETTINGS_FILE.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")
        except OSError:
            pass
        if key == "color":
            if not self.board.move_stack or self.over:
                self.new_game()
            else:
                self.set_status("The colour changes when you start a new game.")
        self.refresh()

    # ---------- helpers ----------
    def white_bottom(self) -> bool:
        return (self.player_color == self.chess.WHITE) != self.flip

    def set_status(self, text: str) -> None:
        self.status.setText(text)

    def show_bubble(self, text: str) -> None:
        """Whatever Jarvis says also appears here, so you don't have to look at the other window."""
        self.bubble_token += 1
        token = self.bubble_token
        self.bubble.setText("Jarvis: " + text)
        QTimer.singleShot(15000, partial(self.clear_bubble, token))

    def clear_bubble(self, token: int) -> None:
        if token == self.bubble_token:
            self.bubble.setText("")

    def refresh(self) -> None:
        bottom_color = self.chess.WHITE if self.white_bottom() else self.chess.BLACK
        self.bottom_bar.color, self.top_bar.color = bottom_color, not bottom_color
        for bar in (self.top_bar, self.bottom_bar):
            bar.name = "You" if bar.color == self.player_color else f"Jarvis · {self.settings['strength']}"
            bar.update()
        lines = []
        for i in range(0, len(self.sans), 2):
            lines.append(f"{i // 2 + 1:>3}. {self.sans[i]:<9}{self.sans[i + 1] if i + 1 < len(self.sans) else ''}")
        self.moves_view.setPlainText("\n".join(lines))
        bar = self.moves_view.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.eval_bar.update()
        self.view.update()

    def context(self) -> str:
        """A short description of the game, added to your questions so the brain can talk about it."""
        mine = "white" if self.player_color == self.chess.WHITE else "black"
        evaluation = "unknown" if self.last_cp is None else f"{self.engine_cp(self.last_cp) / 100:+.1f} for you (Jarvis)"
        return (f"[Chess game in progress. You are Jarvis, playing {'black' if mine == 'white' else 'white'} against the "
                f"user, who plays {mine}. Recent moves: {' '.join(self.sans[-16:]) or 'none yet'}. FEN: {self.board.fen()}. "
                f"Evaluation: {evaluation}. Talk about the game briefly and in character; never play a move yourself.]")

    # ---------- the game ----------
    def new_game(self) -> None:
        ch = self.chess
        self.game_id += 1  # any engine move still being thought about is now stale
        choice = self.settings["color"]
        self.player_color = ch.WHITE if choice == "White" else ch.BLACK if choice == "Black" else random.choice([ch.WHITE, ch.BLACK])
        self.flip = False
        self.board.reset()
        self.sans = []
        self.last_move = self.hint_move = None
        self.selected, self.targets = None, set()
        self.thinking = self.over = False
        self.prev_eval = self.last_cp = 0
        self.quiet_moves, self.player_captured, self.player_checked = 2, False, False
        self.eval_bar.set_eval(0)
        colour = "white" if self.player_color == ch.WHITE else "black"
        self.set_status(f"New game. You are {colour}.")
        self.refresh()
        if self.settings["commentary"] != "Off" and not self.skip_announce:
            self.assistant.say(f"New game, you're {colour}. Good luck, buddy.", speak=self.settings["speak_moves"])
        if self.player_color == ch.BLACK:
            self.engine_turn()

    def undo(self) -> None:
        if self.thinking or not self.board.move_stack:
            return
        self.board.pop()
        self.sans.pop()
        if self.board.move_stack and self.board.turn != self.player_color:
            self.board.pop()  # take back my reply too, so it's your move again
            self.sans.pop()
        self.last_move = self.board.peek() if self.board.move_stack else None
        self.hint_move, self.selected, self.targets, self.over = None, None, set(), False
        self.set_status("Your move.")
        self.refresh()
        if self.board.turn != self.player_color:  # you play black and nothing is left to undo: I open again
            self.engine_turn()

    def flip_board(self) -> None:
        self.flip = not self.flip
        self.refresh()

    def resign(self) -> None:
        if self.over:
            return
        self.over = True
        self.set_status("You resigned.")
        self.assistant.say("You resigned. Good game, buddy.", speak=self.settings["speak_moves"])

    def click(self, square: int) -> None:
        if self.over or self.thinking or self.board.turn != self.player_color:
            return
        if self.selected is not None and square in self.targets:
            self.play(self.make_move(self.selected, square))
            return
        piece = self.board.piece_at(square)
        if piece and piece.color == self.player_color:
            self.selected = square
            self.targets = {m.to_square for m in self.board.legal_moves if m.from_square == square}
        else:
            self.selected, self.targets = None, set()
        self.view.update()

    def make_move(self, from_square: int, to_square: int):
        ch = self.chess
        promotes = self.board.piece_type_at(from_square) == ch.PAWN and ch.square_rank(to_square) in (0, 7)
        promotion = self.ask_promotion() if promotes else None
        return ch.Move(from_square, to_square, promotion=promotion)

    def ask_promotion(self) -> int:
        ch = self.chess
        menu = QMenu(self)
        actions = {menu.addAction(name): piece for name, piece in
                   (("Queen", ch.QUEEN), ("Rook", ch.ROOK), ("Bishop", ch.BISHOP), ("Knight", ch.KNIGHT))}
        return actions.get(menu.exec(QCursor.pos()), ch.QUEEN)

    def play(self, move) -> None:
        """Your move."""
        board = self.board
        piece = board.piece_at(move.from_square)
        san = board.san(move)
        self.player_captured = board.is_capture(move)
        board.push(move)
        self.player_checked = board.is_check()
        self.sans.append(san)
        self.last_player_san = san
        self.last_move, self.hint_move, self.selected, self.targets = move, None, None, set()
        self.view.animate(move, piece)
        self.refresh()
        if not self.finish_if_over():
            self.engine_turn()

    def spoken(self, move) -> str:
        """The move in words, worked out BEFORE it is pushed on the board."""
        ch, board = self.chess, self.board
        if board.is_kingside_castling(move):
            return "castles kingside"
        if board.is_queenside_castling(move):
            return "castles queenside"
        piece = ch.piece_name(board.piece_type_at(move.from_square))
        text = f"{piece} {'takes' if board.is_capture(move) else 'to'} {ch.square_name(move.to_square)}"
        return text + (", promoting to a queen" if move.promotion else "")

    def finish_if_over(self) -> bool:
        outcome = self.board.outcome()
        if outcome is None:
            return False
        self.over = True
        if outcome.winner is None:
            message = "It's a draw. Well played, buddy."
        elif outcome.winner == self.player_color:
            message = "Checkmate. You win! Well played, I'll get you next time."
            self.eval_bar.set_eval(10000 if outcome.winner else -10000)
        else:
            message = "Checkmate. I win this one. Good fight, buddy."
            self.eval_bar.set_eval(10000 if outcome.winner else -10000)
        self.set_status(message)
        self.assistant.say(message, speak=self.settings["speak_moves"])
        self.refresh()
        return True

    # ---------- Stockfish ----------
    def start_engine(self) -> None:
        if self.engine is None:
            path = find_stockfish(self.assistant.config)
            if not path:
                raise FileNotFoundError("Stockfish not found")
            self.engine = self.chess.engine.SimpleEngine.popen_uci(path)
            self.engine_strength = None

    def apply_strength(self, strength: str) -> None:
        kind, value = self.STRENGTHS[strength]
        options = self.engine.options
        settings: dict = {"Threads": 1, "Hash": 32}
        if kind == "elo" and "UCI_Elo" in options:
            elo = options["UCI_Elo"]
            low, high = elo.min or value, elo.max or value
            settings.update({"UCI_LimitStrength": True, "UCI_Elo": max(low, min(high, value))})
        else:
            settings.update({"UCI_LimitStrength": False, "Skill Level": value if kind == "skill" else 8})
        self.engine.configure({k: v for k, v in settings.items() if k in options})
        self.engine_strength = strength

    def engine_turn(self) -> None:
        self.thinking = True
        self.set_status("Thinking...")
        args = (self.board.copy(), self.game_id, self.settings["strength"], self.TIMES.get(self.settings["time"], 0.5))
        threading.Thread(target=self.engine_worker, args=args, daemon=True).start()

    def engine_worker(self, board, game_id: int, strength: str, seconds: float) -> None:
        ch = self.chess
        try:
            with self.engine_lock:
                self.start_engine()
                if self.engine_strength != strength:
                    self.apply_strength(strength)
                result = self.engine.play(board, ch.engine.Limit(time=seconds), info=ch.engine.INFO_SCORE)
            score = result.info.get("score")
            cp = score.white().score(mate_score=10000) if score is not None else None
            self.assistant.root.after(0, self.engine_done, result.move, game_id, cp)
        except Exception as error:
            self.assistant.root.after(0, self.engine_failed, error)

    def engine_cp(self, cp: int | None) -> int | None:
        """Evaluation from Jarvis's point of view (positive = Jarvis is ahead)."""
        if cp is None:
            return None
        return cp * (-1 if self.player_color == self.chess.WHITE else 1)

    def engine_done(self, move, game_id: int, cp: int | None) -> None:
        self.thinking = False
        if move is None or game_id != self.game_id or move not in self.board.legal_moves:
            return  # you started a new game or undid something while I was thinking
        board = self.board
        spoken, san, piece, captured = self.spoken(move), board.san(move), board.piece_at(move.from_square), board.is_capture(move)
        board.push(move)
        gives_check = board.is_check()
        self.sans.append(san)
        self.last_move, self.hint_move = move, None
        delta = None
        if cp is not None and self.prev_eval is not None:  # how much did YOUR last move change the evaluation?
            delta = (cp - self.prev_eval) * (1 if self.player_color == self.chess.WHITE else -1)
        if cp is not None:
            self.prev_eval = self.last_cp = cp
            self.eval_bar.set_eval(cp)
        self.view.animate(move, piece)
        self.set_status("Your move.")
        self.refresh()
        self.talk_about_move(f"I play {spoken}{', check' if gives_check else ''}.", delta, cp, captured, gives_check)
        self.finish_if_over()

    # ---------- Jarvis talks while you play ----------
    def talk_about_move(self, line: str, delta, cp, engine_captured: bool, engine_checked: bool) -> None:
        mode, speak = self.settings["commentary"], self.settings["speak_moves"]
        category = classify_move(delta, self.engine_cp(cp), self.player_captured, self.player_checked, engine_captured,
                                 engine_checked, len(self.sans))
        if self.board.is_game_over() or not should_comment(mode, category, self.quiet_moves):
            self.quiet_moves += 1
            self.assistant.say(line, speak=speak)
            return
        self.quiet_moves = 0
        if self.settings["ai_commentary"] and self.assistant.brain_online():
            self.assistant.say(line, speak=speak)  # the move first, the witty remark follows a second later
            threading.Thread(target=self.ai_comment_worker, args=(category, line, cp), daemon=True).start()
        else:
            self.assistant.say(f"{line} {random_quip(category, self.recent_quips)}", speak=speak)

    def ai_comment_worker(self, category: str, line: str, cp: int | None) -> None:
        system = ("You are Jarvis, a friendly, slightly cocky chess opponent chatting with your friend while you play. "
                  "Reply with ONE short sentence, at most 14 words, reacting to what just happened. "
                  "No move notation and no quotation marks.")
        ahead = self.engine_cp(cp)
        mood = "unknown" if ahead is None else "you are clearly ahead" if ahead > 300 else "you are slightly ahead" if ahead > 80 \
            else "it is roughly equal" if ahead > -80 else "your friend is slightly ahead" if ahead > -300 else "your friend is clearly ahead"
        user = (f"Situation: {category.replace('_', ' ')}. Your friend just played {self.last_player_san}. "
                f"You answered: {line} Evaluation: {mood}.")
        text = self.assistant.ai_line(system, user) or random_quip(category, self.recent_quips)
        self.assistant.root.after(0, self.assistant.say, text, self.settings["speak_moves"])

    def say_evaluation(self) -> None:
        cp = self.engine_cp(self.last_cp)
        if cp is None:
            text = "Too early to tell."
        elif abs(cp) >= 9000:
            text = "I see a forced mate." if cp > 0 else "You have a forced mate, I think."
        elif cp >= 300:
            text = "I'm clearly ahead right now."
        elif cp >= 100:
            text = "I'm a little better."
        elif cp > -100:
            text = "It's pretty equal."
        elif cp > -300:
            text = "You're a little better."
        else:
            text = "You're winning, I'll admit it."
        self.assistant.say(text, speak=self.settings["speak_moves"])

    # ---------- hints ----------
    def hint(self) -> None:
        if self.over or self.thinking or self.board.turn != self.player_color:
            return
        self.thinking = True
        self.set_status("Looking for a good move...")
        threading.Thread(target=self.hint_worker, args=(self.board.copy(), self.game_id), daemon=True).start()

    def hint_worker(self, board, game_id: int) -> None:
        try:
            with self.engine_lock:
                self.start_engine()
                options = self.engine.options  # hints always use full strength
                self.engine.configure({k: v for k, v in {"UCI_LimitStrength": False, "Skill Level": 20}.items() if k in options})
                self.engine_strength = None  # my own strength is re-applied before my next move
                move = self.engine.play(board, self.chess.engine.Limit(time=0.7)).move
            self.assistant.root.after(0, self.hint_done, move, game_id)
        except Exception as error:
            self.assistant.root.after(0, self.engine_failed, error)

    def hint_done(self, move, game_id: int) -> None:
        self.thinking = False
        if game_id != self.game_id or move not in self.board.legal_moves:
            return
        self.hint_move = move
        spoken = self.spoken(move)
        self.set_status(f"Hint: {spoken}")
        self.refresh()
        self.assistant.say(f"Try {spoken}.", speak=self.settings["speak_moves"])

    def engine_failed(self, error: Exception) -> None:
        self.thinking = False
        if isinstance(error, FileNotFoundError):
            text = ("I can't find Stockfish. Unzip it into your Downloads folder (or next to assistant_3.py), "
                    "or put its full path in config.json as \"stockfish_path\".")
        else:
            text = f"The chess engine had a problem: {error}"
        self.set_status("Engine problem, see the chat.")
        self.assistant.say(text, speak=False, speaker="System")

    # ---------- voice and typed commands ----------
    def pick_strength(self, text: str) -> str | None:
        """Understands '1600', 'easy', 'hard', 'maximum' and 'easier'/'harder'."""
        names = list(self.STRENGTHS)
        number = re.search(r"\b(\d{3,4})\b", text)
        if number:
            ratings = {n: int(n) for n in names if n.isdigit()}
            return min(ratings, key=lambda n: abs(ratings[n] - int(number.group(1))))
        for word, name in (("beginner", "Beginner (~800)"), ("easy", "1350"), ("medium", "1700"), ("hard", "2100"),
                           ("maximum", "Maximum"), ("max", "Maximum"), ("strongest", "Maximum")):
            if re.search(rf"\b{word}\b", text) and not re.search(r"easier|harder", text):
                return name
        step = -1 if re.search(r"easier|go easy|weaker|dumber", text) else 1 if re.search(r"harder|stronger|tougher", text) else 0
        if step:
            return names[max(0, min(len(names) - 1, names.index(self.settings["strength"]) + step))]
        return None

    def voice_move(self, text: str) -> bool:
        """Called for everything you say while this window is open. True means 'handled'."""
        t = text.lower().strip().rstrip(".!?")
        if t in {"new game", "restart game", "start over", "new chess game"}:
            self.new_game()
            return True
        if t in {"undo", "undo move", "take back", "take that back", "undo that"}:
            self.undo()
            return True
        if t in {"resign", "i resign", "i give up"}:
            self.resign()
            return True
        if t in {"close chess", "quit chess", "exit chess", "stop playing", "stop the game", "end game"}:
            self.close()
            self.assistant.say("Chess closed. Good game.")
            return True
        if t in {"flip the board", "flip board", "turn the board", "flip it"}:
            self.flip_board()
            return True
        if re.fullmatch(r"(give me a |any )?hint|what should i (play|do)|help me|suggest a move|best move", t):
            self.hint()
            return True
        if re.search(r"who('s| is) (winning|ahead)|how am i doing|am i winning|who is better|evaluation", t):
            self.say_evaluation()
            return True
        mode = (("Off", r"stop commenting|no commentary|commentary off|talk less|stop the commentary"),
                ("Chatty", r"commentary on|talk more|be chatty|chatty mode|comment every move"),
                ("Occasional", r"occasional commentary|comment sometimes"))
        for name, pattern in mode:
            if re.search(pattern, t):
                self.settings["commentary"] = name
                self.change("commentary", name)
                self.assistant.say(f"Commentary is {name.lower()}.")
                return True
        colour = re.fullmatch(r"(?:play|let me play|i want to play|i('ll| will) play) as (white|black|random)", t)
        if colour:
            self.change("color", colour.group(colour.lastindex).capitalize())
            self.new_game()
            return True
        if re.search(r"\b(strength|difficulty|level|elo|rating|easier|harder|go easy|stronger|weaker)\b", t) \
                and not re.search(r"\b[a-h][1-8]\b", t):
            name = self.pick_strength(t)
            if name:
                self.change("strength", name)
                self.assistant.say(f"Strength set to {name}.")
                return True
        if self.over:
            return False
        move = None
        for candidate in spoken_to_candidates(t):
            try:
                move = self.board.parse_san(candidate)
                break
            except ValueError:
                pass
            if re.fullmatch(r"[a-h][1-8][a-h][1-8][qrbn]?", candidate):
                try:
                    move = self.board.parse_uci(candidate)
                    break
                except ValueError:
                    pass
        looks_like_move = re.match(r"^(?:(?:pawn|knight|night|bishop|rook|queen|king)\s+)?(?:to\s+|takes\s+)?[a-h]\s*"
                                   r"(?:[1-8]|one|two|three|four|five|six|seven|eight)\b", t)
        if move is None:
            if looks_like_move or re.fullmatch(r"castl\w*( \w+)?", t):
                self.assistant.say("I couldn't read that move. Click a piece, or say it again, like knight to f3.", speak=False)
                return True
            return False  # not chess talk, so it goes to the normal brain (which knows about the game)
        if self.thinking:
            self.assistant.say("Hold on, I'm thinking.", speak=False)
        elif self.board.turn != self.player_color:
            self.assistant.say("It's not your move yet.", speak=False)
        else:
            self.play(move)
        return True

    def closeEvent(self, event) -> None:  # noqa: N802
        self.game_id += 1
        if self.engine_lock.acquire(timeout=2):
            try:
                if self.engine is not None:
                    self.engine.quit()
            except Exception:
                pass
            finally:
                self.engine = None
                self.engine_lock.release()
        event.accept()


class LongMemory:
    """Everything you say to the brain, kept forever on disk and searched by meaning AND keywords."""
    EMBED_MODEL = "nomic-embed-text"
    STOP = {"what", "that", "this", "with", "have", "about", "your", "from", "they", "them", "then", "there", "were",
            "will", "would", "could", "should", "when", "where", "which", "tell", "know", "just", "like", "also",
            "some", "been", "into", "does", "dont", "cant", "want", "need", "give", "make", "please", "jarvis",
            "hello", "okay", "yeah", "thing", "things", "remember", "said", "told", "remind", "reminds", "reminder",
            "talk", "think", "mean"}
    MIN_SIM = 0.5  # how close in meaning an old chat must be; raise it if odd memories pop up, lower it if she forgets

    def __init__(self, db_path: Path, ollama_url: str) -> None:
        self.url = ollama_url
        self.lock = threading.Lock()
        self.db = sqlite3.connect(str(db_path), check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY, ts REAL, user TEXT, reply TEXT, vec BLOB)")
        try:
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(text)")
            self.fts = True
        except sqlite3.OperationalError:
            self.fts = False
        self.db.commit()
        self.ids: list[int] = []
        self.matrix = None
        self._cache: dict = {}
        self.load_vectors()

    def load_vectors(self) -> None:
        import numpy as np
        rows = self.db.execute("SELECT id, vec FROM turns WHERE vec IS NOT NULL ORDER BY id").fetchall()
        self.ids = [row[0] for row in rows]
        self.matrix = np.stack([np.frombuffer(row[1], dtype=np.float32) for row in rows]) if rows else None

    def embed(self, text: str, query: bool):
        import numpy as np
        if (text, query) in self._cache:  # the same sentence is embedded for commands AND memory: do it once
            return self._cache[(text, query)]
        body = {"model": self.EMBED_MODEL, "input": ("search_query: " if query else "search_document: ") + text[:1500],
                "keep_alive": -1}
        try:
            request = urllib.request.Request(self.url + "/api/embed", data=json.dumps(body).encode("utf-8"),
                                             headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=60) as response:
                vec = np.array(json.load(response)["embeddings"][0], dtype=np.float32)
        except Exception:
            return None  # embedding model missing or Ollama busy: keyword search still works
        norm = float(np.linalg.norm(vec))
        result = vec / norm if norm else None
        if len(self._cache) > 64:
            self._cache.clear()
        self._cache[(text, query)] = result
        return result

    def embed_many(self, texts: list[str], query: bool):
        import numpy as np
        body = {"model": self.EMBED_MODEL, "keep_alive": -1,
                "input": [("search_query: " if query else "search_document: ") + t[:300] for t in texts]}
        try:
            request = urllib.request.Request(self.url + "/api/embed", data=json.dumps(body).encode("utf-8"),
                                             headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=180) as response:
                rows = json.load(response)["embeddings"]
        except Exception:
            return None
        out = []
        for row in rows:
            vec = np.array(row, dtype=np.float32)
            norm = float(np.linalg.norm(vec))
            out.append(vec / norm if norm else vec)
        return out if len(out) == len(texts) else None

    def add(self, user: str, reply: str) -> int:
        import numpy as np
        vec = self.embed(f"{user}\n{reply}", query=False)
        with self.lock:
            cursor = self.db.execute("INSERT INTO turns (ts, user, reply, vec) VALUES (?, ?, ?, ?)",
                                     (time.time(), user, reply, vec.tobytes() if vec is not None else None))
            row_id = int(cursor.lastrowid)
            if self.fts:
                self.db.execute("INSERT INTO turns_fts (rowid, text) VALUES (?, ?)", (row_id, f"{user} {reply}"))
            self.db.commit()
            if vec is not None:
                self.ids.append(row_id)
                self.matrix = vec[None, :] if self.matrix is None else np.vstack([self.matrix, vec])
        return row_id

    def backfill(self, limit: int) -> None:
        """Embed old turns that were saved while the embedding model wasn't available."""
        with self.lock:
            rows = self.db.execute("SELECT id, user, reply FROM turns WHERE vec IS NULL LIMIT ?", (limit,)).fetchall()
        for row_id, user, reply in rows:
            vec = self.embed(f"{user}\n{reply}", query=False)
            if vec is None:
                return
            with self.lock:
                self.db.execute("UPDATE turns SET vec = ? WHERE id = ?", (vec.tobytes(), row_id))
                self.db.commit()
        if rows:
            with self.lock:
                self.load_vectors()

    def search(self, query: str, k: int = 3, exclude=()) -> list[tuple[float, str, str]]:
        import numpy as np
        scores: dict[int, float] = {}
        qvec = self.embed(query, query=True)
        words = [w.lower() for w in re.findall(r"[A-Za-z0-9']{4,}", query) if w.lower() not in self.STOP][:6]
        with self.lock:
            if qvec is not None and self.matrix is not None:
                sims = self.matrix @ qvec
                for rank, index in enumerate(np.argsort(-sims)[:10]):
                    if sims[index] >= self.MIN_SIM:  # below this it's just noise
                        row_id = self.ids[int(index)]
                        scores[row_id] = scores.get(row_id, 0.0) + 1 / (60 + rank)
            if self.fts and words:
                try:
                    expr = " OR ".join(f'"{w}"' for w in words)
                    found = self.db.execute("SELECT rowid FROM turns_fts WHERE turns_fts MATCH ? ORDER BY rank LIMIT 10",
                                            (expr,)).fetchall()
                except sqlite3.OperationalError:
                    found = []
                need = 1 if len(words) <= 2 else 2  # long questions need 2 matching words, short ones need 1
                for rank, (row_id,) in enumerate(found):
                    row = self.db.execute("SELECT user, reply FROM turns WHERE id = ?", (row_id,)).fetchone()
                    text = f"{row[0]} {row[1]}".lower() if row else ""
                    if sum(1 for w in words if w in text) >= need:
                        scores[row_id] = scores.get(row_id, 0.0) + 1 / (60 + rank)
            top = [r for r, _ in sorted(scores.items(), key=lambda item: -item[1]) if r not in exclude][:k]
            rows = [self.db.execute("SELECT ts, user, reply FROM turns WHERE id = ?", (r,)).fetchone() for r in top]
        return [row for row in rows if row]

    def stats(self) -> tuple[int, float | None]:
        with self.lock:
            return self.db.execute("SELECT COUNT(*), MIN(ts) FROM turns").fetchone()

    @staticmethod
    def ago(ts: float) -> str:
        seconds = time.time() - ts
        if seconds < 120:
            return "just now"
        if seconds < 7200:
            return f"{int(seconds // 60)} minutes ago"
        if seconds < 172800:
            return f"{int(seconds // 3600)} hours ago"
        if seconds < 14 * 86400:
            return f"{int(seconds // 86400)} days ago"
        return datetime.fromtimestamp(ts).strftime("on %d %B %Y")

    def context_for(self, request: str, exclude) -> str:
        hits = self.search(request, 3, exclude)
        return "\n".join(f'- {self.ago(ts)}: user said "{user[:160]}", you replied "{reply[:160]}"'
                         for ts, user, reply in hits)


INTENT_EXAMPLES = {
    "volume up": ["make it louder", "turn the sound up", "i can't hear anything", "it's too quiet in here",
                  "increase the volume", "raise the volume a bit", "the music is too low"],
    "volume down": ["make it quieter", "turn the sound down", "that is too loud", "lower the volume",
                    "it's too noisy", "reduce the volume", "the music is too loud"],
    "mute": ["mute the sound", "silence the laptop", "turn off the sound completely", "kill the audio"],
    "pause music": ["pause the music", "stop the song for a moment", "pause it", "resume the music",
                    "play the music", "continue playing the song"],
    "next song": ["skip this song", "play the next track", "next song please", "i don't like this song, change it"],
    "previous song": ["go back to the previous song", "play the last track again", "previous song"],
    "screenshot": ["take a screenshot", "capture my screen", "grab what is on the screen", "save a picture of my screen"],
    "battery": ["how much battery is left", "is my laptop charged", "what is the battery level", "will my laptop die soon"],
    "cpu usage": ["why is my laptop so slow", "how busy is the computer", "how much memory is being used",
                  "check the system load", "my laptop is lagging"],
    "show desktop": ["show me the desktop", "minimize everything", "hide all the windows", "clear the screen of windows"],
    "play chess": ["let's play chess", "i want to play a board game", "play a game of chess with me",
                   "challenge me at chess", "can we play chess", "i feel like playing chess"],
    "open": ["open an app", "launch a program", "start the application", "i want to use chrome",
             "i need to browse the web", "get me notepad", "bring up the calculator"],
    "close": ["close the app", "quit the program", "exit the application", "kill that app",
              "shut the program down", "i am done with this app"],
}
SEMANTIC_MIN = 0.75  # how close in meaning your sentence must be to a command (raise it if she misfires)
SEMANTIC_GAP = 0.03  # and it must beat the second-best command by this much
APP_STOP = LongMemory.STOP | {"open", "close", "launch", "start", "quit", "exit", "application", "program", "using",
                              "browse", "internet", "web", "website", "computer", "laptop", "done", "this", "app"}


class IntentMatcher:
    """Understands what you MEAN: compares your sentence with example sentences for each command (offline)."""

    def __init__(self, ltm: LongMemory, cache_path: Path) -> None:
        self.ltm, self.cache_path = ltm, cache_path
        self.labels: list[str] = []
        self.matrix = None
        self.ready = False
        self.last: tuple[str, float] | None = None

    def build(self) -> None:
        import numpy as np
        examples = [(label, text) for label, texts in INTENT_EXAMPLES.items() for text in texts]
        try:
            cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cache = {}
        missing = [text for _, text in examples if text not in cache]
        if missing:
            vectors = self.ltm.embed_many(missing, query=True)
            if vectors is None:
                return  # embedding model not ready; try again next launch
            cache.update({text: vec.tolist() for text, vec in zip(missing, vectors)})
            try:
                self.cache_path.write_text(json.dumps(cache), encoding="utf-8")
            except OSError:
                pass
        self.labels = [label for label, _ in examples]
        self.matrix = np.stack([np.array(cache[text], dtype=np.float32) for _, text in examples])
        self.ready = True

    def match(self, text: str) -> tuple[str, float] | None:
        if not self.ready:
            return None
        vec = self.ltm.embed(text, query=True)
        if vec is None:
            return None
        best: dict[str, float] = {}
        for label, sim in zip(self.labels, (self.matrix @ vec).tolist()):
            best[label] = max(best.get(label, -1.0), sim)
        ranked = sorted(best.items(), key=lambda item: -item[1])
        self.last = ranked[0]
        if ranked[0][1] >= SEMANTIC_MIN and ranked[0][1] - ranked[1][1] >= SEMANTIC_GAP:
            return ranked[0]
        return None


class Assistant:
    def __init__(self, window: QWidget, bridge: Bridge) -> None:
        self.window = window
        self.root = Root(bridge, window)
        self.memory = self.load_memory()
        self.config = self.load_config()
        self.history: list[dict[str, str]] = []
        self.pending_action: tuple[str, str] | None = None
        self.online_retry_at = 0.0
        self.busy = False
        self.streaming = False
        self.shortcuts: dict[str, Path] | None = None
        self.listening = False
        self.speaking = False
        self.mic_level = 0.0
        self.mouth_env: list[float] | None = None
        self.mouth_frame = 0.04
        self.mouth_t0 = 0.0
        self.subtitle_token = 0
        self.sub_words: list[str] = []
        self.sub_t0 = 0.0
        self.sub_dur = 1.0
        self.speech_queue: queue.Queue[str] = queue.Queue()
        self.speech_buf = ""
        self.silent = False
        self.chess_game: ChessWindow | None = None
        self.stream_acc = ""
        self.shown = 0
        self.ears_lock = threading.Lock()
        self.recent_turn_ids: list[int] = []
        try:
            self.ltm: LongMemory | None = LongMemory(MEMORY_DIR / "chat_memory.db", self.config["ollama_url"])
        except Exception:
            self.ltm = None
        self.intents = IntentMatcher(self.ltm, MEMORY_DIR / "intent_cache.json") if self.ltm else None
        self.build_ui()
        threading.Thread(target=self.warm_up, daemon=True).start()  # load ears, then local brain
        threading.Thread(target=self.speech_worker, daemon=True).start()
        self.say("Hey. I'm up. Talk to me or type. 'help' shows commands, 'setup' shows how to wake my brain.")

    # ---------- window ----------
    def build_ui(self) -> None:
        window = self.window
        window.setWindowTitle("Jarvis")
        window.resize(1120, 720)
        window.setMinimumSize(920, 620)
        window.setStyleSheet(STYLE)

        self.avatar = AvatarWidget(self)
        self.subtitle = QLabel("")
        self.subtitle.setWordWrap(True)
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle.setTextFormat(Qt.TextFormat.RichText)
        self.subtitle.setFixedHeight(92)
        self.subtitle.setStyleSheet(SUB_OFF)
        left = QVBoxLayout()
        left.setSpacing(12)
        left.addWidget(self.avatar, 1)
        left.addWidget(self.subtitle)

        title = QLabel("Jarvis")
        title.setStyleSheet("font-size: 26px; font-weight: 700;")
        tagline = QLabel("Hybrid brain · online when possible, offline when not")
        tagline.setStyleSheet("color: #7e87b5;")
        self.chat = QTextEdit()
        self.chat.setReadOnly(True)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Type a message, or press Talk…")
        self.input.returnPressed.connect(self.submit)
        send = QPushButton("Send")
        send.clicked.connect(self.submit)
        talk = QPushButton("🎙 Talk")
        talk.setObjectName("talk")
        talk.clicked.connect(self.listen)
        stop = QPushButton("Stop voice")
        stop.clicked.connect(self.stop_voice)
        key = QPushButton("🔑 Key")
        key.clicked.connect(self.set_key)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addWidget(self.input, 1)
        for button in (send, talk, stop, key):
            buttons.addWidget(button)
        self.voice_check = QCheckBox("Speak replies aloud")
        self.voice_check.setChecked(True)
        right = QVBoxLayout()
        right.setSpacing(10)
        right.addWidget(title)
        right.addWidget(tagline)
        right.addWidget(self.chat, 1)
        right.addLayout(buttons)
        right.addWidget(self.voice_check)

        outer = QHBoxLayout(window)
        outer.setContentsMargins(18, 18, 18, 18)
        outer.setSpacing(18)
        outer.addLayout(left, 5)
        outer.addLayout(right, 6)
        self.sub_timer = QTimer(window)
        self.sub_timer.timeout.connect(self.update_subtitle)

    # ---------- chat window ----------
    def _insert(self, text: str, color: str, bold: bool = False) -> None:
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        fmt.setFontWeight(700 if bold else 400)
        cursor = self.chat.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text, fmt)
        self.chat.setTextCursor(cursor)
        bar = self.chat.verticalScrollBar()
        bar.setValue(bar.maximum())

    def append_speaker(self, speaker: str) -> None:
        self._insert(speaker + "\n", SPEAKER_COLORS.get(speaker, "#cfd6ff"), bold=True)

    def append_chat(self, text: str) -> None:
        self._insert(text, "#e6e9ff")

    def write_chat(self, speaker: str, text: str) -> None:
        self.append_speaker(speaker)
        self.append_chat(text + "\n\n")

    def say(self, text: str, speak: bool = True, speaker: str = "Assistant") -> None:
        if self.silent:  # a command the brain triggered: log it quietly, the brain already talked
            speak, speaker = False, "System"
        self.write_chat(speaker, text)
        if speaker.startswith("Assistant") and self.chess_game is not None and self.chess_game.isVisible():
            self.chess_game.show_bubble(text)
        if speak:
            self.speak_async(text)

    # ---------- subtitles + lip-sync ----------
    def mouth_level(self) -> float:
        env = self.mouth_env
        if not env:
            return 0.0
        index = int((time.time() - self.mouth_t0) / self.mouth_frame)
        return env[index] if 0 <= index < len(env) else 0.0

    @staticmethod
    def envelope(path: str) -> tuple[list[float], float]:
        """Loudness of the speech every 40 ms, scaled 0..1. The avatar's mouth follows it."""
        import numpy as np
        with wave.open(path, "rb") as wav_file:
            rate, channels, width = wav_file.getframerate(), wav_file.getnchannels(), wav_file.getsampwidth()
            frames = wav_file.readframes(wav_file.getnframes())
        if width != 2:
            return [], 0.04
        data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            data = data.reshape(-1, channels).mean(axis=1)
        hop = max(1, int(rate * 0.04))
        count = len(data) // hop
        if count == 0:
            return [], 0.04
        rms = np.sqrt((data[: count * hop].reshape(count, hop) ** 2).mean(axis=1))
        peak = float(np.percentile(rms, 95)) or 1e-6
        return (np.clip(rms / peak, 0, 1) ** 0.8).tolist(), hop / rate

    def show_subtitle(self, text: str, duration: float) -> None:
        self.subtitle_token += 1
        self.sub_words = text.split()
        self.sub_t0 = time.time()
        self.sub_dur = max(0.5, duration)
        self.subtitle.setStyleSheet(SUB_ON)
        self.update_subtitle()
        self.sub_timer.start(70)

    def update_subtitle(self) -> None:
        count = len(self.sub_words)
        shown = min(count, int((time.time() - self.sub_t0) / self.sub_dur * count) + 1)
        said = html.escape(" ".join(self.sub_words[:shown]))
        rest = html.escape(" ".join(self.sub_words[shown:]))
        self.subtitle.setText(f'<span style="color:#ffffff">{said}</span> <span style="color:#6b7399">{rest}</span>')
        if shown >= count:
            self.sub_timer.stop()

    def subtitle_done(self) -> None:
        QTimer.singleShot(1600, partial(self.clear_subtitle, self.subtitle_token))

    def clear_subtitle(self, token: int) -> None:
        if token == self.subtitle_token:  # a newer sentence hasn't replaced it
            self.sub_timer.stop()
            self.subtitle.setText("")
            self.subtitle.setStyleSheet(SUB_OFF)

    def speak(self, text: str) -> None:
        try:
            if not hasattr(self, "piper_voice"):
                try:
                    from piper_tts import PiperVoice
                except ImportError:
                    from piper import PiperVoice
                self.piper_voice = PiperVoice.load(VOICE_FILE)
            out = str(APP_DIR / "speech.wav")
            with wave.open(out, "wb") as wav_file:
                self.piper_voice.synthesize_wav(text, wav_file)
            env, frame = self.envelope(out)
            self.mouth_env, self.mouth_frame, self.mouth_t0 = env, frame, time.time()
            self.root.after(0, self.show_subtitle, text, len(env) * frame)
            self.speaking = True
            winsound.PlaySound(out, winsound.SND_FILENAME)
        except Exception as error:
            self.root.after(0, self.write_chat, "System", f"Voice error: {error}")
        finally:
            self.speaking = False
            self.mouth_env = None
            self.root.after(0, self.subtitle_done)

    # ---------- storage ----------
    def load_memory(self) -> dict[str, str]:
        try:
            return json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def save_memory(self) -> None:
        MEMORY_FILE.write_text(json.dumps(self.memory, indent=2, ensure_ascii=False), encoding="utf-8")

    def load_config(self) -> dict[str, str]:
        config = dict(DEFAULT_CONFIG)
        try:
            config.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            pass
        if config.get("ollama_model") == "llama3.2:1b":
            config["ollama_model"] = "llama3.2:3b"  # back to the smarter model
        if config.get("groq_model") in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
            config["groq_model"] = "openai/gpt-oss-20b"  # old models were shut down by Groq on 16 Aug 2026
        CONFIG_FILE.write_text(json.dumps(config, indent=2, ensure_ascii=False), encoding="utf-8")
        return config

    # ---------- voice ----------
    def speak_async(self, text: str) -> None:
        if self.voice_check.isChecked() and text:
            for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
                if sentence:
                    self.speech_queue.put(sentence)

    def speech_worker(self) -> None:
        while True:
            self.speak(self.speech_queue.get())

    def silence(self) -> None:
        while True:
            try:
                self.speech_queue.get_nowait()
            except queue.Empty:
                break
        winsound.PlaySound(None, winsound.SND_PURGE)

    def stop_voice(self) -> None:
        self.silence()
        self.say("Voice stopped.", speak=False)

    def warm_up(self) -> None:
        try:
            self.load_ears()
        except Exception:
            pass
        self.warm_ollama()
        if self.ltm:
            try:
                self.ltm.embed("warm up", query=True)
                self.ltm.backfill(50)
                if self.intents:
                    self.intents.build()
            except Exception:
                pass

    def load_ears(self) -> None:
        with self.ears_lock:
            if not hasattr(self, "whisper"):
                from faster_whisper import WhisperModel
                self.whisper = WhisperModel("base.en", device="cpu", compute_type="int8")

    def listen(self) -> None:
        if self.listening:
            return
        self.listening = True
        self.silence()  # stop talking so I don't hear myself
        threading.Thread(target=self._listen_worker, daemon=True).start()

    def _listen_worker(self) -> None:
        heard = ""
        try:
            import numpy as np
            import sounddevice as sd
            self.load_ears()
            self.root.after(0, self.write_chat, "System", "Listening... just talk, I stop when you go quiet.")
            rate, block = 16000, 1600  # 0.1 second blocks
            chunks, started, loud_run, quiet, noise = [], False, 0, 0, 0.0
            with sd.InputStream(samplerate=rate, channels=1, dtype="float32", blocksize=block) as stream:
                for i in range(120):  # max 12 seconds
                    data, _ = stream.read(block)
                    chunks.append(data[:, 0].copy())
                    level = float(np.sqrt(np.mean(data ** 2)))
                    self.mic_level = min(1.0, level * 10)  # drives the avatar's listening bars
                    if i < 3:  # first 0.3 s: measure the room noise
                        noise = max(noise, level)
                        continue
                    threshold = max(0.012, min(noise, 0.01) * 3)
                    if level > threshold:
                        loud_run, quiet = loud_run + 1, 0
                        if loud_run >= 3:  # 0.3 s of real sound, not a click
                            started = True
                    else:
                        loud_run = 0
                        if started:
                            quiet += 1
                            if quiet >= 7:  # 0.7 s of silence after you spoke
                                break
                        elif i >= 60:  # nobody spoke for 6 seconds
                            break
            if started:
                segments, _ = self.whisper.transcribe(
                    np.concatenate(chunks), language="en", vad_filter=True, beam_size=1,
                    condition_on_previous_text=False)
                heard = " ".join(seg.text.strip() for seg in segments
                                 if seg.no_speech_prob < 0.6 and seg.avg_logprob > -1.0).strip()
        except Exception as error:
            self.root.after(0, self.write_chat, "System", f"Mic error: {error}")
        self.listening = False
        self.mic_level = 0.0
        self.root.after(0, lambda: self._heard(heard))

    def _heard(self, heard: str) -> None:
        if not heard:
            self.say("Heard nothing. Check your mic and try again.", speak=False)
            return
        self.input.setText(heard)
        self.submit()

    # ---------- input handling ----------
    def submit(self) -> None:
        request = self.input.text().strip()
        if not request:
            return
        self.input.clear()
        self.write_chat("You", request)
        self.handle(request)

    def handle(self, request: str, from_brain: bool = False) -> None:
        lowered = request.lower().strip().rstrip(".!?")
        if self.pending_action:
            if lowered in {"yes", "yeah", "confirm", "do it", "okay", "ok"}:
                action, self.pending_action = self.pending_action, None
                self.perform(*action)
            elif lowered in {"no", "cancel", "stop"}:
                self.pending_action = None
                self.say("Cancelled.")
            else:
                self.say("Say yes to confirm or no to cancel.")
            return

        if not from_brain and self.chess_game and self.chess_game.isVisible() and self.chess_game.voice_move(lowered):
            return
        canonical = None if from_brain else self.normalize(lowered)
        if canonical and canonical != lowered:  # "could we go to chrome" -> "open chrome"
            lowered = request = canonical

        if lowered in {"help", "what can you do", "commands"}:
            self.say(HELP_TEXT, speak=False)
        elif lowered == "setup":
            self.say(SETUP_TEXT, speak=False)
        elif lowered == "stop talking":
            self.stop_voice()
        elif lowered in {"time", "what time is it", "date", "what is the date"}:
            self.say(datetime.now().strftime("It is %I:%M %p on %A, %d %B %Y."))
        elif self.control(lowered, request):
            pass
        elif lowered.startswith("remember ") and " is " in lowered:
            key, value = request[len("remember "):].split(" is ", 1)
            self.memory[key.strip().lower()] = value.strip()
            self.save_memory()
            self.say(f"Got it. {key.strip()} is {value.strip()}.")
        elif lowered.startswith("recall ") or lowered.startswith("what is my "):
            key = request.split(" ", 1)[1].strip().lower() if lowered.startswith("recall ") else request[len("what is my "):].strip().lower()
            result = self.memory.get(key) or self.memory.get("my " + key)
            if result:
                self.say(result)
            else:
                self.run_bg(self.show_recall, key)
        elif lowered.startswith("save note ") or lowered.startswith("note "):
            note = request.split(" ", 2)[2].strip() if lowered.startswith("save note ") else request[5:].strip()
            (NOTES_DIR / f"note-{int(time.time())}.txt").write_text(note + "\n", encoding="utf-8")
            self.say("Note saved.")
        elif from_brain:
            self.say(f"I couldn't do: {request}", speak=False)
        else:
            self.think(request)

    def normalize(self, text: str) -> str | None:
        """Turns everyday sentences into one of the exact commands, or None to let the brain handle it."""
        t = text
        for _ in range(3):
            t = re.sub(r"^(hey|ok|okay|hi|hello|yo|so|well|jarvis)[, ]+", "", t)
            t = re.sub(r"^(could|can|would|will|shall) (you|we|i) (please )?", "", t)
            t = re.sub(r"^(i want to|i wanna|i would like to|i'd like to|i need to|i need you to|i want you to|"
                       r"let's|lets|please|go ahead and|why don't you|just) ", "", t)
        t = re.sub(r" (please|for me|now|right now|real quick|quickly)$", "", t).strip()
        if re.fullmatch(r"(what('s| is) the time( now)?|what time is it( now)?|tell me the time|current time|time now|"
                        r"do you have the time)", t):
            return "time"
        if re.fullmatch(r"(what('s| is) (the |today's )?date( today)?|what day is (it|today)|today's date)", t):
            return "date"
        if re.fullmatch(r"(play (a )?(game of )?chess( with me| together)?|(a )?game of chess|chess|open chess|start chess)", t):
            return "play chess"
        if re.fullmatch(r"(stop talking|be quiet|shut up|silence|enough)", t):
            return "stop talking"
        if re.fullmatch(r"(mute|silence)( the)?( sound| volume| audio)?", t):
            return "mute"
        if re.search(r"(volume|sound).*(up|higher|increase|raise|louder)|(turn|crank) it up|louder|can't hear", t):
            return "volume up"
        if re.search(r"(volume|sound).*(down|lower|decrease|reduce|quieter)|(turn|bring) it down|quieter|too loud", t):
            return "volume down"
        if re.search(r"screenshot|screen shot|capture (the |my )?screen|screen grab", t):
            return "screenshot"
        if re.fullmatch(r"(lock|secure)( the| my)?( computer| laptop| pc| screen| system)?", t):
            return "lock computer"
        if re.search(r"battery", t) and len(t.split()) <= 6:  # short questions only, not long stories
            return "battery"
        if len(t.split()) <= 8 and re.search(r"\bcpu\b|how much (ram|memory)|how busy is (my|the) (computer|laptop|pc)", t):
            return "cpu usage"
        match = re.fullmatch(r"(?:go to|take me to|switch to|launch|start|run|open up|open|fire up|bring up|pull up|get) "
                             r"(?:the |my )?(.+)", t)
        if match:
            name = match.group(1).strip()
            if "." in name and " " not in name:
                return "go to " + name
            if len(name.split()) <= 3 and self.resolve_app(name):
                return "open " + name
            return None
        match = re.fullmatch(r"(?:close|quit|exit|kill|shut down|shut) (?:the |my )?(.+)", t)
        if match:
            name = match.group(1).strip()
            if name not in {"window", "this", "it", "computer", "laptop", "pc", "system", "down", "up"} \
                    and len(name.split()) <= 3 and (name in APPS or self.resolve_app(name)):
                return "close " + name
            return None
        match = re.fullmatch(r"(?:search|google|look up|search the web) (?:for |about )?(.+)", t)
        if match and not t.startswith("search memory"):
            return "search for " + match.group(1)
        if re.match(r"(write|make|create|build|code|generate) (me )?(a |an |some |the )?", t) \
                and re.search(r"\b(program|script|code|app|function|website|calculator|tool|bot)\b", t) \
                and not t.startswith("write code"):
            return "write code " + t
        return None

    def run_actions(self, commands: list[str]) -> None:
        for command in commands:
            if not command.lower().startswith(ALLOWED_ACTIONS):
                self.say(f"I won't run '{command}'.", speak=False, speaker="System")
                continue
            self.silent = True
            try:
                self.handle(command, from_brain=True)
            finally:
                self.silent = False

    def deliver_online(self, reply: str) -> None:
        text, commands = split_actions(reply)
        if text:
            self.say(text, speaker="Assistant (online)")
        self.run_actions(commands)

    def control(self, lowered: str, request: str) -> bool:
        """Computer-control commands. Returns True if the request was handled."""
        if self.control_more(lowered, request):
            return True
        for phrases, (codes, repeat, reply) in KEY_COMMANDS.items():
            if lowered in phrases:
                press_keys(codes, repeat)
                if reply:
                    self.say(reply, speak=False)
                return True
        if lowered in {"lock", "lock computer", "lock the computer", "lock screen"}:
            self.say("Locking.")
            ctypes.windll.user32.LockWorkStation()  # type: ignore[attr-defined]
            return True
        if lowered in {"shutdown", "shut down", "shut down the computer", "restart", "restart the computer"}:
            kind = "restart" if lowered.startswith("restart") else "shutdown"
            self.pending_action = (kind, "")
            self.say(f"Sure you want to {kind}? Say yes or no.")
            return True
        if lowered in {"cancel shutdown", "cancel restart"}:
            subprocess.run(["shutdown", "/a"], creationflags=subprocess.CREATE_NO_WINDOW)
            self.say("Cancelled.")
            return True
        for prefix in ("go to ", "open website "):
            if lowered.startswith(prefix):
                site = request[len(prefix):].strip()
                if "." in site and " " not in site:
                    webbrowser.open(site if site.startswith("http") else "https://" + site)
                    self.say(f"Opening {site}.")
                    return True
        for prefix in ("search web for ", "search for ", "google "):
            if lowered.startswith(prefix):
                query = request[len(prefix):].strip()
                webbrowser.open("https://www.google.com/search?q=" + urllib.parse.quote_plus(query))
                self.say(f"Searching for {query}.")
                return True
        for prefix in ("open ", "launch ", "start "):
            if lowered.startswith(prefix):
                name = lowered[len(prefix):].strip()
                target = self.resolve_app(name)
                if not target:
                    self.say(f"Couldn't find an app called {name}.")
                    return True
                try:
                    os.startfile(target)  # type: ignore[attr-defined]
                    self.say(f"Opening {name}.")
                except OSError as error:
                    self.say(f"Couldn't open {name}: {error}")
                return True
        return False

    # ---------- apps, windows, files, code ----------
    def need(self, module: str):
        try:
            return importlib.import_module(module)
        except ImportError:
            self.say_later(f"I need {module} for that. In cmd run: py -3.12 -m pip install pyautogui psutil", speak=False)
            return None

    def say_later(self, text: str, speak: bool = True) -> None:
        self.root.after(0, lambda: self.say(text, speak=speak))

    def run_bg(self, func, *args) -> None:
        def runner() -> None:
            try:
                func(*args)
            except Exception as error:
                self.say_later(f"That failed: {error}", speak=False)
        threading.Thread(target=runner, daemon=True).start()

    def focus_other_window(self) -> bool:
        """Jarvis is always the active window when you talk to it, so jump to the app you were using."""
        press_keys([0x12, 0x09])  # Alt+Tab
        time.sleep(0.8)
        try:
            import pygetwindow as gw
            active = gw.getActiveWindow()
            return not (active and active.title == self.root.title())
        except Exception:
            return True

    def open_in_editor(self, path: Path) -> None:
        editor = shutil.which("code")
        try:
            subprocess.Popen([editor or "notepad.exe", str(path)])
        except OSError:
            subprocess.Popen(["notepad.exe", str(path)])

    def app_in(self, text: str) -> str | None:
        """Finds an app you mentioned anywhere in a sentence, e.g. 'i want to browse with chrome'."""
        if self.shortcuts is None:
            self.shortcuts = find_shortcuts()
        names = [n for n in set(APPS) | set(self.shortcuts) if len(n) >= 3 and "uninstall" not in n]
        for name in sorted(names, key=len, reverse=True):
            if re.search(rf"\b{re.escape(name)}\b", text):
                return name
        for word in re.findall(r"[a-z0-9]{4,}", text):
            if word not in APP_STOP and self.resolve_app(word):
                return word
        return None

    def semantic_command(self, request: str) -> str | None:
        """Maps a free-form sentence to one exact command by meaning, or None if it's just conversation."""
        if not self.intents or len(request.split()) > 14:
            return None
        found = self.intents.match(request.lower())
        if not found:
            return None
        label = found[0]
        if label in {"open", "close"}:
            app = self.app_in(request.lower())
            return f"{label} {app}" if app else None
        return label

    def brain_online(self) -> bool:
        return bool(self.api_key()) and time.time() >= self.online_retry_at

    def ai_line(self, system: str, user: str) -> str:
        """One short line from the online brain, or '' if it isn't available."""
        if not self.brain_online():
            return ""
        try:
            return self.ask_online(system, [{"role": "user", "content": user}], max_tokens=400).strip().strip('"')
        except Exception:
            return ""

    def with_chess(self, messages: list[dict[str, str]]) -> list[dict[str, str]]:
        """While a chess game is open, your questions come with the game state so Jarvis can talk about it."""
        game = self.chess_game
        if game is None or not game.isVisible() or not messages or messages[-1]["role"] != "user":
            return messages
        enriched = dict(messages[-1])
        enriched["content"] += "\n\n" + game.context()
        return messages[:-1] + [enriched]

    def run_semantic(self, command: str) -> None:
        score = self.intents.last[1] if self.intents and self.intents.last else 0.0
        self.write_chat("System", f'understood as "{command}" ({score:.2f})')  # visible, so a wrong guess is easy to spot
        self.handle(command, from_brain=True)

    def open_chess(self) -> None:
        try:
            import chess  # noqa: F401
        except ImportError:
            self.say("I need the chess library first. In cmd run: py -3.12 -m pip install chess", speak=False)
            return
        if self.chess_game is None:
            self.chess_game = ChessWindow(self)
        game = self.chess_game
        if game.over:
            game.new_game()
        game.show()
        game.raise_()
        game.activateWindow()
        self.say("Chess time. Click or drag a piece, or say your move like e4 or knight to f3. I'll talk while we play.")
        if not find_stockfish(self.config):
            self.say("Heads up: I can't find Stockfish yet. Unzip it into your Downloads folder.", speak=False)

    def control_more(self, lowered: str, request: str) -> bool:
        if lowered in {"play chess", "chess", "start chess", "open chess", "new chess game", "play a game of chess"}:
            self.open_chess()
            return True
        if self.ltm and self.memory_commands(lowered, request):
            return True
        if lowered in {"switch window", "switch app", "next window", "alt tab"}:
            press_keys([0x12, 0x09])
            return True
        verbs = {"close window": [0x12, 0x73], "minimize window": [0x5B, 0x28], "minimise window": [0x5B, 0x28],
                 "maximize window": [0x5B, 0x26], "maximise window": [0x5B, 0x26]}
        if lowered in verbs:
            self.run_bg(self.window_action, verbs[lowered])
            return True
        if lowered.startswith("type "):
            self.run_bg(self.type_text, request[5:].strip())
            return True
        if lowered.startswith("press "):
            self.run_bg(self.press_combo, lowered[6:].strip())
            return True
        if lowered in {"scroll down", "scroll up"}:
            pyautogui = self.need("pyautogui")
            if pyautogui:
                pyautogui.scroll(-600 if lowered.endswith("down") else 600)
            return True
        if lowered.startswith("close ") and lowered != "close window":
            name = lowered[6:].strip().removeprefix("the ")
            self.pending_action = ("close_app", name)
            self.say(f"Close {name}? Unsaved work will be lost. Say yes or no.")
            return True
        if lowered in {"battery", "battery level", "battery status", "how much battery"}:
            psutil = self.need("psutil")
            if psutil:
                battery = psutil.sensors_battery()
                if battery is None:
                    self.say("No battery info on this machine.")
                else:
                    self.say(f"Battery is at {int(battery.percent)} percent, "
                             f"{'charging' if battery.power_plugged else 'running on battery'}.")
            return True
        if lowered in {"cpu", "cpu usage", "ram", "ram usage", "memory usage", "system status"}:
            psutil = self.need("psutil")
            if psutil:
                self.say(f"CPU is at {psutil.cpu_percent(interval=0.5):.0f} percent and "
                         f"RAM is {psutil.virtual_memory().percent:.0f} percent used.")
            return True
        if lowered.startswith("open folder "):
            name = lowered[12:].strip().removeprefix("the ")
            folder = WORK_DIR if name in {"projects", "my projects", "jarvis projects"} else known_folder(name.title())
            if folder.exists():
                os.startfile(folder)  # type: ignore[attr-defined]
                self.say(f"Opening {name}.")
            else:
                self.say(f"No folder called {name}.")
            return True
        if lowered.startswith("create folder ") or lowered.startswith("create file "):
            is_folder = lowered.startswith("create folder ")
            name = re.sub(r'[\\/:*?"<>|]', "_", Path(request.split(" ", 2)[2].strip()).name)
            if not name:
                self.say("Give it a name.")
                return True
            target = WORK_DIR / (name if is_folder or Path(name).suffix else name + ".txt")
            if is_folder:
                target.mkdir(exist_ok=True)
            else:
                target.touch()
            self.say(f"Created {target.name} in Jarvis Projects.")
            return True
        for prefix in ("find file ", "open file "):
            if lowered.startswith(prefix) and lowered[len(prefix):].strip():
                self.run_bg(self.find_file, lowered[len(prefix):].strip(), prefix == "open file ")
                return True
        for prefix in ("write code ", "write a program ", "write a script ", "make a program ", "make a script ",
                       "create a program ", "create a script "):
            if lowered.startswith(prefix):
                self.write_code(request)
                return True
        if lowered in {"run it", "run the code", "run that", "run the program"}:
            last = getattr(self, "last_code", None)
            if last is None:
                self.say("I haven't written any code yet.")
            else:
                self.pending_action = ("run_file", str(last))
                self.say(f"Run {last.name}? Say yes or no.")
            return True
        if lowered.startswith("run file "):
            name = lowered[9:].strip()
            match = next((f for f in WORK_DIR.iterdir() if f.is_file() and name in (f.name.lower(), f.stem.lower())), None)
            if match is None:
                self.say(f"No file called {name} in Jarvis Projects.")
            else:
                self.pending_action = ("run_file", str(match))
                self.say(f"Run {match.name}? Say yes or no.")
            return True
        return False

    def window_action(self, codes: list[int]) -> None:
        if not self.focus_other_window():
            self.say_later("Couldn't get off my own window. Click the app you want first, then try again.", speak=False)
            return
        press_keys(codes)

    def type_text(self, text: str) -> None:
        pyautogui = self.need("pyautogui")
        if not pyautogui or not text:
            return
        if not self.focus_other_window():
            self.say_later("Couldn't get off my own window. Click the app you want first, then try again.", speak=False)
            return
        pyautogui.write(text, interval=0.02)

    def press_combo(self, text: str) -> None:
        pyautogui = self.need("pyautogui")
        if not pyautogui:
            return
        names = {"control": "ctrl", "escape": "esc", "return": "enter", "windows": "win"}
        keys = [names.get(w, w) for w in text.replace("+", " ").split() if w not in {"plus", "and"}]
        bad = [k for k in keys if k not in pyautogui.KEYBOARD_KEYS]
        if not keys or bad:
            self.say_later(f"Don't know the key {bad[0] if bad else text}.", speak=False)
            return
        if not self.focus_other_window():
            self.say_later("Couldn't get off my own window. Click the app you want first, then try again.", speak=False)
            return
        pyautogui.hotkey(*keys)

    def close_app(self, name: str) -> None:
        psutil = self.need("psutil")
        if not psutil:
            return
        keys = {name.replace(" ", "")}
        if name in APPS and APPS[name].endswith(".exe"):
            keys.add(APPS[name][:-4])
        killed = 0
        for proc in psutil.process_iter(["name", "pid"]):
            pname = (proc.info["name"] or "").lower().removesuffix(".exe")
            if proc.info["pid"] == os.getpid() or pname in PROTECTED:
                continue
            if any(k in pname for k in keys):
                try:
                    proc.terminate()
                    killed += 1
                except psutil.Error:
                    pass
        self.say_later(f"Closed {name}." if killed else f"I don't see {name} running.")

    def find_file(self, query: str, open_it: bool) -> None:
        deadline, hits = time.time() + 15, []
        roots = list(dict.fromkeys(r for r in (WORK_DIR, known_folder("Documents"), known_folder("Desktop"),
                                               known_folder("Downloads")) if r.exists()))
        skip = {"node_modules", "__pycache__", "venv", ".venv"}
        for root in roots:
            for folder, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in skip]
                hits += [Path(folder) / f for f in files if query in f.lower()]
                if len(hits) >= 8 or time.time() > deadline:
                    break
            if len(hits) >= 8 or time.time() > deadline:
                break
        hits = list(dict.fromkeys(hits))
        if not hits:
            self.say_later(f"Couldn't find a file with '{query}' in its name.")
            return
        self.root.after(0, self.write_chat, "System", "\n".join(str(h) for h in hits))
        if open_it:
            if hits[0].suffix.lower() in SCRIPT_TYPES:
                self.open_in_editor(hits[0])
            else:
                os.startfile(hits[0])  # type: ignore[attr-defined]
            self.say_later(f"Opening {hits[0].name}.")
        else:
            self.say_later(f"Found {len(hits)}. Paths are in the chat.")

    def write_code(self, request: str) -> None:
        if self.busy:
            self.say("Hold on, still busy with the last one.", speak=False)
            return
        self.busy = True
        self.say("Writing it, give me a moment...", speak=False)
        threading.Thread(target=self._code_worker, args=(request,), daemon=True).start()

    def _code_worker(self, request: str) -> None:
        messages = [{"role": "user", "content": request}]
        reply = ""
        try:
            if self.api_key():
                try:
                    reply = self.ask_online(CODE_PROMPT, messages, max_tokens=2500)
                except Exception:
                    reply = ""
            if not reply:
                reply = self.ask_ollama_plain(CODE_PROMPT, messages, 700)
            name, code = self.split_code(reply)
            path = WORK_DIR / name
            if path.exists():
                path = WORK_DIR / f"{path.stem}-{int(time.time())}{path.suffix}"
            path.write_text(code, encoding="utf-8")
            self.last_code = path
            self.open_in_editor(path)
            self.say_later(f"Done. Saved {path.name} in Jarvis Projects and opened it. Say 'run it' to run it.")
        except Exception as error:
            self.say_later(f"Couldn't write the code: {error}", speak=False)
        finally:
            self.busy = False

    @staticmethod
    def split_code(reply: str) -> tuple[str, str]:
        match = re.search(r"filename:\s*([^\s`]+)", reply, re.I)
        name = re.sub(r"[^\w.\-]", "_", Path(match.group(1)).name) if match else "program.py"
        if "." not in name:
            name += ".py"
        fence = re.search(r"```[^\n]*\n(.*?)```", reply, re.S)
        code = fence.group(1) if fence else re.sub(r"(?im)^filename:.*\n?", "", reply, count=1)
        return name, code.strip() + "\n"

    def resolve_app(self, name: str) -> str | None:
        name = name.removeprefix("the ").strip()
        if name in APPS:
            return APPS[name]
        if self.shortcuts is None:
            self.shortcuts = find_shortcuts()
        if name in self.shortcuts:
            return str(self.shortcuts[name])
        matches = [stem for stem in self.shortcuts if name in stem and "uninstall" not in stem]
        return str(self.shortcuts[min(matches, key=len)]) if matches else None

    def perform(self, kind: str, value: str) -> None:
        if kind in {"shutdown", "restart"}:
            subprocess.run(["shutdown", "/s" if kind == "shutdown" else "/r", "/t", "15"],
                           creationflags=subprocess.CREATE_NO_WINDOW)
            self.say(f"{kind.title()} in 15 seconds. Say 'cancel shutdown' to stop it.")
        elif kind == "close_app":
            self.run_bg(self.close_app, value)
        elif kind == "run_file":
            path = Path(value)
            if path.suffix.lower() != ".py":
                self.say("I only run Python files for now.")
                return
            subprocess.Popen(["cmd", "/k", "py", "-3.12", str(path)], cwd=str(path.parent),
                             creationflags=subprocess.CREATE_NEW_CONSOLE)
            self.say(f"Running {path.name} in a new window.")

    # ---------- the brain ----------
    def api_key(self) -> str:
        env = "GROQ_API_KEY" if self.config["online_provider"] == "groq" else "ANTHROPIC_API_KEY"
        return self.config.get("api_key") or os.environ.get(env, "")

    def set_key(self) -> None:
        key, _ok = QInputDialog.getText(
            self.window, "API key", "Paste your Groq (gsk_...) or Anthropic (sk-ant-...) key:", QLineEdit.EchoMode.Password)
        if not key:
            return
        key = key.strip()
        if key.startswith("gsk_"):
            provider = "groq"
        elif key.startswith("sk-ant-"):
            provider = "anthropic"
        else:
            self.say("That doesn't look like a Groq or Anthropic key. Nothing saved.", speak=False)
            return
        self.config["api_key"], self.config["online_provider"] = key, provider
        CONFIG_FILE.write_text(json.dumps(self.config, indent=2, ensure_ascii=False), encoding="utf-8")
        self.online_retry_at = 0.0
        self.say(f"Key saved. Online brain: {provider}.", speak=False)

    def system_prompt(self) -> str:
        prompt = f"{self.config['personality']}\n{ACTION_PROMPT}\nToday is {datetime.now():%A %d %B %Y}."  # no clock: keeps the prompt cacheable
        if self.memory:
            prompt += "\nKnown about the user: " + "; ".join(f"{k}: {v}" for k, v in self.memory.items())
        return prompt

    def with_memory(self, messages: list[dict[str, str]]) -> list[dict[str, str]]:
        """Adds relevant old conversations to the newest message only, so the system prompt stays cacheable."""
        if not self.ltm or not messages or messages[-1]["role"] != "user":
            return messages
        try:
            context = self.ltm.context_for(messages[-1]["content"], set(self.recent_turn_ids))
        except Exception:
            return messages
        if not context:
            return messages
        enriched = dict(messages[-1])
        enriched["content"] += ("\n\n[Background from earlier chats. Use it only if it helps, "
                               "and never mention this note:\n" + context + "]")
        return messages[:-1] + [enriched]

    def store_turn(self, request: str, reply: str) -> None:
        try:
            row_id = self.ltm.add(request, reply)
            self.recent_turn_ids = (self.recent_turn_ids + [row_id])[-3:]
        except Exception:
            pass

    def show_recall(self, topic: str) -> None:
        hits = self.ltm.search(topic, 5, set()) if self.ltm else []
        if not hits:
            self.say_later("Nothing about that in my memory yet.")
            return
        lines = [f"{LongMemory.ago(ts)} | you: {user[:120]} | me: {reply[:120]}" for ts, user, reply in hits]
        self.root.after(0, self.write_chat, "System", "\n".join(lines))
        self.say_later(f"Found {len(hits)} things. They're in the chat.")

    def memory_commands(self, lowered: str, request: str) -> bool:
        if lowered in {"memory stats", "memory status", "how much do you remember"}:
            count, first = self.ltm.stats()
            since = datetime.fromtimestamp(first).strftime("%d %B %Y") if first else "today"
            self.say(f"I remember {count} conversations, going back to {since}.")
            return True
        if lowered.startswith("search memory ") and lowered[14:].strip():
            self.run_bg(self.show_recall, request[14:].strip())
            return True
        return False

    def recent_messages(self) -> list[dict[str, str]]:
        messages = self.history[-12:]
        while messages and messages[0]["role"] != "user":
            messages = messages[1:]
        return messages

    def think(self, request: str) -> None:
        if self.busy:
            self.say("Hold on, still thinking about the last one.", speak=False)
            return
        self.busy = True
        self.history = (self.history + [{"role": "user", "content": request}])[-24:]
        threading.Thread(target=self._think_worker, daemon=True).start()

    def _think_worker(self) -> None:
        system, messages = self.system_prompt(), self.recent_messages()
        request = messages[-1]["content"] if messages else ""
        messages = self.with_chess(self.with_memory(messages))
        reply = None
        try:
            command = self.semantic_command(request) if request else None
            if command:  # it was a command in disguise: no brain needed
                self.history.pop()
                self.root.after(0, self.run_semantic, command)
                return
            if self.api_key() and time.time() >= self.online_retry_at:
                try:
                    reply = self.ask_online(system, messages)
                    if not reply:
                        raise ValueError("online brain sent an empty reply")
                    self.root.after(0, self.deliver_online, reply)
                except Exception as error:
                    self.online_retry_at = time.time() + 180  # stay offline for 3 minutes after a failure
                    detail = str(error)
                    if isinstance(error, urllib.error.HTTPError):
                        try:
                            detail += " | " + error.read().decode("utf-8", "ignore")[:200]
                        except Exception:
                            pass
                    self.root.after(0, self.write_chat, "System", f"Online brain failed: {detail}")
            if reply is None:
                try:
                    short = messages[-4:]
                    while short and short[0]["role"] != "user":
                        short = short[1:]
                    reply = self.ask_ollama(system, short)
                    self.root.after(0, self.end_stream, reply)
                except Exception:
                    self.root.after(0, self.fail)
            if reply:
                self.history.append({"role": "assistant", "content": reply})
                if self.ltm and request:
                    threading.Thread(target=self.store_turn, args=(request, split_actions(reply)[0]), daemon=True).start()
            else:
                self.history.pop()  # drop the unanswered request
        finally:
            self.busy = False

    def ask_online(self, system: str, messages: list[dict[str, str]], max_tokens: int | None = None) -> str:
        key = self.api_key()
        if self.config["online_provider"] == "groq":
            url = "https://api.groq.com/openai/v1/chat/completions"
            body = {"model": self.config["groq_model"], "max_tokens": max_tokens or 600,  # reasoning models spend tokens thinking
                    "messages": [{"role": "system", "content": system}] + messages}
            if "gpt-oss" in body["model"]:
                body["reasoning_effort"] = "low"
            headers = {"Authorization": "Bearer " + key}
        else:
            url = "https://api.anthropic.com/v1/messages"
            body = {"model": self.config["online_model"], "max_tokens": max_tokens or 150, "system": system, "messages": messages}
            headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        headers.update({"content-type": "application/json", "User-Agent": "my-assistant/3.0"})
        try:
            data = self.post_json(url, body, headers, 60 if max_tokens else 4)
        except urllib.error.HTTPError as error:
            if self.config["online_provider"] != "groq" or error.code not in (400, 404):
                raise
            model = self.pick_groq_model()  # model name rejected: ask Groq what this key can use
            if not model or model == body["model"]:
                raise
            body["model"] = model
            if "gpt-oss" in model:
                body["reasoning_effort"] = "low"
            data = self.post_json(url, body, headers, 60 if max_tokens else 4)
        if self.config["online_provider"] == "groq":
            choice = data["choices"][0]
            text = (choice["message"].get("content") or "").strip()
            if not text:
                raise ValueError(f"empty reply from {body['model']} (finish_reason: {choice.get('finish_reason')})")
            return text
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()

    def post_json(self, url: str, body: dict, headers: dict[str, str], timeout: int = 4) -> dict:
        request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)

    def pick_groq_model(self) -> str | None:
        request = urllib.request.Request(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": "Bearer " + self.api_key(), "User-Agent": "my-assistant/3.0"})
        with urllib.request.urlopen(request, timeout=15) as response:
            ids = [m["id"] for m in json.load(response).get("data", [])]
        skip = ("whisper", "guard", "orpheus", "tts", "compound")
        chat = [i for i in ids if not any(word in i for word in skip)]
        pick = next((m for m in ("openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.6-27b")
                     if m in chat), chat[0] if chat else None)
        if pick:
            self.config["groq_model"] = pick
            CONFIG_FILE.write_text(json.dumps(self.config, indent=2, ensure_ascii=False), encoding="utf-8")
        return pick

    def ask_ollama(self, system: str, messages: list[dict[str, str]]) -> str:
        body = {
            "model": self.config["ollama_model"], "stream": True, "keep_alive": -1,
            "options": {"num_ctx": 2048, "num_predict": 120}, "messages": [{"role": "system", "content": system}] + messages,
        }
        request = urllib.request.Request(
            self.config["ollama_url"] + "/api/chat", data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        parts: list[str] = []
        with urllib.request.urlopen(request, timeout=180) as response:
            for line in response:
                if not line.strip():
                    continue
                chunk = json.loads(line)
                piece = chunk.get("message", {}).get("content", "")
                if piece:
                    parts.append(piece)
                    self.root.after(0, self.stream_piece, piece)
                if chunk.get("done"):
                    break
        return "".join(parts).strip()

    def ask_ollama_plain(self, system: str, messages: list[dict[str, str]], num_predict: int = 700) -> str:
        body = {"model": self.config["ollama_model"], "stream": False, "keep_alive": -1,
                "options": {"num_ctx": 2048, "num_predict": num_predict},
                "messages": [{"role": "system", "content": system}] + messages}
        request = urllib.request.Request(
            self.config["ollama_url"] + "/api/chat", data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=300) as response:
            return json.load(response)["message"]["content"].strip()

    def warm_ollama(self) -> None:
        try:
            body = {"model": self.config["ollama_model"], "keep_alive": -1, "options": {"num_ctx": 2048}}
            request = urllib.request.Request(
                self.config["ollama_url"] + "/api/generate", data=json.dumps(body).encode("utf-8"),
                headers={"Content-Type": "application/json"})
            urllib.request.urlopen(request, timeout=120).read()
        except Exception:
            pass

    def stream_piece(self, piece: str) -> None:
        if not self.streaming:
            self.streaming, self.stream_acc, self.shown = True, "", 0
            self.append_speaker("Assistant (offline)")
        self.stream_acc += piece
        visible = self.stream_acc.partition("DO:")[0]  # everything after DO: is a command, not speech
        if "DO:" not in self.stream_acc:
            for n in (2, 1):  # hold back a half-typed "DO:"
                if visible.endswith("DO"[:n]):
                    visible = visible[:-n]
                    break
        fresh, self.shown = visible[self.shown:], max(self.shown, len(visible))
        if not fresh:
            return
        self.append_chat(fresh)
        self.speech_buf += fresh
        parts = re.split(r"(?<=[.!?])\s+", self.speech_buf)
        for sentence in parts[:-1]:
            self.speak_async(sentence)
        self.speech_buf = parts[-1]

    def end_stream(self, reply: str) -> None:
        text, commands = split_actions(reply)
        if self.streaming:
            rest = self.stream_acc.partition("DO:")[0][self.shown:]
            if rest:
                self.append_chat(rest)
                self.speech_buf += rest
            self.append_chat("\n\n")
            self.streaming = False
            self.speak_async(self.speech_buf.strip())
            self.speech_buf = ""
        else:
            if text:
                self.write_chat("Assistant (offline)", text)
            self.speak_async(text)
        if text and self.chess_game is not None and self.chess_game.isVisible():
            self.chess_game.show_bubble(text)
        self.run_actions(commands)

    def fail(self) -> None:
        self.say("Both my brains are down. " + SETUP_TEXT, speak=False)


def main() -> None:
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    bridge = Bridge()
    window = MainWindow()
    assistant = Assistant(window, bridge)  # noqa: F841  (must stay alive while the window runs)
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
