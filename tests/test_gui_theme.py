"""The app's look (gui/theme.py): every picture it names is there, and text is readable."""

import re
from pathlib import Path

import pytest

pytest.importorskip("pytestqt")
pytest.importorskip("PySide6.QtMultimedia")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QPainter, QPalette  # noqa: E402

from linux_wow_recorder import config, service  # noqa: E402
from linux_wow_recorder.gui import browser, settings, theme  # noqa: E402


@pytest.fixture(autouse=True)
def _back_to_plain(qapp):
    """The other tests' windows keep the look they always had."""
    yield
    theme.SETTINGS_FILE.unlink(missing_ok=True)
    theme.switch(qapp, theme.DESKTOP)
    theme._current = theme.DEFAULT


def test_every_icon_named_is_there(qapp):
    assert not QIcon(str(theme.ICONS.with_name("icon.svg"))).pixmap(64, 64).isNull()
    named = set(re.findall(r'url\("([^"]+)"\)', theme.style_sheet()))
    source = "".join(f.read_text() for f in Path(theme.__file__).parent.glob("*.py"))
    named |= {str(theme.ICONS / f"{n}.svg") for n in re.findall(r'theme\.icon\("([a-z]+)"', source)}
    theme.switch(qapp, "toon")
    named |= set(re.findall(r'url\("([^"]+)"\)', theme.style_sheet()))
    assert named and not [f for f in named if not Path(f).is_file()]
    for f in theme.ICONS.glob("*.svg"):
        assert not QIcon(str(f)).pixmap(20, 20).isNull(), f.name
    for look in theme.THEMES:
        theme.switch(qapp, look)
        assert not [n for n in theme._DESKTOP_ICONS if theme.icon(n).pixmap(20, 20).isNull()]


def _contrast(a: QColor, b: QColor) -> float:
    def light(c):
        parts = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                 for v in (c.redF(), c.greenF(), c.blueF())]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


@pytest.mark.parametrize("name", theme._LOOKS)
def test_text_is_readable_on_the_panels(qapp, name):
    theme.switch(qapp, name)
    look = theme._LOOKS[name]
    texts = [QColor(theme.TEXT), theme.muted(), QColor(look.second),
             *(theme.color(n) for n in ("good", "warning", "error", "keep"))]
    for panel in (look.deep, look.panel, look.raised):
        assert min(_contrast(t, QColor(panel)) for t in texts) >= 4.5
    for button in (look.main, look.main_light, look.warm):
        assert _contrast(QColor(look.deep), QColor(button)) >= 4.5


def test_text_is_readable_all_over_the_space_cartoon(qapp):
    theme.switch(qapp, "toon")
    look = theme._LOOKS["toon"]
    texts = [QColor(theme.TEXT), theme.muted(), QColor(look.second), QColor(look.warm),
             *(theme.color(n) for n in ("good", "warning", "error", "keep"))]
    for w, h in ((760, 680), (1400, 860)):   # its background: the stars and the planet too
        picture = QImage(w, h, QImage.Format_RGB32)
        p = QPainter(picture)
        theme._paint_backdrop(p, w, h, look)
        p.end()
        behind = {picture.pixel(x, y) for x in range(0, w, 3) for y in range(6, h, 3)}
        assert min(_contrast(t, QColor(c)) for t in texts for c in behind) >= 4.5
    for row in look.glass:
        assert min(_contrast(t, QColor(row)) for t in texts) >= 4.5
    assert min(_contrast(t, QColor(look.picked)) for t in (texts[0], theme.muted(),
                                                          theme.color("keep"))) >= 4.5
    for button in look.button[:2]:
        assert _contrast(QColor(theme.TEXT), QColor(button)) >= 4.5
    badges = [theme.muted(), *(theme.color(n) for n in ("good", "warning", "highlight"))]
    for light in (*look.main_button[:2], QColor(look.second), *badges):
        assert _contrast(theme.ink(), QColor(light)) >= 4.5


def test_only_the_space_cartoon_has_outlines(qapp):
    for name in theme.THEMES:
        theme.switch(qapp, name)
        toon = name == "toon"
        assert (theme.ink() is not None) is toon
        assert (theme.outline().style() != Qt.NoPen) is toon
        assert ("background: #" in browser.chip_style("completed")) is toon   # a solid badge


@pytest.mark.parametrize("scheme, light", [(Qt.ColorScheme.Dark, True),
                                           (Qt.ColorScheme.Light, False)])
def test_the_tray_icon_follows_the_desktop(qapp, monkeypatch, scheme, light):
    class Hints:
        def colorScheme(self):   # noqa: N802
            return scheme
    monkeypatch.setattr(QGuiApplication, "styleHints", lambda: Hints())
    assert (theme.desktop_ink().lightness() > 128) is light


def test_the_picker_changes_open_windows_and_is_remembered(qtbot, qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "state", lambda: "not installed")
    data = config.load_raw(tmp_path / "missing.toml")
    data["paths"] = {"combat_log_dir": str(tmp_path), "output_dir": str(tmp_path / "out")}
    config.save(data)
    plain = qapp.palette().color(QPalette.Window)
    theme.apply(qapp)
    assert theme.current() == theme.DEFAULT                      # nothing picked yet
    clips, w = browser.ClipBrowser(), settings.SettingsWindow()
    for window in (clips, w):
        qtbot.addWidget(window)
        window.show()
    assert w.theme_buttons[theme.DEFAULT].isChecked()
    assert clips.palette().color(QPalette.Window) == QColor(theme._LOOKS[theme.DEFAULT].panel)
    ours = clips.trash_button.icon().cacheKey()

    w.theme_buttons["blue"].click()
    assert clips.palette().color(QPalette.Window) == QColor(theme._LOOKS["blue"].panel)
    w.theme_buttons[theme.DESKTOP].click()
    assert theme.current() == theme.DESKTOP and not qapp.styleSheet()
    assert clips.palette().color(QPalette.Window) == plain        # the desktop's own again
    assert clips.trash_button.icon().cacheKey() != ours
    assert not w.changed(w.collect())                              # nothing for Save to write
    for window in (clips, w):
        window.grab()   # paints it
    theme.switch(qapp, theme.DEFAULT)
    theme.apply(qapp)                                              # the next start
    assert theme.current() == theme.DESKTOP

    w.theme_buttons[theme.DEFAULT].click()
    assert clips.palette().color(QPalette.Window) == QColor(theme._LOOKS[theme.DEFAULT].panel)
    theme.SETTINGS_FILE.write_text("[General]\ntheme=gone\n")      # a theme it doesn't have
    theme.apply(qapp)
    assert theme.current() == theme.DEFAULT
    config.CONFIG_FILE.unlink()
