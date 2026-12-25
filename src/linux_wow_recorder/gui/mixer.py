"""A volume for each of a clip's sound tracks. Qt plays one track at a time, so every track after
the first gets a player of its own, sound only, kept in step with the one showing the video."""

import json
import time
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QSettings, Qt, QUrl, Signal
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QGridLayout, QLabel, QMenu, QSlider, QToolButton, QWidget, QWidgetAction

from .. import tracks

DRIFT_MS = 120        # a track this far from the picture is moved back to it
DRIFT_CHECK_S = 1.0   # looked at this often: moving it is heard


def sound_output(parent: QObject | None = None) -> QAudioOutput:
    """A QAudioOutput that can't freeze the app; make every one here. Qt closes a stream on a
    thread of its own, holding a lock. The first time, PySide looks there for a Python
    disconnectNotify, which needs Python's lock; if the app is in setAudioOutput meanwhile, each
    waits for the other forever. PySide remembers the answer, so it's asked here, on this thread."""
    out = QAudioOutput(parent)

    def nothing(*_):
        pass
    out.volumeChanged.connect(nothing)
    out.volumeChanged.disconnect(nothing)
    return out


class Mixer(QObject):
    changed = Signal()   # the clip's tracks are known, or another clip was loaded

    def __init__(self, player: QMediaPlayer, output: QAudioOutput, settings: QSettings):
        super().__init__(player)
        self.player, self.output, self.settings = player, output, settings
        self.master, self.muted = 0.8, False
        self.path: Path | None = None
        self.labels: list[str] = []
        self.extras: list[tuple[QMediaPlayer, QAudioOutput]] = []
        self.checked = 0.0
        self.process: QProcess | None = None
        self.button = QToolButton()
        self.button.setText("Tracks")
        self.button.setAutoRaise(True)
        self.button.setFocusPolicy(Qt.NoFocus)   # Space plays, not this
        self.button.setToolTip("A volume for each sound track")
        self.button.setPopupMode(QToolButton.InstantPopup)
        self.menu = QMenu(self.button)
        self.button.setMenu(self.menu)
        self.button.hide()
        player.tracksChanged.connect(self.tracks_changed)
        player.playbackStateChanged.connect(self.follow_state)
        player.positionChanged.connect(self.follow_position)
        player.playbackRateChanged.connect(lambda rate: [p.setPlaybackRate(rate)
                                                         for p, _ in self.extras])

    # ── The tracks ──

    def set_clip(self, path: Path | None):
        self.path = path
        self.labels = []
        for p, out in self.extras:
            p.stop()
            p.setSource(QUrl())
            p.deleteLater()
            out.deleteLater()
        self.extras = []
        self.button.hide()
        self.apply()
        self.changed.emit()

    def tracks_changed(self):
        """The player has opened the clip: with several tracks, ffprobe says what they're called."""
        if self.path is None or self.labels or len(self.player.audioTracks()) < 2:
            return
        path, process = self.path, QProcess(self)
        self.process = process

        def named():
            if self.process is process:
                self.process = None
                if self.path == path:
                    self.set_labels(tracks.parse_probe(
                        bytes(process.readAllStandardOutput()).decode(errors="replace")).tracks)
            process.deleteLater()
        process.finished.connect(lambda *_: named())
        cmd = tracks.probe_command(path)
        process.start(cmd[0], cmd[1:])

    def set_labels(self, labels: list[str]):
        if len(labels) < 2 or self.labels:
            return
        self.labels = labels
        for i in range(1, len(labels)):
            p, out = QMediaPlayer(self), sound_output(self)
            p.setPlaybackRate(self.player.playbackRate())

            def pick(p=p, i=i):
                if len(p.audioTracks()) > i and p.activeAudioTrack() != i:
                    p.setActiveVideoTrack(-1)
                    p.setActiveAudioTrack(i)
            p.tracksChanged.connect(pick)
            p.setSource(QUrl.fromLocalFile(str(self.path)))
            self.extras.append((p, out))
        self.fill_menu()
        self.button.show()
        self.apply()
        self.follow_state(self.player.playbackState())
        self.changed.emit()

    def fill_menu(self):
        self.menu.clear()
        box = QWidget()
        grid = QGridLayout(box)
        for i, name in enumerate(self.labels):
            slider = QSlider(Qt.Horizontal)
            slider.setRange(0, 100)
            slider.setFixedWidth(130)
            slider.setValue(self.level(name))
            slider.valueChanged.connect(lambda v, name=name: self.set_level(name, v))
            grid.addWidget(QLabel(name), i, 0)
            grid.addWidget(slider, i, 1)
        action = QWidgetAction(self.menu)
        action.setDefaultWidget(box)
        self.menu.addAction(action)

    # ── Volumes ──

    def _levels(self) -> dict:
        try:
            found = json.loads(self.settings.value("track_volumes", "{}"))
        except (TypeError, ValueError):
            found = {}
        return found if isinstance(found, dict) else {}

    def level(self, name: str) -> int:
        """A track's volume, 0 to 100, remembered by its name for every clip."""
        value = self._levels().get(name, 100)
        return min(100, max(0, value)) if isinstance(value, int) else 100

    def set_level(self, name: str, value: int):
        self.settings.setValue("track_volumes", json.dumps({**self._levels(), name: value}))
        self.apply()

    def volumes(self) -> list[float] | None:
        """Each track's volume (0 to 1) for a highlight; None when none was turned down."""
        levels = [self.level(name) / 100 for name in self.labels]
        return levels if any(v < 1 for v in levels) else None

    def set_master(self, volume: float):
        self.master = volume
        self.apply()

    def set_muted(self, muted: bool):
        self.muted = muted
        self.apply()

    def apply(self):
        self._apply_to(0, self.output)
        for i, (p, out) in enumerate(self.extras, 1):
            # The others get it when they play (follow_state).
            if p.playbackState() == QMediaPlayer.PlayingState:
                self._apply_to(i, out)

    def _apply_to(self, i: int, out: QAudioOutput):
        level = self.level(self.labels[i]) / 100 if i < len(self.labels) else 1.0
        out.setVolume(self.master * level)
        out.setMuted(self.muted)

    # ── In step with the video ──

    def follow_state(self, state):
        for i, (p, out) in enumerate(self.extras, 1):
            if state == QMediaPlayer.PlayingState:
                self._apply_to(i, out)
                p.setAudioOutput(out)
                p.setPosition(self.player.position())
                p.play()
            elif p.playbackState() == QMediaPlayer.PlayingState:
                p.pause()
                p.setAudioOutput(None)   # or the app is listed as playing sound
        self.checked = time.monotonic()

    def follow_position(self, ms: int):
        now = time.monotonic()
        if not self.extras or now - self.checked < DRIFT_CHECK_S \
                or self.player.playbackState() != QMediaPlayer.PlayingState:
            return
        self.checked = now
        self.line_up(ms)

    def line_up(self, ms: int):
        for p, _ in self.extras:
            if abs(p.position() - ms) > DRIFT_MS * max(1.0, self.player.playbackRate()):
                p.setPosition(ms)
