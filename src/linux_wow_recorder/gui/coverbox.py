"""The "Cover chat while recording" boxes: several to drag over a frame of the newest clip."""

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout)

from .. import APP_TITLE, cover, hidechat
from . import theme
from .hidechat import HANDLE, BoxPicker

SMALLEST = 0.015   # a drawn box this small each way was a click


def sample_clip(clips_dir: Path) -> Path | None:
    """The newest clip that shows the whole screen as it's recorded: no copy, no highlight."""
    try:
        clips = [(f.stat().st_mtime, f) for f in clips_dir.glob("*.mp4")
                 if hidechat.SUFFIX not in f.name and " highlight " not in f.name]
    except OSError:
        return None
    return max(clips, default=(0, None))[1]


class CoverPicker(BoxPicker):
    """BoxPicker with several boxes: drag an empty place to add one."""

    def __init__(self, frame: QPixmap, boxes: list[hidechat.Box]):
        self.boxes = list(boxes)
        self.current = len(self.boxes) - 1
        super().__init__(frame, self.box)

    @property
    def box(self) -> hidechat.Box:
        return self.boxes[self.current] if self.boxes else hidechat.DEFAULT_BOX

    @box.setter
    def box(self, value: hidechat.Box):
        if self.boxes:
            self.boxes[self.current] = value

    def rect_of(self, box: hidechat.Box) -> QRectF:
        pic, (x, y, w, h) = self.picture(), box
        return QRectF(pic.x() + x * pic.width(), pic.y() + y * pic.height(),
                      w * pic.width(), h * pic.height())

    def box_rect(self) -> QRectF:
        return self.rect_of(self.box) if self.boxes else QRectF()

    def _corner(self, pos: QPointF) -> bool:
        return bool(self.boxes) and super()._corner(pos)

    def at(self, pos: QPointF) -> int | None:
        """The box under pos, or whose corner is; the picked one first, then the newest."""
        order = [self.current, *reversed(range(len(self.boxes)))] if self.boxes else []
        for i in order:
            r = self.rect_of(self.boxes[i])
            if r.contains(pos) or (abs(pos.x() - r.right()) <= HANDLE
                                   and abs(pos.y() - r.bottom()) <= HANDLE):
                return i
        return None

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.black)
        p.drawPixmap(self.picture().toRect(), self.frame)
        for i, box in enumerate(self.boxes):
            r = self.rect_of(box)
            colour = QColor("#e00000" if i == self.current else "#a0a0a0")
            p.fillRect(r, QColor(0, 0, 0, 200))   # see-through here, solid in the recording
            p.setPen(QPen(colour, 2))
            p.drawRect(r)
            p.fillRect(QRectF(r.right() - HANDLE / 2, r.bottom() - HANDLE / 2, HANDLE, HANDLE),
                       colour)

    def mousePressEvent(self, event):
        i = self.at(event.position())
        if i is not None:
            self.current = i
        elif len(self.boxes) >= cover.MAX_BOXES:
            return
        else:
            x, y = self._fraction(event.position())
            self.boxes.append(hidechat.clamp((x, y, 0, 0)))
            self.current = len(self.boxes) - 1
            self.drag = ("draw", (x, y), self.box)
            return
        super().mousePressEvent(event)
        self.update()

    def mouseReleaseEvent(self, event):
        drawn = self.drag is not None and self.drag[0] == "draw"
        super().mouseReleaseEvent(event)
        if drawn and max(self.box[2:]) < SMALLEST:
            self.remove()
        self.update()
        self.changed.emit()

    def remove(self):
        """Removes the picked box."""
        if self.boxes:
            del self.boxes[self.current]
            self.current = len(self.boxes) - 1
            self.update()
            self.changed.emit()


class CoverDialog(theme.Themed, QDialog):
    def __init__(self, frame: QPixmap | None, boxes: list[hidechat.Box], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"{APP_TITLE}: cover chat")
        hint = "Drag a box over each thing to cover."
        if frame is None or frame.isNull():
            frame = QPixmap(1600, 900)
            frame.fill(QColor("#30303a"))
            hint += " There's no clip yet to show here; this is your whole screen."
        self.picker = CoverPicker(frame, boxes or [hidechat.DEFAULT_BOX])
        self.remove_button = QPushButton("Remove box")
        self.remove_button.clicked.connect(self.picker.remove)
        self.remove_button.setAutoDefault(False)
        QShortcut(QKeySequence(Qt.Key_Delete), self, self.picker.remove)
        self.picker.changed.connect(
            lambda: self.remove_button.setEnabled(bool(self.picker.boxes)))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self.remove_button)
        row.addWidget(buttons, 1)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(hint))
        layout.addWidget(self.picker, 1)
        layout.addLayout(row)
        self.resize(1100, 700)
        self.retheme()

    @property
    def boxes(self) -> list[hidechat.Box]:
        return self.picker.boxes
