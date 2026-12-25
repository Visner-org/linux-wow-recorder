"""Two clips of the same boss or dungeon side by side, lined up at the pull (or another point)."""

import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QVBoxLayout, QWidget)

from .. import APP_TITLE
from . import model, theme
from .mixer import sound_output

SYNC_MS = 250         # how often the right clip is checked against the left
DRIFT_MS = 150        # and how far off it may be
SETTLE_S = 1.5        # after moving it, it's left alone this long


class Side(QWidget):
    """One of the two: its name, its video and its player."""

    def __init__(self):
        super().__init__()
        self.clip: model.ClipInfo | None = None
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.video = QVideoWidget()
        self.video.setMinimumSize(360, 203)
        self.video.setStyleSheet("background: black")
        self.output = sound_output()
        self.player = QMediaPlayer(self)
        self.player.setVideoOutput(self.video)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.addWidget(self.title)
        v.addWidget(self.video, 1)

    def load(self, clip: model.ClipInfo):
        self.clip = clip
        self.title.setText(model.compare_title(clip))
        self.player.setSource(QUrl.fromLocalFile(str(clip.path)))

    def length(self) -> float:
        return self.clip.details.get("clip_length") or self.player.duration() / 1000

    def playing(self) -> bool:
        return self.player.playbackState() == QMediaPlayer.PlayingState


class CompareWindow(theme.Themed, QWidget):
    def __init__(self, left: model.ClipInfo, others: list[model.ClipInfo],
                 right: model.ClipInfo | None = None):
        super().__init__()
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setWindowTitle(f"{APP_TITLE}: compare")
        self.left, self.right = Side(), Side()
        self.others = others
        self.offset = 0.0    # the right clip's time minus the left's, s
        self.moved = 0.0     # when the right one was last moved to where it should be

        self.pick = QComboBox()
        for c in others:
            self.pick.addItem(model.compare_title(c))
        self.pick.setCurrentIndex(max(0, others.index(right) if right in others else 0))
        self.pick.activated.connect(lambda i: self.load_right(self.others[i]))
        self.points = QComboBox()
        self.points.setMinimumContentsLength(14)
        self.points.activated.connect(lambda _: self.line_up())
        self.sound = QComboBox()
        self.sound.addItems(["Left", "Right", "Off"])
        self.sound.activated.connect(lambda _: self.set_sound())
        top = QHBoxLayout()
        for text, box in (("Compare with", self.pick), ("Line up at", self.points),
                          ("Sound", self.sound)):
            top.addWidget(QLabel(text))
            top.addWidget(box, 1 if box is self.pick else 0)
            top.addSpacing(10)

        sides = QGridLayout()
        sides.addWidget(self.left, 0, 0)
        sides.addWidget(self.right, 0, 1)
        sides.setColumnStretch(0, 1)
        sides.setColumnStretch(1, 1)

        self.play_button = QPushButton("Play")
        self.play_button.setObjectName("primary")
        self.play_button.setMinimumWidth(96)
        self.play_button.clicked.connect(self.toggle_play)
        self.bar = QSlider(Qt.Horizontal)
        self.bar.sliderMoved.connect(lambda ms: self.seek(ms / 1000))
        self.bar.actionTriggered.connect(
            lambda _: self.bar.isSliderDown() or self.seek(self.bar.sliderPosition() / 1000))
        self.time_label = QLabel("0:00")
        earlier, later = QPushButton("−0.5 s"), QPushButton("+0.5 s")
        earlier.setToolTip("Move the right clip half a second back")
        later.setToolTip("Move the right clip half a second ahead")
        earlier.clicked.connect(lambda: self.nudge(-0.5))
        later.clicked.connect(lambda: self.nudge(0.5))
        row = QHBoxLayout()
        row.addWidget(self.play_button)
        row.addWidget(self.bar, 1)
        row.addWidget(self.time_label)
        row.addWidget(QLabel("Right clip"))
        row.addWidget(earlier)
        row.addWidget(later)
        for w in (self.play_button, earlier, later, self.bar, self.pick, self.points, self.sound):
            w.setFocusPolicy(Qt.NoFocus)   # Space plays, the arrows skip

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addLayout(sides, 1)
        layout.addLayout(row)
        for key, slot in ((Qt.Key_Space, self.toggle_play), (Qt.Key_Escape, self.close),
                          (Qt.Key_Left, lambda: self.skip(-5)), (Qt.Key_Right, lambda: self.skip(5))):
            QShortcut(QKeySequence(key), self, slot)
        self.left.player.positionChanged.connect(self.on_position)
        self.left.player.durationChanged.connect(lambda _: self.set_range())
        self.left.player.playbackStateChanged.connect(self.on_state)
        self.timer = QTimer(self, interval=SYNC_MS)
        self.timer.timeout.connect(self.sync)

        self.left.load(left)
        self.set_range()
        self.load_right(others[self.pick.currentIndex()])
        self.set_sound()
        self.resize(1400, 620)
        self.retheme()

    def load_right(self, clip: model.ClipInfo):
        self.left.player.pause()
        self.right.load(clip)
        picked = self.points.currentText()
        self.common = model.common_points(self.left.clip.details, clip.details)
        self.points.clear()
        self.points.addItems([name for name, _, _ in self.common])
        self.points.setCurrentIndex(max(0, self.points.findText(picked)))
        self.line_up()

    def line_up(self):
        """Both go to the picked point, a few seconds before it."""
        _, left, right = self.common[max(0, self.points.currentIndex())]
        self.offset = right - left
        self.seek(max(0.0, left - model.LEAD_IN))

    def nudge(self, seconds: float):
        self.offset += seconds
        self.place_right()

    def set_range(self):
        self.bar.setRange(0, int(self.left.length() * 1000))

    def set_sound(self):
        """One side is heard; the other has no output, so the desktop doesn't list it."""
        heard = {0: self.left, 1: self.right}.get(self.sound.currentIndex())
        for side in (self.left, self.right):
            side.player.setAudioOutput(side.output if side is heard and side.playing() else None)

    def toggle_play(self):
        if self.left.playing():
            self.left.player.pause()
        else:
            self.left.player.play()

    def on_state(self, state):
        playing = state == QMediaPlayer.PlayingState
        self.play_button.setText("Pause" if playing else "Play")
        if playing:
            self.timer.start()
        else:
            self.timer.stop()
            self.right.player.pause()
        self.place_right()
        self.sync()
        self.set_sound()

    def on_position(self, ms: int):
        if not self.bar.isSliderDown():
            self.bar.setValue(ms)
        self.time_label.setText(f"{model.mmss(ms / 1000)} / {model.mmss(self.left.length())}")

    def skip(self, seconds: int):
        self.seek(self.left.player.position() / 1000 + seconds)

    def seek(self, seconds: float):
        self.left.player.setPosition(int(max(0.0, seconds) * 1000))
        self.place_right(max(0.0, seconds))

    def wanted(self, left: float | None = None) -> float:
        """Where the right clip should be, s; below 0 while it hasn't begun yet."""
        return (self.left.player.position() / 1000 if left is None else left) + self.offset

    def place_right(self, left: float | None = None):
        at = self.wanted(left)
        self.right.player.setPosition(int(min(max(0.0, at), self.right.length() or at) * 1000))
        self.moved = time.monotonic()

    def sync(self):
        """Starts and stops the right clip with the left, and moves it back when it drifts."""
        at, length = self.wanted(), self.right.length()
        should = self.left.playing() and at >= 0 and (not length or at < length)
        if should != self.right.playing():
            if should:
                self.place_right()
                self.right.player.play()
            else:
                self.right.player.pause()
            self.set_sound()
        elif should and time.monotonic() - self.moved > SETTLE_S \
                and abs(self.right.player.position() - at * 1000) > DRIFT_MS:
            self.place_right()

    def closeEvent(self, event):
        self.timer.stop()
        for side in (self.left, self.right):
            side.player.stop()
            side.player.setSource(QUrl())
        super().closeEvent(event)
