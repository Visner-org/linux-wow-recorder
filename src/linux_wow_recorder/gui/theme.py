"""The app's look, picked in Settings > Appearance (THEMES).

The vaporwave look comes in several colours (_LOOKS), the same on every desktop, light or dark:
deep panels of one hue, a main colour for what's selected or on, a second one for headings and
focus. Cosmic Toon (Toon) is drawn like a space cartoon on top of that: dark outlines, buttons
that press down, a ringed planet. Desktop uses the desktop's own colours, widgets and icons
instead, and follows it when they change. In all of them text is at least 4.5:1 on the panels, and the timeline's kill, death
and lust colours are far enough apart for colour-blind eyes too.
"""

import colorsys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSettings, Qt
from PySide6.QtGui import (QBrush, QColor, QGuiApplication, QIcon, QLinearGradient, QPainter,
                           QPainterPath, QPalette, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import QApplication, QStyle

from .. import config

SETTINGS_FILE = config.CONFIG_DIR / "gui.ini"   # the app's own choices (the theme, cards or table, ...)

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
    ink = ""       # the thick dark outline round everything, for a look that has one


@dataclass(frozen=True)
class Toon(Look):
    """A space cartoon: teal glass panels on a purple sky, everything outlined in ink. More
    colours than one hue has, so they're all named here."""

    ink = "#0b0522"
    deep = "#0a2136"
    panel = "#2f1a63"
    raised = "#123f59"
    hover = "#1a5a78"
    edge = "#21b5b8"
    hover_edge = "#5cf5ea"
    off_edge = "#3f5a86"
    muted = "#c0cbf4"
    faint = "#8f8dbd"
    dusk = ("#4b2799", "#22124f")
    glass = ("#10364f", "#143f5b")                    # lists, and every other row
    button = ("#7a50e0", "#6a42cc", "#3a2283")        # a button's light top, face and lower edge
    main_button = ("#ffd43b", "#ffab2e", "#c4560f")
    picked = "#5532b0"                                # the selected row
    far = ("#502688", "#3e1c76", "#18435c", "#10354d")   # the backdrop's planet: dim, text goes on it
    near = ("#ff9f3d", "#e0592f", "#ffe36b", "#2fd9c8")  # the player's


_LOOKS = {
    "vaporwave": Look("Vaporwave", 263, "#ff4da6", "#4be3ee", "#8b5cff", "#ff9a6c"),
    "blue": Look("Blue", 222, "#4da6ff", "#86f0ff", "#7a6bff", "#62e0ea"),
    "teal": Look("Teal", 186, "#2fd9c8", "#b6a6ff", "#3f8dff", "#86f0a6"),
    "green": Look("Green", 150, "#4ade80", "#d6f27a", "#1fb5a8", "#c2ee5e"),
    "gold": Look("Gold", 40, "#ffc24d", "#ffe9ad", "#ff7f50", "#ffe37d"),
    "orange": Look("Orange", 20, "#ff8f4d", "#ffd591", "#ff4d7d", "#ffc65c"),
    "red": Look("Red", 350, "#ff6678", "#ffbfa8", "#b44dff", "#ffa05c"),
    "toon": Toon("Cosmic Toon", 263, "#ffa632", "#52f2e4", "#8a5cf0", "#ffdc47"),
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


def ink() -> QColor | None:
    """The dark outline round painted things, in a look that has one."""
    look = _LOOKS.get(_current)
    return QColor(look.ink) if look and look.ink else None


def outline(width: float = 2) -> QPen:
    """A pen for that outline; none in the other looks."""
    line = ink()
    return QPen(line, width) if line else QPen(Qt.NoPen)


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


def _picked() -> str | None:
    """The look the user picked, or None: only pick() writes it down."""
    saved = QSettings(str(SETTINGS_FILE), QSettings.IniFormat).value("theme")
    return saved if saved in THEMES else None


def _unpicked() -> str:
    """The look until the user picks one: Cosmic Toon for those who only play WildStar."""
    try:
        return "toon" if config.load().wildstar_only else DEFAULT
    except (config.ConfigError, OSError):
        return DEFAULT


def follow(app, choice: str | None = None):
    """Unless the user picked a look, switches to the one for the game they chose (a config.GAMES
    key; None: the saved config's)."""
    if _picked():
        return
    look = _unpicked() if choice is None else "toon" if choice == config.WILDSTAR else DEFAULT
    if look != _current:
        switch(app, look)


def apply(app):
    """Gives the whole app the look the user picked; called once, before any window."""
    global _desktop_ink, _desktop_style
    _desktop_ink = app.palette().color(QPalette.WindowText)
    _desktop_style = app.style().objectName()
    switch(app, _picked() or _unpicked())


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


# Where the stars are (parts of the width and height) and how big, px.
_STARS = ((0.04, 0.30, 5), (0.11, 0.78, 7), (0.19, 0.12, 6), (0.27, 0.55, 4), (0.36, 0.86, 6),
          (0.43, 0.20, 8), (0.58, 0.70, 4), (0.66, 0.10, 5), (0.74, 0.42, 7), (0.83, 0.16, 5),
          (0.90, 0.60, 6), (0.96, 0.33, 8))


def _paint_stars(p: QPainter, w: float, h: float, color: QColor, scale: float = 1):
    p.setPen(Qt.NoPen)
    p.setBrush(color)
    for x, y, size in _STARS:
        at, r = QPointF(x * w, y * h), size * scale
        star = QPainterPath(at + QPointF(0, -r))
        for dx, dy in ((r, 0), (0, r), (-r, 0), (0, -r)):   # four points, curved in between
            star.quadTo(at, at + QPointF(dx, dy))
        p.drawPath(star)


def _paint_planet(p: QPainter, at: QPointF, r: float, colors: tuple, ink: str):
    """A ringed planet in flat cartoon colours: its light side, shade, ring and ring's shade."""
    light, shade, ring, ring_shade = (QColor(c) for c in colors)
    line = QPen(QColor(ink), max(1.5, r / 16))
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(at)
    p.rotate(-20)
    band = QPainterPath()
    band.addEllipse(QPointF(0, 0), r * 1.9, r * 0.52)
    hole = QPainterPath()
    hole.addEllipse(QPointF(0, 0), r * 1.36, r * 0.3)
    band -= hole
    inner = QPainterPath()   # the ring's darker inside half
    inner.addEllipse(QPointF(0, 0), r * 1.62, r * 0.41)
    globe = QPainterPath()
    globe.addEllipse(QPointF(0, 0), r, r)
    lit = QPainterPath()
    lit.addEllipse(QPointF(-r * 0.28, -r * 0.24), r * 0.98, r * 0.98)

    def paint_ring():
        p.setPen(line)
        p.setBrush(ring)
        p.drawPath(band)
        p.setPen(Qt.NoPen)
        p.setBrush(ring_shade)
        p.drawPath(band & inner)
        p.setPen(line)
        p.setBrush(Qt.NoBrush)
        p.drawPath(band)
    paint_ring()
    p.setPen(Qt.NoPen)
    p.setBrush(shade)
    p.drawPath(globe)
    p.setBrush(light)
    p.drawPath(globe & lit)
    p.setBrush(shade)   # craters
    for x, y, size in ((-0.42, -0.5, 0.17), (0.12, -0.66, 0.1), (-0.05, -0.28, 0.08)):
        p.drawEllipse(QPointF(x * r, y * r), size * r, size * r * 0.8)
    p.setPen(line)
    p.setBrush(Qt.NoBrush)
    p.drawPath(globe)
    p.setClipRect(QRectF(-r * 2, 0, r * 4, r * 2))   # the ring's near half, over the globe
    paint_ring()
    p.restore()


def paint_poster(p: QPainter, rect: QRectF):
    """Behind the app's icon in the player, before a clip is played: black, or space."""
    p.fillRect(rect, Qt.black)
    look = _LOOKS.get(_current)
    if look and look.ink:
        _paint_space(p, rect, look)


def _paint_space(p: QPainter, rect: QRectF, look: Toon, planets: bool = True):
    w, h = rect.width(), rect.height()
    p.save()
    p.setClipRect(rect)
    p.translate(rect.topLeft())
    p.setRenderHint(QPainter.Antialiasing)
    p.fillRect(QRectF(0, 0, w, h), QColor(look.ink))
    p.setPen(Qt.NoPen)
    for size, value in ((1.0, "#1b0d42"), (0.78, "#2b1563"), (0.55, "#3f2088")):   # flat glows
        p.setBrush(QColor(value))
        p.drawEllipse(QPointF(w / 2, h / 2), w * 0.62 * size, h * 0.8 * size)
    _paint_stars(p, w, h, QColor(look.warm), h / 420)
    if planets:
        _paint_planet(p, QPointF(w * 0.83, h * 0.74), h * 0.15, look.near, look.ink)
        _paint_planet(p, QPointF(w * 0.14, h * 0.24), h * 0.06,
                      (look.second, "#1f9fb0", "#b48cff", look.button[0]), look.ink)
    p.restore()


def _paint_toon_backdrop(p: QPainter, w: int, h: int, look: Toon):
    """Dim enough for text on any of it."""
    p.setRenderHint(QPainter.Antialiasing)
    _paint_stars(p, w, h, QColor("#482c96"))
    r = min(110.0, min(w, h) * 0.17)
    _paint_planet(p, QPointF(w - r * 0.9, h - r * 0.75), r, look.far, look.dusk[1])
    x = 0.0
    for part, value in ((0.5, look.second), (0.3, look.warm), (0.2, look.main)):   # flat stripes
        p.fillRect(QRectF(x, 0, w * part, 4), QColor(value))
        x += w * part
    p.fillRect(QRectF(0, 4, w, 2), QColor(look.ink))


def _paint_backdrop(p: QPainter, w: int, h: int, look: Look):
    dusk = QLinearGradient(0, 0, 0, h)
    dusk.setColorAt(0, QColor(look.dusk[0]))
    dusk.setColorAt(1, QColor(look.dusk[1]))
    p.fillRect(0, 0, w, h, dusk)
    if look.ink:
        _paint_toon_backdrop(p, w, h, look)
        return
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
    line = QPen(QColor(look.ink), 2) if look and look.ink else QPen(Qt.NoPen)
    p.setPen(line)
    for i in range(3):   # a list with the first row selected, and a player beside it
        p.setBrush(lit if i == 0 else QColor(card))
        p.drawRoundedRect(QRectF(8, 10 + i * 21, 46, 17), 2, 2)
    p.setBrush(Qt.black)
    p.drawRoundedRect(QRectF(62, 10, 62, 36), 2, 2)
    if look and look.ink:
        _paint_space(p, QRectF(63, 11, 60, 34), look, planets=False)
        _paint_planet(p, QPointF(93, 28), 10, look.near, look.ink)
    p.setPen(Qt.NoPen)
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
QPushButton#game {{ border: 2px solid {look.edge}; padding: 8px 18px; }}
QPushButton#game:hover, QPushButton#game:focus {{ border-color: {look.second}; }}
QPushButton#game:checked {{ background: {_rgba(look.main, 60)}; border-color: {look.main}; }}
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
""" + (_toon_sheet(look) if look.ink else "")


def _toon_sheet(look: Toon) -> str:
    """What a space cartoon has different: on top of the sheet above, so in its order."""
    def raised_button(colors):   # flat shading: a light top, the face, and the edge it stands on
        light, face, low = colors
        return (f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {light}, stop:0.42 {light},"
                f" stop:0.43 {face}, stop:0.85 {face}, stop:0.86 {low}, stop:1 {low})")
    button, main = raised_button(look.button), raised_button(look.main_button)
    lit = raised_button(("#9068f2", "#7a50e0", look.button[2]))
    main_lit = raised_button(("#ffe883", "#ffc247", look.main_button[2]))
    line = f"2px solid {look.ink}"
    return f"""
QToolTip {{ border: 2px solid {look.edge}; padding: 4px; }}

QPushButton {{ background: {button}; border: {line}; border-radius: 9px; padding: 4px 11px 8px 11px;
    font-weight: 600; }}
QPushButton:hover {{ background: {lit}; border-color: {look.ink}; }}
QPushButton:focus {{ border-color: {look.warm}; }}
QPushButton:pressed {{ background: {look.button[1]}; margin-top: 4px; padding: 4px 11px; }}
QPushButton:disabled {{ background: {look.panel}; color: {look.faint}; border-color: {look.off_edge}; }}
QPushButton#primary, QPushButton:default {{ background: {main}; color: {look.ink}; border: {line};
    padding: 4px 11px 8px 11px; }}
QPushButton#primary:hover, QPushButton:default:hover {{ background: {main_lit}; }}
QPushButton#primary:focus, QPushButton:default:focus {{ border: 2px solid {TEXT};
    padding: 4px 11px 8px 11px; }}
QPushButton#primary:pressed, QPushButton:default:pressed {{ background: {look.main_button[1]};
    margin-top: 4px; padding: 4px 11px; }}
QPushButton#primary:disabled, QPushButton:default:disabled {{ background: {look.panel};
    color: {look.faint}; border: 2px solid {look.off_edge}; }}
QPushButton[tab="true"] {{ background: {look.deep}; color: {look.muted}; border: {line};
    border-radius: 0; border-top-left-radius: 9px; border-top-right-radius: 9px; padding: 5px 8px;
    margin: 0; }}
QPushButton[tab="true"]:hover {{ background: {look.hover}; color: {TEXT}; border-color: {look.ink}; }}
QPushButton[tab="true"]:focus {{ color: {TEXT}; border-color: {look.warm}; }}
QPushButton[tab="true"]:checked {{ background: {look.second}; color: {look.ink};
    border-color: {look.ink}; }}
QPushButton[tab="true"]:checked:focus {{ border-color: {look.warm}; }}

QPushButton#game {{ background: {look.raised}; border: 3px solid {look.ink}; border-radius: 10px;
    padding: 8px 18px; }}
QPushButton#game:hover, QPushButton#game:focus {{ border-color: {look.warm}; }}
QPushButton#game:checked {{ background: {look.picked}; border-color: {look.main}; }}

QToolButton {{ border: 2px solid transparent; border-radius: 8px; padding: 3px; }}
QToolButton:hover {{ background: {look.button[1]}; border-color: {look.ink}; }}
QToolButton:checked {{ background: {look.picked}; border-color: {look.second}; }}
QToolButton#theme {{ background: {look.raised}; border: 3px solid {look.ink}; border-radius: 10px;
    padding: 7px; }}
QToolButton#theme:hover, QToolButton#theme:focus {{ border-color: {look.warm}; }}
QToolButton#theme:checked {{ background: {look.picked}; border-color: {look.main}; }}
QToolButton#theme:checked:focus {{ border-color: {look.warm}; }}
QToolButton[popupMode="1"] {{ padding-right: 18px; }}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    border: 2px solid {look.edge}; border-radius: 8px; padding: 4px 6px; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QComboBox:focus {{ border-color: {look.warm}; }}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    border-color: {look.off_edge}; }}
QAbstractSpinBox QLineEdit {{ border: none; padding: 0; }}
QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{ border-color: {look.hover_edge}; }}
QComboBox QAbstractItemView {{ border: 2px solid {look.edge}; border-radius: 0; }}

QCheckBox:focus, QRadioButton:focus {{ color: {look.warm}; }}
QCheckBox::indicator {{ border: {line}; border-radius: 10px; background: {look.off_edge}; }}
QCheckBox::indicator:checked {{ background: {look.main_button[2]}; border-color: {look.ink}; }}
QCheckBox::indicator:focus {{ border-color: {look.warm}; }}
QCheckBox::indicator:disabled {{ background: {look.panel}; border-color: {look.off_edge}; }}
QRadioButton::indicator, QMenu::indicator {{ border: 2px solid {look.edge}; border-radius: 8px; }}
QRadioButton::indicator:checked, QMenu::indicator:checked {{ border-color: {look.main}; }}
QRadioButton::indicator:disabled {{ border-color: {look.off_edge}; }}

QSlider::groove:horizontal {{ background: {look.deep}; height: 6px; border: {line}; border-radius: 5px; }}
QSlider::sub-page:horizontal {{ background: {look.main}; height: 6px; border: {line};
    border-radius: 5px; }}
QSlider::handle:horizontal {{ background: {look.warm}; border: {line}; width: 10px; height: 14px;
    margin: -5px 0; border-radius: 5px; }}
QSlider::handle:horizontal:hover {{ background: {TEXT}; }}
QSlider::sub-page:horizontal:disabled, QSlider::handle:horizontal:disabled {{
    background: {look.off_edge}; }}

QListWidget, QTreeWidget {{ background: {look.glass[0]}; alternate-background-color: {look.glass[1]};
    border: 2px solid {look.edge}; border-radius: 8px; padding: 3px; }}
QListWidget:focus, QTreeWidget:focus {{ border-color: {look.hover_edge}; }}
QListWidget::item {{ border-left: 5px solid transparent; }}
QListWidget::item:hover, QTreeWidget::item:hover {{ background: {look.hover}; }}
QListWidget::item:selected {{ background: {look.picked}; border-left: 5px solid {look.main}; }}
QTreeWidget::item:selected {{ background: {look.picked}; }}
QHeaderView, QHeaderView::section {{ background: {look.deep}; }}
QHeaderView::section {{ color: {look.second}; border-bottom: 2px solid {look.edge}; }}

QTabBar::tab {{ background: {look.deep}; border: {line}; border-bottom: none; margin-right: 2px;
    border-top-left-radius: 9px; border-top-right-radius: 9px; padding: 5px 12px; }}
QTabBar::tab:hover {{ background: {look.hover}; }}
QTabBar::tab:selected {{ background: {look.second}; color: {look.ink}; }}
QTabBar::tab:focus {{ border-color: {look.warm}; }}

QGroupBox {{ border: 2px solid {look.edge}; border-radius: 10px; }}
QFrame#checklist {{ background: {look.glass[0]}; }}

QScrollBar:vertical {{ width: 12px; }}
QScrollBar:horizontal {{ height: 12px; }}
QScrollBar::handle {{ background: {look.edge}; border: {line}; border-radius: 5px; margin: 0; }}
QScrollBar::handle:hover {{ background: {look.warm}; }}

QMenu {{ border: 2px solid {look.edge}; }}
QMenu::item {{ border-radius: 6px; }}
QMenu::item:selected {{ background: {look.picked}; }}
QMenu::separator {{ height: 2px; }}
QProgressBar {{ border: 2px solid {look.edge}; border-radius: 8px; font-weight: 600; }}
QProgressBar::chunk {{ background: {look.button[1]}; border-radius: 5px; }}
"""
