"""The app's look, picked in Settings > Appearance (THEMES).

The vaporwave look comes in several colours (_LOOKS), the same on every desktop, light or dark:
deep panels of one hue, a main colour for what's selected or on, a second one for headings and
focus. Desktop uses the desktop's own colours, widgets and icons instead, and follows it when
they change. In all of them text is at least 4.5:1 on the panels, and the timeline's kill, death
and lust colours are far enough apart for colour-blind eyes too.
"""

import colorsys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSettings, Qt
from PySide6.QtGui import (QBrush, QColor, QGuiApplication, QIcon, QLinearGradient, QPainter,
                           QPainterPath, QPalette, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import QApplication, QStyle

from ..config import CONFIG_DIR

SETTINGS_FILE = CONFIG_DIR / "gui.ini"   # the app's own choices (the theme, cards or table, ...)

ICONS = Path(__file__).with_name("icons")

TEXT = "#f5f0ff"


@dataclass(frozen=True)
class Look:
    """One colour of the vaporwave look: everything behind the text comes from one hue."""

    label: str
    hue: int
    main: str      # selected, on, the main buttons
    second: str    # headings, focus, links
    middle: str    # with main: the fades (the played part, the line along the top)
    warm: str      # the main buttons' other end

    def _shade(self, saturation: int, lightness: int) -> str:
        rgb = colorsys.hls_to_rgb(self.hue / 360, lightness / 100, saturation / 100)
        return "#" + "".join(f"{round(c * 255):02x}" for c in rgb)

    deep = property(lambda self: self._shade(58, 9))          # fields and lists
    panel = property(lambda self: self._shade(52, 13))
    raised = property(lambda self: self._shade(51, 18))       # buttons, menus
    hover = property(lambda self: self._shade(50, 25))
    edge = property(lambda self: self._shade(41, 36))
    hover_edge = property(lambda self: self._shade(39, 54))
    off_edge = property(lambda self: self._shade(40, 23))     # disabled, and quiet outlines
    muted = property(lambda self: self._shade(38, 76))
    faint = property(lambda self: self._shade(23, 49))
    dusk = property(lambda self: (self._shade(60, 16), self._shade(62, 8)))
    main_light = property(lambda self: QColor(self.main).lighter(118).name())


_LOOKS = {
    "vaporwave": Look("Vaporwave", 263, "#ff4da6", "#4be3ee", "#8b5cff", "#ff9a6c"),
    "blue": Look("Blue", 222, "#4da6ff", "#86f0ff", "#7a6bff", "#62e0ea"),
    "teal": Look("Teal", 186, "#2fd9c8", "#b6a6ff", "#3f8dff", "#86f0a6"),
    "green": Look("Green", 150, "#4ade80", "#d6f27a", "#1fb5a8", "#c2ee5e"),
    "gold": Look("Gold", 40, "#ffc24d", "#ffe9ad", "#ff7f50", "#ffe37d"),
    "orange": Look("Orange", 20, "#ff8f4d", "#ffd591", "#ff4d7d", "#ffc65c"),
    "red": Look("Red", 350, "#ff6678", "#ffbfa8", "#b44dff", "#ffa05c"),
}
DESKTOP = "desktop"
DEFAULT = "vaporwave"
THEMES = {**{name: look.label for name, look in _LOOKS.items()}, DESKTOP: "Desktop colors"}

_COLORS = {
    "kill": "#2fc4e8",
    "death": "#ff4d5e",
    "lust": "#ffc04d",
    "good": "#3ddc97",        # text and chip outline: completed, all fine
    "warning": "#ffb86c",     # text: something to look at
    "error": "#ff8b95",       # text: something that stops recording
    "highlight": "#c79bff",   # chip outline: a highlight of a full session
    "keep": "#ffd166",        # text: the gold star of a kept clip
}

_DESKTOP_COLORS = {      # (on a light desktop, on a dark one)
    "kill": ("#2a78d6", "#3987e5"),
    "death": ("#e34948", "#e33b5c"),
    "lust": ("#eda100", "#c98500"),
    "good": ("#176f30", "#4cc26b"),
    "warning": ("#8a5300", "#f0b44c"),
    "error": ("#c4312f", "#ff7b72"),
    "highlight": ("#7b3fc4", "#b98af0"),
    "keep": ("#8f6400", "#f0c040"),
}
_DESKTOP_ICONS = {       # (the icon theme's name, or "" for the style's own; the fallback)
    "play": ("", QStyle.SP_MediaPlay),
    "pause": ("", QStyle.SP_MediaPause),
    "volume": ("audio-volume-high", QStyle.SP_MediaVolume),
    "muted": ("audio-volume-muted", QStyle.SP_MediaVolumeMuted),
    "fullscreen": ("view-fullscreen", QStyle.SP_TitleBarMaxButton),
    "restore": ("view-restore", QStyle.SP_TitleBarNormalButton),
    "open": ("document-open", QStyle.SP_DialogOpenButton),
    "folder": ("folder-open", QStyle.SP_DirOpenIcon),
    "upload": ("document-send", QStyle.SP_ArrowUp),
    "hidden": ("view-hidden", QStyle.SP_DialogNoButton),
    "compare": ("view-split-left-right", QStyle.SP_FileDialogListView),
    "cut": ("edit-cut", QStyle.SP_DialogSaveButton),
    "draw": ("draw-freehand", QStyle.SP_FileDialogContentsView),
    "run": ("system-run", QStyle.SP_BrowserReload),
}

_current = DEFAULT
_switching = False
_desktop_ink: QColor | None = None   # the desktop's own text colour, from before apply()
_desktop_style = ""                  # and its widget style


def current() -> str:
    return _current


def is_dark() -> bool:
    return _current != DESKTOP \
        or QGuiApplication.palette().color(QPalette.Window).lightness() < 128


def color(name: str) -> QColor:
    if _current != DESKTOP:
        return QColor(_COLORS[name])
    return QColor(_DESKTOP_COLORS[name][is_dark()])


def muted() -> QColor:
    """Secondary text and neutral marks (wipes, the run start)."""
    if _current != DESKTOP:
        return QColor(_LOOKS[_current].muted)
    return QGuiApplication.palette().color(QPalette.PlaceholderText)


def icon(name: str) -> QIcon:
    if _current != DESKTOP:
        return QIcon(str(ICONS / f"{name}.svg"))
    themed, fallback = _DESKTOP_ICONS[name]
    standard = QApplication.style().standardIcon(fallback)
    return QIcon.fromTheme(themed, standard) if themed else standard


def played(track: QRectF) -> QBrush:
    """The played part of the timeline's track."""
    if _current == DESKTOP:
        return QGuiApplication.palette().highlight()
    return _fade(_LOOKS[_current], track)


def _fade(look: Look, track: QRectF) -> QBrush:
    fade = QLinearGradient(track.topLeft(), track.topRight())
    fade.setColorAt(0, QColor(look.middle))
    fade.setColorAt(1, QColor(look.main))
    return QBrush(fade)


def bar(hovered: bool) -> QColor:
    """The bar between two parts of the window; grip() is for the dots on it."""
    if _current != DESKTOP:
        look = _LOOKS[_current]
        return QColor(look.main if hovered else look.raised)
    return QGuiApplication.palette().highlight().color() if hovered else QColor("black")


def grip() -> QColor:
    return muted() if _current != DESKTOP else QColor("#bbbbbb")


def desktop_ink() -> QColor:
    """The desktop's own text colour, not the app's: light on a dark desktop."""
    if _current == DESKTOP:
        return QGuiApplication.palette().color(QPalette.WindowText)
    scheme = QGuiApplication.styleHints().colorScheme()
    if scheme == Qt.ColorScheme.Dark:
        return QColor("#fcfcfc")
    if scheme == Qt.ColorScheme.Light:
        return QColor("#232629")
    return _desktop_ink or QGuiApplication.palette().color(QPalette.WindowText)


def apply(app):
    """Gives the whole app the look the user picked; called once, before any window."""
    global _desktop_ink, _desktop_style
    _desktop_ink = app.palette().color(QPalette.WindowText)
    _desktop_style = app.style().objectName()
    saved = QSettings(str(SETTINGS_FILE), QSettings.IniFormat).value("theme")
    switch(app, saved if saved in THEMES else DEFAULT)


def pick(app, name: str):
    """The user's choice: changes every open window right away, and is remembered."""
    QSettings(str(SETTINGS_FILE), QSettings.IniFormat).setValue("theme", name)
    switch(app, name)


def switch(app, name: str):
    global _current, _switching
    before, _current, _switching = _current, name, True
    try:
        if name != DESKTOP:
            app.setStyle("Fusion")   # the same drawing everywhere, under the style sheet
            app.setPalette(palette())
            app.setStyleSheet(style_sheet())
        elif before != name:
            app.setStyleSheet("")
            if _desktop_style:
                app.setStyle(_desktop_style)
            app.setPalette(QPalette())   # back to the desktop's, and following it
    finally:
        _switching = False
    for window in app.topLevelWidgets():
        if isinstance(window, Themed):
            window.retheme()


def palette() -> QPalette:
    look = _LOOKS[_current]
    pal = QPalette()
    for role, value in ((QPalette.Window, look.panel), (QPalette.WindowText, TEXT),
                        (QPalette.Base, look.deep), (QPalette.AlternateBase, look.panel),
                        (QPalette.Text, TEXT), (QPalette.PlaceholderText, look.muted),
                        (QPalette.Button, look.raised), (QPalette.ButtonText, TEXT),
                        (QPalette.BrightText, "#ffffff"), (QPalette.ToolTipBase, look.raised),
                        (QPalette.ToolTipText, TEXT), (QPalette.Highlight, look.main),
                        (QPalette.HighlightedText, look.deep), (QPalette.Accent, look.main),
                        (QPalette.Link, look.second), (QPalette.LinkVisited, look.muted),
                        (QPalette.Light, look.edge), (QPalette.Midlight, look.off_edge),
                        (QPalette.Mid, look.off_edge), (QPalette.Dark, look.dusk[1]),
                        (QPalette.Shadow, "#000000")):
        pal.setColor(role, QColor(value))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor(look.faint))
    return pal


def _desktop_sheet() -> str:
    """The little the desktop's own look needs on top, for each window."""
    return (f'QLabel[muted="true"] {{ color: {muted().name()}; }}'
            "QPushButton#primary { background: palette(highlight); color: palette(highlighted-text);"
            " border: none; border-radius: 4px; padding: 6px 14px; font-weight: 600; }")


class Themed:
    """For a window: it follows the theme. Call retheme() once it's built; what the window sets
    by itself (icons, marks, coloured text) goes in its apply_theme().

    Except with the desktop's colours, it's painted as a dusk, glowing in two corners, with a
    neon line along the top: kept as a picture, as it's behind everything that repaints."""

    _backdrop: QPixmap | None = None
    _themed = False     # built, so it can be themed
    _theming = False

    def apply_theme(self):
        pass

    def retheme(self):
        self._themed = self._theming = True   # setStyleSheet sends palette changes of its own
        try:
            self.setStyleSheet(_desktop_sheet() if _current == DESKTOP else "")
            self.apply_theme()
        finally:
            self._theming = False
        self._backdrop = None
        self.update()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.PaletteChange and self._themed \
                and not self._theming and not _switching:
            self.retheme()   # the desktop's colours changed

    def paintEvent(self, event):
        if _current == DESKTOP:
            super().paintEvent(event)
            return
        ratio = self.devicePixelRatioF()
        size = self.size() * ratio
        if self._backdrop is None or self._backdrop.size() != size:
            self._backdrop = QPixmap(size)
            self._backdrop.setDevicePixelRatio(ratio)
            p = QPainter(self._backdrop)
            _paint_backdrop(p, self.width(), self.height(), _LOOKS[_current])
            p.end()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._backdrop)
        p.end()


def _paint_backdrop(p: QPainter, w: int, h: int, look: Look):
    dusk = QLinearGradient(0, 0, 0, h)
    dusk.setColorAt(0, QColor(look.dusk[0]))
    dusk.setColorAt(1, QColor(look.dusk[1]))
    p.fillRect(0, 0, w, h, dusk)
    for x, y, value, alpha in ((w, 0, look.main, 60), (0, h, look.second, 45)):
        glow = QRadialGradient(QPointF(x, y), max(w, h) * 0.45)
        near, far = QColor(value), QColor(value)
        near.setAlpha(alpha)
        far.setAlpha(0)
        glow.setColorAt(0, near)
        glow.setColorAt(1, far)
        p.fillRect(0, 0, w, h, glow)
    neon = QLinearGradient(0, 0, w, 0)
    for at, value in ((0, look.second), (0.5, look.middle), (1, look.main)):
        neon.setColorAt(at, QColor(value))
    p.fillRect(0, 0, w, 2, neon)


def preview(name: str) -> QIcon:
    """A small picture of a theme, for its button in Settings."""
    width, height, scale = 132, 78, 2
    look = _LOOKS.get(name)
    if look:
        back, card, text, lit = look.deep, look.raised, QColor(look.muted), QColor(look.main)
        marks = [QColor(_COLORS[c]) for c in ("kill", "lust")]
    else:
        dark = desktop_ink().lightness() > 128
        back, card = ("#202326", "#31363b") if dark else ("#eff0f1", "#ffffff")
        text, lit = QColor("#9a9fa3" if dark else "#7f8487"), QColor("#3daee9")
        marks = [QColor(_DESKTOP_COLORS[c][dark]) for c in ("kill", "lust")]
    pix = QPixmap(width * scale, height * scale)
    pix.setDevicePixelRatio(scale)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    window = QPainterPath()
    window.addRoundedRect(QRectF(0.5, 0.5, width - 1, height - 1), 6, 6)
    p.setClipPath(window)
    p.fillRect(0, 0, width, height, QColor(back))
    if look:
        _paint_backdrop(p, width, height, look)
    p.setPen(Qt.NoPen)
    for i in range(3):   # a list with the first row selected, and a player beside it
        p.setBrush(lit if i == 0 else QColor(card))
        p.drawRoundedRect(QRectF(8, 10 + i * 21, 46, 17), 2, 2)
    p.setBrush(Qt.black)
    p.drawRoundedRect(QRectF(62, 10, 62, 36), 2, 2)
    for x, long, mark in ((62, 22, marks[0]), (92, 8, marks[1]), (108, 16, marks[0])):
        p.setBrush(mark)
        p.drawRoundedRect(QRectF(x, 51, long, 4), 1, 1)
    track = QRectF(62, 60, 62, 4)
    p.setBrush(text)
    p.drawRoundedRect(track, 2, 2)
    p.setBrush(_fade(look, track) if look else lit)
    p.drawRoundedRect(QRectF(62, 60, 40, 4), 2, 2)
    p.setClipping(False)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(look.edge) if look else text, 1))
    p.drawPath(window)
    p.end()
    return QIcon(pix)


def _rgba(value: str, alpha: int) -> str:
    c = QColor(value)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha})"


def style_sheet() -> str:
    look = _LOOKS[_current]

    def url(name):
        return f'url("{(ICONS / name).as_posix()}.svg")'
    lit = (f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {_rgba(look.main, 95)},"
           f" stop:1 {_rgba(look.middle, 35)})")
    sunset = f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {look.main}, stop:1 {look.warm})"
    return f"""
QToolTip {{ background: {look.raised}; color: {TEXT}; border: 1px solid {look.edge}; padding: 3px; }}
QLabel[muted="true"] {{ color: {look.muted}; }}
QLabel[heading="true"] {{ color: {look.second}; }}

QPushButton {{ background: {look.raised}; color: {TEXT}; border: 1px solid {look.edge};
    border-radius: 4px; padding: 5px 12px; }}
QPushButton:hover {{ background: {look.hover}; border-color: {look.hover_edge}; }}
QPushButton:pressed {{ background: {look.deep}; }}
QPushButton:focus {{ border-color: {look.second}; }}
QPushButton:disabled {{ background: {look.panel}; color: {look.faint}; border-color: {look.off_edge}; }}
QPushButton#primary, QPushButton:default {{ background: {sunset}; color: {look.deep}; border: none;
    padding: 6px 14px; font-weight: 600; }}
QPushButton#primary:hover, QPushButton:default:hover {{ background: {look.main_light}; }}
QPushButton#primary:focus, QPushButton:default:focus {{ border: 1px solid {TEXT}; padding: 5px 13px; }}
QPushButton#primary:disabled, QPushButton:default:disabled {{ background: {look.raised}; color: {look.faint}; }}
QPushButton[tab="true"] {{ background: transparent; color: {look.muted}; border: none;
    border-bottom: 2px solid {look.edge}; border-radius: 0; padding: 6px 9px; }}
QPushButton[tab="true"]:hover, QPushButton[tab="true"]:focus {{ color: {TEXT};
    border-bottom-color: {look.second}; }}
QPushButton[tab="true"]:checked {{ color: {TEXT}; border-bottom-color: {look.main};
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {_rgba(look.main, 0)},
        stop:1 {_rgba(look.main, 70)}); }}
QToolButton {{ background: transparent; color: {TEXT}; border: 1px solid transparent;
    border-radius: 4px; padding: 4px; }}
QToolButton:hover {{ background: {look.hover}; border-color: {look.edge}; }}
QToolButton:checked {{ background: {_rgba(look.main, 60)}; border-color: {look.main}; }}
QToolButton#theme {{ background: {look.raised}; border: 2px solid {look.edge}; border-radius: 6px;
    padding: 8px; }}
QToolButton#theme:hover, QToolButton#theme:focus {{ border-color: {look.second}; }}
QToolButton#theme:checked {{ background: {_rgba(look.main, 60)}; border-color: {look.main}; }}
QToolButton:disabled {{ color: {look.faint}; }}
QToolButton[popupMode="1"] {{ padding-right: 18px; }}
QToolButton::menu-button {{ border: none; width: 16px; }}
QToolButton::menu-arrow {{ image: {url("down")}; width: 10px; height: 10px; }}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ background: {look.deep};
    color: {TEXT}; border: 1px solid {look.edge}; border-radius: 4px; padding: 4px 6px;
    selection-background-color: {look.main}; selection-color: {look.deep}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus {{ border-color: {look.second}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    color: {look.faint}; border-color: {look.off_edge}; }}
QAbstractSpinBox QLineEdit {{ background: transparent; border: none; padding: 0; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-position: top right; width: 18px;
    border: none; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-position: bottom right;
    width: 18px; border: none; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {look.hover}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ image: {url("up")}; width: 10px; height: 10px; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ image: {url("down")}; width: 10px;
    height: 10px; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: {url("down")}; width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {look.raised}; border: 1px solid {look.edge};
    selection-background-color: {look.main}; selection-color: {look.deep}; }}

QCheckBox, QRadioButton {{ spacing: 8px; }}
QCheckBox:focus, QRadioButton:focus {{ color: {look.second}; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {look.faint}; }}
QCheckBox::indicator {{ width: 32px; height: 16px; border: 1px solid {look.hover_edge};
    border-radius: 9px; background: {look.raised}; image: {url("knob-off")}; }}
QCheckBox::indicator:checked {{ background: {look.main}; border-color: {look.main_light};
    image: {url("knob-on")}; }}
QCheckBox::indicator:disabled {{ background: {look.panel}; border-color: {look.off_edge}; }}
QRadioButton::indicator, QMenu::indicator {{ width: 12px; height: 12px; border-radius: 7px;
    border: 1px solid {look.hover_edge}; background: {look.deep}; }}
QRadioButton::indicator:checked, QMenu::indicator:checked {{ border-color: {look.main};
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5, stop:0 {look.main},
        stop:0.55 {look.main}, stop:0.65 {look.deep}, stop:1 {look.deep}); }}

QSlider::groove:horizontal {{ background: {look.edge}; height: 4px; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {look.main}; height: 4px; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: {TEXT}; border: 2px solid {look.main}; width: 10px;
    height: 10px; margin: -5px 0; border-radius: 7px; }}

QListWidget, QTreeWidget {{ background: {_rgba(look.deep, 190)}; color: {TEXT};
    alternate-background-color: {_rgba(look.raised, 120)}; border: 1px solid {look.off_edge};
    border-radius: 4px; outline: none; }}
QListWidget::item, QTreeWidget::item {{ border: none; }}
QListWidget::item {{ border-left: 3px solid transparent; }}
QListWidget::item:hover, QTreeWidget::item:hover {{ background: {_rgba(look.middle, 45)}; }}
QListWidget::item:selected {{ background: {lit}; color: {TEXT}; border-left: 3px solid {look.main}; }}
QTreeWidget::item:selected {{ background: {_rgba(look.main, 75)}; color: {TEXT}; }}
QHeaderView {{ background: {look.panel}; }}
QHeaderView::section {{ background: {look.panel}; color: {look.muted}; border: none;
    border-bottom: 1px solid {look.edge}; padding: 5px 6px; }}

QTabWidget::pane {{ border: none; }}
QTabBar {{ background: transparent; qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {look.muted}; border: none;
    border-bottom: 2px solid transparent; padding: 6px 12px; }}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom-color: {look.main}; }}

QGroupBox {{ border: 1px solid {look.edge}; border-radius: 6px; margin-top: 10px; padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {look.second}; }}
QFrame#checklist {{ background: {_rgba(look.raised, 120)}; border: 1px solid {_COLORS["warning"]};
    border-radius: 6px; }}
QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; }}

QScrollBar {{ background: transparent; border: none; }}
QScrollBar:vertical {{ width: 10px; }}
QScrollBar:horizontal {{ height: 10px; }}
QScrollBar::handle {{ background: {look.edge}; border-radius: 4px; margin: 1px; }}
QScrollBar::handle:vertical {{ min-height: 28px; }}
QScrollBar::handle:horizontal {{ min-width: 28px; }}
QScrollBar::handle:hover {{ background: {look.main}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QMenu {{ background: {look.raised}; color: {TEXT}; border: 1px solid {look.edge}; padding: 4px; }}
QMenu::item {{ padding: 5px 24px 5px 28px; border-radius: 3px; }}
QMenu::item:selected {{ background: {lit}; }}
QMenu::item:disabled {{ color: {look.muted}; }}
QMenu::separator {{ height: 1px; background: {look.edge}; margin: 4px 6px; }}
QMenu::indicator {{ left: 8px; }}
QProgressBar {{ background: {look.deep}; border: 1px solid {look.edge}; border-radius: 4px;
    text-align: center; }}
QProgressBar::chunk {{ background: {look.middle}; border-radius: 3px; }}
"""
