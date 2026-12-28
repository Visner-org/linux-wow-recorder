"""Smoke tests for the clip browser and the settings window, offscreen (tests/conftest.py).

They need the gui extra and the gui-test group: uv run --extra gui --group gui-test pytest
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pytestqt")
pytest.importorskip("PySide6.QtMultimedia")

from PySide6.QtCore import QFile, QPoint, Qt  # noqa: E402
from PySide6.QtMultimedia import QMediaPlayer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from linux_wow_recorder import addon, config, service, wildstar  # noqa: E402
from linux_wow_recorder.clips import read_sidecar, write_sidecar  # noqa: E402
from linux_wow_recorder.gui import browser, model, settings, tellus, theme  # noqa: E402

RUN_START = 1_800_000_000.0


@pytest.fixture
def no_config(monkeypatch):
    """No config file yet (the first run), and no systemd: the service isn't installed."""
    config.CONFIG_FILE.unlink(missing_ok=True)
    monkeypatch.setattr(service, "state", lambda: "not installed")
    yield
    config.CONFIG_FILE.unlink(missing_ok=True)


@pytest.fixture
def cfg(tmp_path, no_config):
    data = config.load_raw(tmp_path / "missing.toml")
    data["paths"] = {"combat_log_dir": str(tmp_path / "logs"), "output_dir": str(tmp_path / "out")}
    (tmp_path / "logs").mkdir()
    config.save(data)
    return config.load()


def make_clip(cfg, name, **details):
    cfg.clips_dir.mkdir(parents=True, exist_ok=True)
    clip = cfg.clips_dir / name
    clip.write_bytes(b"not really a video")
    write_sidecar(clip, {"version": 1, "run_start": RUN_START, "run_length": "8m00s",
                         "clip_length": 500.0, "run_offset": 30.0, "keep": False, **details})
    return clip


def test_clip_browser_lists_filters_and_shows_details(qtbot, cfg):
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara, City of Echoes", level=10, label="+10 Abandoned",
              result="abandoned", deaths_total=1, bosses_killed=1,
              encounters=[{"name": "Avanoxx", "start": 60.0, "end": 120.0, "killed": True}],
              deaths=[{"name": "Tank-Realm-US", "at": 90.0}],
              lusts=[{"name": "Bloodlust", "caster": "Shammy-Realm-US", "at": 61.0}])
    make_clip(cfg, "b.mp4", dungeon="The Stonevault", level=12, label="+12 Completed",
              result="completed", run_start=RUN_START + 3600)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)

    assert w.tree.topLevelItemCount() == 2 and w.cards.count() == 2
    assert w.current.dungeon == "The Stonevault"   # the newest is picked
    assert (w.title.text(), w.result_chip.text()) == ("The Stonevault +12", "Completed")

    assert w.filter_button.text() == "Showing: All"
    w.filter_button.click()
    assert w.filter_button.text() == "Showing: Completed" and w.cards.count() == 1
    w.filter_button.click()
    assert w.filter_button.text() == "Showing: Abandoned"
    assert w.tree.topLevelItemCount() == 1 and w.cards.count() == 1
    assert (w.title.text(), w.result_chip.text()) == ("Ara-Kara, City of Echoes +10", "Abandoned")
    assert w.tree.topLevelItem(0).text(3) == "Abandoned"
    # The pull holds what happened during it; the run's start is on its own.
    top = [w.events.topLevelItem(i) for i in range(w.events.topLevelItemCount())]
    assert [(i.text(0), i.text(1), i.text(2)) for i in top] == [
        ("0:30", "Run starts", ""), ("1:00", "Avanoxx", "killed in 1:00 · 1 death")]
    assert [top[1].child(i).text(1) for i in range(top[1].childCount())] == [
        "Bloodlust (Shammy)", "Tank died", "Killed"]
    assert top[1].isExpanded()                     # a pull with a death is opened
    assert [(s.kind, s.start, s.end) for s in w.timeline.bosses] == [("kill", 60.0, 120.0)]
    assert len(w.timeline.markers) == 5

    # Clicking an event plays from a few seconds before it.
    w.seek_to_event(top[1].child(1))
    assert w.timeline.position == 84.0   # a death: a few more
    w.seek_to_event(top[1].child(0))
    assert w.timeline.position == 58.0   # the lust at 61

    # A bigger window grows the video, not the list.
    w.show()
    left = w.left.width()
    w.resize(w.width() + 600, w.height())
    QApplication.processEvents()
    assert w.left.width() == left

    # Cards or table: one button that switches, remembered.
    assert w.view_button.text() == "Table"
    shown = w.current
    w.view_button.click()
    assert w.list_stack.currentWidget() is w.tree and w.view_button.text() == "Cards"
    assert w.current is not None and w.current.path == shown.path   # the clip stays loaded
    assert browser.ClipBrowser().list_stack.currentWidget().__class__.__name__ == "QTreeWidget"
    w.view_button.click()
    assert w.list_stack.currentWidget() is w.cards

    # The bar under the timeline makes the video bigger, remembered.
    w.player_split.moveSplitter(w.player_split.sizes()[0] + 100, 1)
    big = w.player_split.sizes()
    w.player_split.splitterMoved.emit(big[0], 1)
    again = browser.ClipBrowser()
    again.resize(w.size())
    again.show()
    QApplication.processEvents()
    assert again.player_split.sizes() == big

    w.search.setText("stone")
    assert w.tree.topLevelItemCount() == 0
    assert w.title.text() == "No clips match"



def test_upload_to_youtube_copies_a_description_and_opens_the_page(qtbot, cfg, monkeypatch):
    from PySide6.QtGui import QDesktopServices, QGuiApplication
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", level=2, result="completed", label="+2 Completed")
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    opened, shown, told = [], [], []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    monkeypatch.setattr(w, "show_in_folder", lambda: shown.append(w.current.path))
    monkeypatch.setattr(QMessageBox, "information", lambda *a: told.append(a[2]))
    assert w.youtube_button.isVisibleTo(w)
    w.upload_to_youtube()
    assert QGuiApplication.clipboard().text().startswith("Ara-Kara +2 Completed, 8m00s, ")
    assert opened == [model.YOUTUBE_UPLOAD_URL] and shown == [w.current.path]
    assert told and "paste" in told[0]


def test_clip_browser_picks_up_the_first_clip(qtbot, cfg):
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.show()                            # a closed window waits until it's opened again
    assert w.tree.topLevelItemCount() == 0
    assert w.watcher.directories() == [str(cfg.output_dir.parent)]   # no output folder yet
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed", label="+2 Completed")
    qtbot.waitUntil(lambda: w.tree.topLevelItemCount() == 1, timeout=10_000)


def test_delete_moves_to_the_trash_and_asks_before_deleting_for_good(qtbot, cfg, monkeypatch,
                                                                    tmp_path):
    clip = make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed", label="+2 Completed")
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    asked = []

    def answer(parent, title, text, buttons=None, default=None):
        asked.append(default)
        return QMessageBox.Yes
    monkeypatch.setattr(QMessageBox, "question", answer)

    trash, trashed = tmp_path / "trash", []
    trash.mkdir()

    def to_trash(path):
        trashed.append(path)
        Path(path).rename(trash / Path(path).name)
        return True
    monkeypatch.setattr(QFile, "moveToTrash", to_trash)
    clip.with_suffix(".jpg").write_bytes(b"x")   # its picture goes too
    w.delete()
    assert trashed == [str(clip), str(clip.with_suffix(".json")), str(clip.with_suffix(".jpg"))]
    assert not clip.exists() and (trash / clip.name).exists()
    assert asked == [QMessageBox.No]    # No is the default

    clip = make_clip(cfg, "b.mp4", dungeon="Ara-Kara", result="completed", label="+2 Completed")
    w.reload()
    monkeypatch.setattr(QFile, "moveToTrash", lambda path: False)   # no trash for this folder
    w.delete()
    assert len(asked) == 3              # asked again before deleting for good
    assert not clip.exists() and not clip.with_suffix(".json").exists()


def test_shift_and_ctrl_pick_several_clips_to_trash_at_once(qtbot, cfg, monkeypatch):
    clips = [make_clip(cfg, f"{n}.mp4", dungeon="Ara-Kara", result="completed",
                       label="+2 Completed", run_start=RUN_START + i * 3600)
             for i, n in enumerate("abc")]
    monkeypatch.setattr(browser.ClipBrowser, "next_thumbnail", lambda self: None)   # shown: no ffmpeg
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.show()
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    trashed = []
    monkeypatch.setattr(QFile, "moveToTrash", lambda path: trashed.append(path) or Path(path).unlink() or True)

    # Newest first: c, b, a. Click c, then Ctrl+click a.
    def card(row):
        return w.cards.visualItemRect(w.cards.item(row)).center()
    qtbot.mouseClick(w.cards.viewport(), Qt.LeftButton, pos=card(0))
    qtbot.mouseClick(w.cards.viewport(), Qt.LeftButton, Qt.ControlModifier, pos=card(2))
    assert [c.path for c in w.selected_clips()] == [clips[2], clips[0]]
    assert "2 selected" in w.count.text()
    assert w.current.path == clips[0]    # the last one clicked is shown

    w.delete()
    assert len(asked) == 1 and asked[0].startswith("Move 2 clips to the trash?")
    assert not clips[0].exists() and not clips[2].exists() and clips[1].exists()
    assert w.cards.count() == 1


@pytest.fixture
def fake_recorder(tmp_path, monkeypatch):
    """A recorder command that lists capture options after a moment, like the real one."""
    script = tmp_path / "fake-recorder"
    script.write_text("#!/bin/sh\nsleep 0.3\nprintf 'portal\\nDP-1|2560x1440\\nHDMI-A-1|1920x1080\\n'\n")
    script.chmod(0o755)
    monkeypatch.setattr(settings, "find_recorder_command", lambda: str(script))
    return script


def test_settings_window_first_run(qtbot, no_config, fake_recorder, tmp_path):
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert w.first_run
    assert w.command.text() == str(fake_recorder)

    # The capture list starts with the defaults and fills in once the recorder answers.
    assert [w.capture.itemData(i) for i in range(w.capture.count())] == ["portal", "screen"]
    qtbot.waitUntil(lambda: w.capture.count() == 4, timeout=5000)
    assert w.capture_value() == "portal"

    # Folder hints wait for a pause in typing.
    logs = tmp_path / "Logs"
    logs.mkdir()
    (logs / "WoWCombatLog-100826_190000.txt").write_text("x")
    # A first run is a wizard. Which game it's for comes first, and nothing is picked.
    assert w.wizard and w.stack.currentIndex() == 0 and not w.next_button.isEnabled()
    assert [b.text().partition("\n")[0] for b in w.game_buttons.values()] == [
        "World of Warcraft", "WildStar", "Both"]
    assert not any(b.isChecked() for b in w.game_buttons.values())
    w.game_buttons[config.WOW].click()
    w.next_button.click()
    # Then Next waits for both folders.
    assert "Needed" in w.log_hint.text() and w.stack.currentIndex() == 1
    w.next_button.click()
    assert w.stack.currentIndex() == 1 and w.insist

    w.log_dir.setText(str(logs))
    assert "Needed" in w.log_hint.text()   # not updated yet: checks wait for a pause in typing
    qtbot.waitUntil(lambda: "Newest: WoWCombatLog-" in w.log_hint.text(), timeout=2000)

    w.out_dir.setText(str(tmp_path / "out"))
    qtbot.waitUntil(lambda: "Will be created" in w.out_hint.text(), timeout=2000)
    w.next_button.click()
    assert w.stack.currentIndex() == 2
    data = w.collect()
    assert data["paths"] == {"combat_log_dir": str(logs), "output_dir": str(tmp_path / "out")}
    assert w.write()
    assert config.load().output_dir == tmp_path / "out"


def test_settings_installs_the_wow_addon(qtbot, cfg, fake_recorder, tmp_path, monkeypatch):
    answers = [QMessageBox.No, QMessageBox.Yes]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answers.pop(0))
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert w.addon_hint.text().startswith("Set the combat log folder first") and not w.addon_button.isEnabled()
    logs = tmp_path / "_retail_" / "Logs"
    logs.mkdir(parents=True)
    (logs.parent / "WTF").mkdir()
    w.log_dir.setText(str(logs))
    assert w.addon_button.isEnabled() and w.addon_button.text() == "Install"
    w.addon_button.click()   # asked first: No
    assert not (logs.parent / "Interface").exists()
    w.addon_button.click()
    assert (logs.parent / "Interface" / "AddOns" / addon.NAME / f"{addon.NAME}.toc").is_file()
    assert w.addon_hint.text().startswith("Installed") and not w.addon_button.isEnabled()
    w.addon_remove.click()
    assert not (logs.parent / "Interface" / "AddOns" / addon.NAME).exists()
    assert w.addon_hint.text() == "Not installed." and not w.addon_remove.isEnabled()


def test_settings_shows_the_combat_logs_and_clears_old_ones_to_the_trash(qtbot, cfg, fake_recorder,
                                                                          tmp_path, monkeypatch):
    logs = tmp_path / "_retail_" / "Logs"
    logs.mkdir(parents=True)
    (logs / "WoWCombatLog-102526_200000.txt").write_bytes(b"x" * 2_000_000)
    (logs / "WoWCombatLog-102626_120000.txt").write_bytes(b"x" * 500_000)
    old = (logs / "WoWCombatLog-102526_200000.txt")
    os.utime(old, (1, 1))
    trashed, answers = [], [QMessageBox.No, QMessageBox.Yes]
    monkeypatch.setattr(settings.QFile, "moveToTrash", lambda f: trashed.append(Path(f)) or True)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: answers.pop(0))
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    w.log_dir.setText(str(logs))
    assert w.logs_size.text() == "2 logs, 2 MB on disk."
    w.clear_logs_button.click()   # asked first: No
    assert trashed == []
    w.clear_logs_button.click()   # the one just written stays: WoW may have it open
    assert trashed == [old]


def test_settings_window_keeps_a_capture_chosen_before_the_list_arrives(qtbot, cfg, fake_recorder):
    data = config.load_raw()
    data["recorder"]["command"] = str(fake_recorder)
    data["recorder"]["capture"] = "HDMI-A-1"
    config.save(data)
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert w.capture_value() == "HDMI-A-1"   # not listed yet: added as typed
    qtbot.waitUntil(lambda: w.capture.count() == 4, timeout=5000)
    assert w.capture_value() == "HDMI-A-1"
    assert w.capture.currentText().startswith("Monitor HDMI-A-1")


def test_saving_restarts_the_service_only_when_the_config_changed(qtbot, cfg, fake_recorder,
                                                                  monkeypatch):
    monkeypatch.setattr(service, "state", lambda: "active")
    installed = []
    monkeypatch.setattr(service, "install",   # records restarts only
                        lambda at_login=True, restart=True: restart and installed.append(at_login))
    monkeypatch.setattr(settings.desktop, "install_autostart", lambda: None)
    monkeypatch.setattr(settings.desktop, "remove_autostart", lambda: None)
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert not w.wizard and w.sidebar.count() == 9
    qtbot.waitUntil(lambda: w.save_button.text() == "Save", timeout=3000)

    w.tray_at_login.toggle()                  # not in the config file: no restart
    qtbot.waitUntil(lambda: not w.check_timer.isActive(), timeout=2000)
    assert w.save_button.text() == "Save"

    w.pad_after.setValue(w.pad_after.value() + 5)
    qtbot.waitUntil(lambda: w.save_button.text() == "Save and restart service", timeout=2000)
    w.pad_after.setValue(w.pad_after.value() - 5)   # back as it was
    qtbot.waitUntil(lambda: w.save_button.text() == "Save", timeout=2000)

    w.other_folders.addItem(str(cfg.output_dir))   # read by the desktop app only
    qtbot.waitUntil(lambda: not w.check_timer.isActive(), timeout=2000)
    assert w.save_button.text() == "Save"

    w.save()
    assert installed == []
    assert config.load().other_clip_dirs == [cfg.output_dir]   # saved all the same


def test_saving_after_the_test_recording_still_restarts_the_service(qtbot, cfg, fake_recorder,
                                                                     monkeypatch):
    monkeypatch.setattr(service, "state", lambda: "active")
    restarts = []
    monkeypatch.setattr(service, "install",
                        lambda at_login=True, restart=True: restarts.append(restart))
    monkeypatch.setattr(settings.desktop, "install_autostart", lambda: None)
    monkeypatch.setattr(settings.desktop, "remove_autostart", lambda: None)
    started = []
    monkeypatch.setattr(settings.QProcess, "start", lambda self, *a: started.append(a))
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    w.pad_after.setValue(w.pad_after.value() + 5)
    w.test_recorder()                                   # saves the file; the service runs on
    assert started and config.load().pad_after == w.pad_after.value()
    w.test_process = None
    assert w.needs_restart()                            # the service hasn't read it yet
    w.update_buttons()
    assert w.save_button.text() == "Save and restart service"
    w.save()
    assert restarts == [True]


def test_settings_opens_on_a_config_with_values_it_cant_read(qtbot, cfg, fake_recorder,
                                                            monkeypatch):
    data = config.load_raw()
    data["recorder"]["fps"] = "sixty"                   # as a hand edit could leave it
    config.CONFIG_FILE.write_text(config.render(data))
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert len(warned) == 1 and "defaults" in warned[0]
    assert w.collect()["recorder"]["fps"] == config.DEFAULTS["recorder"]["fps"]
    assert w.needs_restart()                            # saving puts the good value in the file


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_drawing_on_a_clip_in_another_folder_is_saved_in_clips(qtbot, cfg, tmp_path):
    moved = tmp_path / "server"
    moved.mkdir()
    made = make_clip(cfg, "a.mp4", dungeon="Ara-Kara", level=2, result="completed",
                     label="+2 Completed", clip_length=2.0)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:size=320x180:rate=10",
                    "-t", "2", "-pix_fmt", "yuv420p", "-f", "mp4", str(made)], check=True)
    clip = made.rename(moved / "a.mp4")                 # moved, its .json left in clips/
    data = config.load_raw()
    data["clips"]["other_folders"] = [str(moved)]
    config.save(data)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.resize(1200, 800)
    w.show()
    assert w.current.elsewhere
    w.draw_button.click()
    qtbot.waitUntil(lambda: w.video_stack.currentWidget() is w.draw_page, timeout=60_000)
    canvas = w.draw_page.canvas
    pic = canvas.picture()
    a = QPoint(int(pic.x() + pic.width() / 4), int(pic.y() + pic.height() / 2))
    b = QPoint(int(pic.x() + pic.width() * 3 / 4), int(pic.y() + pic.height() / 2))
    qtbot.mousePress(canvas, Qt.LeftButton, pos=a)
    qtbot.mouseMove(canvas, b)
    qtbot.mouseRelease(canvas, Qt.LeftButton, pos=b)
    assert canvas.marks
    w.escape()
    assert [p.name for p in cfg.clips_dir.glob("*.png")] == [f"{clip.stem} 0m01s.png"]
    assert list(moved.iterdir()) == [clip]              # nothing written there


def test_switching_to_a_picked_window_asks_again(qtbot, cfg, fake_recorder, monkeypatch):
    data = config.load_raw()
    data["recorder"]["capture"] = "DP-2"
    config.save(data)
    monkeypatch.setattr(service, "state", lambda: "active")
    monkeypatch.setattr(service, "install", lambda at_login=True, restart=True: None)
    monkeypatch.setattr(settings.desktop, "install_autostart", lambda: None)
    monkeypatch.setattr(settings.desktop, "remove_autostart", lambda: None)
    forgotten = []
    monkeypatch.setattr(settings.recorder, "forget_pick", lambda: forgotten.append(1))
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    w.save()                                   # still a monitor: the old pick stays
    assert forgotten == []
    w.capture.setCurrentIndex(w.capture.findData("portal"))
    w.save()
    assert forgotten == [1] and config.load().capture == "portal"


def test_a_problem_marks_its_page(qtbot, cfg, fake_recorder):
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    w.command.setText("no-such-recorder")
    qtbot.waitUntil(lambda: w.sidebar.item(6).text().endswith("⚠"), timeout=2000)
    assert "isn't installed" in w.checks["recorder_command"].text()


def test_the_live_preview_waits_while_the_window_isnt_looked_at(qtbot, cfg, monkeypatch):
    from PySide6.QtGui import QPixmap
    from linux_wow_recorder import state
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    monkeypatch.setattr(state, "read", lambda path=None: {
        "state": state.RECORDING, "recording_file": str(cfg.output_dir / "now.mkv")})
    decoded = []
    monkeypatch.setattr(browser.live, "preview_input", lambda path: decoded.append(path))
    w.live_pixmap = QPixmap(64, 36)
    w.live_pixmap.fill()

    monkeypatch.setattr(w, "preview_paused", lambda: True)    # minimized, or in the background
    w.update_live()
    assert w.live_box.isVisibleTo(w) and decoded == []
    assert w.live_shown_paused and "Click this window" in w.live_caption.text()

    monkeypatch.setattr(w, "preview_paused", lambda: False)   # looked at again
    w.update_live()
    assert decoded and not w.live_shown_paused


def test_a_recording_that_starts_in_the_background_gets_its_room_and_first_frame(qtbot, cfg, monkeypatch):
    from linux_wow_recorder import state
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    monkeypatch.setattr(state, "read", lambda path=None: {
        "state": state.RECORDING, "recording_file": str(cfg.output_dir / "now.mkv")})
    decoded = []
    monkeypatch.setattr(browser.live, "preview_input", lambda path: decoded.append(path))
    monkeypatch.setattr(w, "preview_paused", lambda: True)    # another window has focus

    w.update_live()
    assert decoded   # no frame yet: the first is decoded anyway, so the page is laid out now
    width = max(160, w.live_box.parentWidget().contentsRect().width() - 40)
    assert w.live_image.minimumHeight() == width * 9 // 16


def test_window_titles_show_the_version(qtbot, cfg, fake_recorder):
    from linux_wow_recorder import __version__
    w = settings.SettingsWindow()
    b = browser.ClipBrowser(service_state=lambda: "active")
    qtbot.addWidget(w)
    qtbot.addWidget(b)
    assert __version__ in w.windowTitle() and __version__ in b.windowTitle()


def test_settings_has_an_about_page_with_the_license(qtbot, cfg, fake_recorder):
    from PySide6.QtWidgets import QLabel, QPlainTextEdit

    from linux_wow_recorder import __version__
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert w.sidebar.item(w.sidebar.count() - 1).text() == "About"
    page = w.stack.widget(w.stack.count() - 1)
    assert any(f"Version {__version__}" == label.text() for label in page.findChildren(QLabel))
    license_box = page.findChild(QPlainTextEdit, "license")
    assert license_box is not None and "GNU GENERAL PUBLIC LICENSE" in license_box.toPlainText()


def test_full_sessions_list_the_recordings(qtbot, cfg):
    make_clip(cfg, "a.mp4", dungeon="The Stonevault", level=12, label="+12 Completed",
              result="completed")
    cfg.processed_dir.mkdir(parents=True)
    rec = cfg.processed_dir / "2026-10-12_16-39-07.mkv"
    rec.write_bytes(b"x" * 1_100_000)
    write_sidecar(rec, {"recording_start": RUN_START - 600, "length": 7200.0, "keep": False,
                        "runs": [{"dungeon": "The Stonevault", "label": "+12 Completed",
                                  "run_offset": 600.0, "run_length": "8m00s", "deaths_total": 0,
                                  "encounters": [{"name": "E.D.N.A.", "start": 700.0,
                                                  "end": 760.0, "killed": True}]}]})
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    assert w.mode == "keys" and w.current.path.name == "a.mp4"
    assert w.filter_button.text() == "Showing: All"

    w.mode_buttons["sessions"].click()
    assert w.current.path == rec and w.cards.count() == 1
    assert (w.title.text(), w.result_chip.text()) == ("The Stonevault", "1 run")
    assert w.filter_button.isHidden()
    run = w.events.topLevelItem(0)
    assert run.text(1) == "The Stonevault +12 Completed" and run.isExpanded()
    assert run.child(0).text(1) == "E.D.N.A."
    assert w.tree.headerItem().text(1) == "Dungeons"
    assert browser.ClipBrowser().mode == "sessions"   # remembered

    w.mode_buttons["keys"].click()
    assert w.current.path.name == "a.mp4"


def test_a_session_not_cut_yet_gets_no_copy_beside_it(qtbot, cfg):
    # A copy in sessions/ would be cut as a recording of its own.
    cfg.sessions_dir.mkdir(parents=True)
    (cfg.sessions_dir / "2026-10-12_16-39-07.mkv").write_bytes(b"x" * 1_100_000)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.mode_buttons["sessions"].click()
    assert w.current.result == "uncut"
    assert not w.hide_chat_button.isVisibleTo(w) and not w.keep_button.isVisibleTo(w)
    w.mode_buttons["keys"].click()   # remembered


def test_a_clip_moved_to_another_folder(qtbot, cfg, tmp_path):
    name = "2026-10-12 14-14 Temple of Sethraliss +10 Completed (27m46s)"
    clip = make_clip(cfg, name + ".mp4", dungeon="Temple of Sethraliss", level=10,
                     label="+10 Completed", result="completed", deaths_total=2)
    moved = tmp_path / "server"
    moved.mkdir()
    clip.rename(moved / (name.replace(" ", "-") + ".mp4"))   # moved, its .json left in clips/
    data = config.load_raw()
    data["clips"]["other_folders"] = [str(moved)]
    config.save(data)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    assert w.current.elsewhere and w.current.deaths == 2
    assert w.title.text() == "Temple of Sethraliss +10"
    assert f"in {moved}" in w.facts.text()
    assert w.keep_button.isHidden() and w.hook_button.isHidden()


def test_deleting_a_clip_in_a_read_only_folder_says_why_instead(qtbot, cfg, tmp_path, monkeypatch):
    moved = tmp_path / "read-only"
    moved.mkdir()
    clip = moved / "2026-10-12-16-39-Voidscar-Arena-+10-Abandoned-(13m21s).mp4"
    clip.write_bytes(b"x")
    data = config.load_raw()
    data["clips"]["other_folders"] = [str(moved)]
    config.save(data)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    assert w.current.path == clip
    told, asked = [], []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(browser.os, "access", lambda path, mode: Path(path) != moved)
    w.delete()
    assert asked == [] and len(told) == 1 and "read only" in told[0]
    assert clip.exists()


def test_settings_remembers_the_monitor_to_switch_to(qtbot, cfg, fake_recorder):
    data = config.load_raw()
    data["recorder"]["command"] = str(fake_recorder)
    data["recorder"]["monitor"] = "HDMI-A-1"
    config.save(data)
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    qtbot.waitUntil(lambda: w.capture.count() == 4, timeout=5000)
    assert w.capture_value() == "portal" and w.monitor_field.isVisibleTo(w)
    assert [w.monitor.itemData(i) for i in range(w.monitor.count())] == ["", "DP-1", "HDMI-A-1"]
    assert w.collect()["recorder"]["monitor"] == "HDMI-A-1"
    w.monitor.setCurrentIndex(w.monitor.findData("DP-1"))
    assert w.collect()["recorder"]["monitor"] == "DP-1"
    w.capture.setCurrentIndex(w.capture.findData("DP-1"))   # a monitor itself: nothing to switch to
    assert not w.monitor_field.isVisibleTo(w)


def test_the_preview_says_when_the_screen_share_dialog_is_waiting(qtbot, cfg, monkeypatch):
    from linux_wow_recorder import state
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    status = {"state": state.NOT_RECORDING, "session_start": 1.0, "picking": True,
              "capture": "portal", "problem": "Pick WoW's window <here>."}
    monkeypatch.setattr(state, "read", lambda path=None: status)
    asked = []
    monkeypatch.setattr(state, "request_monitor", lambda monitor: asked.append(monitor))
    w.update_live()
    assert w.live_box.isVisibleTo(w) and w.live_box.title() == "Not recording"
    assert "Pick WoW's window &lt;here&gt;." in w.live_image.text()
    assert w.live_switch.isVisibleTo(w) and w.live_switch.text() == "Record monitor instead"
    w.live_switch.click()
    assert asked == [True]
    status.update(state=state.RECORDING, picking=False, problem=None, monitor_switch=True,
                  capture="DP-1", recording_file=str(cfg.output_dir / "now.mkv"))
    monkeypatch.setattr(browser.live, "preview_input", lambda path: None)
    w.update_live()
    assert w.live_box.title() == "Recording now" and "Pick" not in w.live_image.text()
    assert w.live_switch.text() == "Record the window again"
    assert not w.live_repick.isVisibleTo(w)   # recording a monitor
    status.update(monitor_switch=False, capture="portal")
    w.update_live()
    assert w.live_repick.isVisibleTo(w)
    repicks = []
    monkeypatch.setattr(state, "request_repick", lambda: repicks.append(1))
    w.live_repick.click()
    assert repicks == [1]
    status.update(state=state.WAITING, session_start=None, recording_file=None)
    w.update_live()
    assert not w.live_box.isVisibleTo(w)


def test_a_clip_shows_the_poster_until_it_plays(qtbot, cfg):
    from PySide6.QtMultimedia import QMediaPlayer
    clip = make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed", label="+2 Completed")
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    qtbot.waitUntil(lambda: w.tree.topLevelItemCount() == 1, timeout=10_000)
    w.select(str(clip))
    assert w.video_stack.currentWidget() is w.poster
    w.on_state(QMediaPlayer.PlayingState)
    assert w.video_stack.currentWidget() is w.video


def test_settings_raid_clips_choice(qtbot, cfg, fake_recorder):
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert w.collect()["clips"]["raids"] == "all"
    w.raids.setCurrentIndex(w.raids.findData("kills"))
    assert w.collect()["clips"]["raids"] == "kills"


def test_raid_pulls_have_their_own_view(qtbot, cfg):
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed", label="+2 Completed")
    make_clip(cfg, "b.mp4", dungeon="Vexie and the Geargrinders", result="wipe", label="LFR Wipe",
              kind="raid", raid="Liberation of Undermine", difficulty="LFR", pull=3)
    make_clip(cfg, "c.mp4", dungeon="Vexie and the Geargrinders", result="kill", label="LFR Kill",
              kind="raid", raid="Liberation of Undermine", difficulty="LFR", pull=4)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.set_mode(model.KEYS)
    qtbot.waitUntil(lambda: w.tree.topLevelItemCount() == 1, timeout=10_000)
    assert w.tree.topLevelItem(0).text(1) == "Ara-Kara"
    w.set_mode(model.RAIDS)
    assert w.tree.topLevelItemCount() == 2
    assert w.tree.headerItem().text(1) == "Boss" and w.count.text() == "2 of 2 clips"
    assert w.filter_button.text() == "Showing: All"
    rows = {w.tree.topLevelItem(i).text(2): w.tree.topLevelItem(i).text(3) for i in range(2)}
    assert rows == {"#3": "LFR Wipe", "#4": "LFR Kill"}
    w.filter_button.click()
    assert w.filter_button.text() == "Showing: Kills"
    assert w.tree.topLevelItemCount() == 1
    w.search.setText("undermine")             # the raid's name finds its bosses
    assert w.tree.topLevelItemCount() == 1
    w.select(str(cfg.clips_dir / "c.mp4"))
    assert w.title.text() == "Vexie and the Geargrinders, pull 4"
    assert "Liberation of Undermine" in w.facts.text()
    w.set_mode(model.KEYS)                   # the dungeon filters come back
    assert w.filter_button.text() == "Showing: All"   # Kills isn't a dungeon filter


def test_setup_asks_about_update_checks(qtbot, no_config, fake_recorder):
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert w.first_run and w.check_updates.isChecked()   # shown ticked: a choice made at setup
    assert w.collect()["updates"]["check"] is True
    w.check_updates.setChecked(False)
    assert w.collect()["updates"]["check"] is False


def test_an_existing_config_keeps_update_checks_off(qtbot, cfg, fake_recorder):
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert not w.check_updates.isChecked()   # never asked before: stays off
    assert not w.service_changed({**w.collect(), "updates": {"check": True}})   # no restart


def test_check_now_says_what_github_has(qtbot, cfg, fake_recorder, monkeypatch):
    from linux_wow_recorder import updates

    class Check:
        def __init__(self):
            self.done, self.version = True, "99.0.0"
    monkeypatch.setattr(updates, "Check", Check)
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    w.check_now.click()
    qtbot.waitUntil(lambda: "99.0.0" in w.update_result.text(), timeout=3000)
    assert w.check_now.isEnabled()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_hide_chat_makes_a_copy_with_a_black_box(qtbot, cfg, monkeypatch):
    from linux_wow_recorder.gui import hidechat as hidechat_gui
    clip = make_clip(cfg, "a.mp4", dungeon="Ara-Kara", level=2, result="completed",
                     label="+2 Completed", clip_length=2.0, thumbnail="a.jpg", keep=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=white:size=320x180:rate=10",
                    "-t", "2", "-pix_fmt", "yuv420p", "-f", "mp4", str(clip)], check=True)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    shown = []

    def pick(dialog):
        shown.append(dialog.picker.frame.width())
        dialog.picker.box = (0.0, 0.5, 0.5, 0.5)
        return hidechat_gui.HideChatDialog.Accepted
    monkeypatch.setattr(hidechat_gui.HideChatDialog, "exec", pick)
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: told.append(a[2]))
    assert w.hide_chat_button.isVisibleTo(w)
    w.hide_chat()
    qtbot.waitUntil(lambda: w.frame_process is None and w.chat_job is None and bool(shown),
                    timeout=60_000)
    copy = cfg.clips_dir / "a (chat hidden).mp4"
    assert shown == [320] and copy.exists() and told
    assert not copy.with_name(copy.name + ".part").exists()
    details = read_sidecar(copy)
    assert details["chat_hidden"] and not details["keep"] and "thumbnail" not in details
    assert w.current.path == copy and "chat hidden" in w.facts.text()
    assert w.current.chat_hidden
    assert sorted(w.tree.topLevelItem(i).text(1) for i in range(2)) == ["Ara-Kara", "Ara-Kara (chat hidden)"]
    assert w.settings.value("hide_chat_box") == "0,0.5,0.5,0.5"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_highlight_is_saved_as_a_clip_of_its_own(qtbot, cfg, monkeypatch):
    clip = make_clip(cfg, "a.mp4", dungeon="Ara-Kara", level=2, result="completed",
                     label="+2 Completed", clip_length=10.0, run_offset=0.0, keep=True,
                     encounters=[{"name": "Avanoxx", "start": 3.0, "end": 6.0, "killed": True}],
                     deaths=[{"name": "Tank-Realm-US", "at": 5.0}])
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=10",
                    "-t", "10", "-g", "10", "-pix_fmt", "yuv420p", "-f", "mp4", str(clip)], check=True)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    assert w.highlight_button.isVisibleTo(w) and not w.highlight_bar.isVisibleTo(w)

    # Esc stops, I opens it again at the playhead
    w.start_highlight()
    assert w.highlight_bar.isVisibleTo(w) and w.timeline.marks == (0.0, 10.0)
    w.show()
    QApplication.setActiveWindow(w)   # shortcuts need the window active
    qtbot.keyClick(w, Qt.Key_Escape)
    assert not w.highlight_bar.isVisibleTo(w) and w.timeline.marks is None
    w.cards.setFocus()   # a list with focus doesn't take I for its type-ahead search
    qtbot.keyClick(w.cards, Qt.Key_I)
    assert w.highlight_bar.isVisibleTo(w) and w.timeline.marks == (0.0, 10.0)
    w.timeline.set_length(10.0, w.current.details)   # the player finding the length keeps them
    assert w.timeline.marks == (0.0, 10.0)
    w.clear_marks()
    w.search.setFocus()
    qtbot.keyClick(w.search, Qt.Key_I)   # typed in the search box: a letter, not a mark
    qtbot.keyClick(w.search, Qt.Key_Space)   # and a space, not play
    assert w.search.text() == "i " and w.timeline.marks is None
    w.search.clear()
    w.start_highlight()

    # The boss row's menu entry: from just before the pull to just after the kill
    boss = w.events.topLevelItem(1)
    assert boss.text(1) == "Avanoxx"
    kind, end = boss.data(0, Qt.UserRole + 1)
    w.highlight_event(kind, boss.data(0, Qt.UserRole), end)
    assert w.timeline.marks == (0.0, 10.0) and "0m10s" in w.marks_label.text()
    w.timeline.set_marks((2.0, 7.0))
    w.show_marks()
    w.save_highlight()
    qtbot.waitUntil(lambda: w.highlight_job is None, timeout=60_000)
    out = cfg.clips_dir / "a highlight 0m02s-0m07s.mp4"
    assert out.exists() and not out.with_name(out.name + ".part").exists()
    details = read_sidecar(out)
    assert details["highlight"]["of"] == "a.mp4" and not details["keep"]
    assert details["deaths"] == [{"name": "Tank-Realm-US", "at": 3.0}]
    assert w.current.path == out and w.current.highlight and "highlight 0m05s" in w.facts.text()
    # It flashes until it's clicked, to show where it went
    assert str(out) in w.fresh and w.flash_timer.isActive()
    w.cards.itemPressed.emit(w.cards.currentItem())
    assert not w.fresh
    assert not w.highlight_bar.isVisibleTo(w)
    assert sorted(w.tree.topLevelItem(i).text(1) for i in range(2)) == ["Ara-Kara", "Ara-Kara (highlight)"]


def test_the_highlight_button_follows_settings(qtbot, cfg):
    data = config.load_raw()
    data["clips_window"]["highlights"] = False
    config.save(data)
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed", label="+2 Completed")
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    assert not w.highlight_button.isVisibleTo(w)
    w.start_highlight()
    assert not w.highlight_bar.isVisibleTo(w)


def test_the_chat_box_is_drawn_moved_and_resized(qtbot):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QPixmap
    from linux_wow_recorder.gui.hidechat import BoxPicker
    frame = QPixmap(640, 360)
    picker = BoxPicker(frame, (0.0, 0.0, 0.1, 0.1))
    qtbot.addWidget(picker)
    picker.resize(640, 360)
    qtbot.mousePress(picker, Qt.LeftButton, pos=QPoint(320, 180))   # outside: a new box
    qtbot.mouseMove(picker, QPoint(480, 270))
    qtbot.mouseRelease(picker, Qt.LeftButton, pos=QPoint(480, 270))
    assert picker.box == (0.5, 0.5, 0.25, 0.25)
    qtbot.mousePress(picker, Qt.LeftButton, pos=QPoint(400, 200))   # inside: moved
    qtbot.mouseMove(picker, QPoint(80, 20))
    qtbot.mouseRelease(picker, Qt.LeftButton, pos=QPoint(80, 20))
    assert picker.box == (0.0, 0.0, 0.25, 0.25)
    qtbot.mousePress(picker, Qt.LeftButton, pos=QPoint(160, 90))    # the corner: resized
    qtbot.mouseMove(picker, QPoint(320, 180))
    qtbot.mouseRelease(picker, Qt.LeftButton, pos=QPoint(320, 180))
    assert picker.box == (0.0, 0.0, 0.5, 0.5)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_drawing_on_a_frame_is_copied_and_saved_when_left(qtbot, cfg):
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QGuiApplication
    clip = make_clip(cfg, "a.mp4", dungeon="Ara-Kara", level=2, result="completed",
                     label="+2 Completed", clip_length=2.0)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:size=320x180:rate=10",
                    "-t", "2", "-pix_fmt", "yuv420p", "-f", "mp4", str(clip)], check=True)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.resize(1200, 800)
    w.show()
    assert w.video_stack.currentWidget() is w.poster
    w.draw_button.click()   # nothing played yet: ffmpeg reads the frame
    qtbot.waitUntil(lambda: w.video_stack.currentWidget() is w.draw_page, timeout=60_000)
    canvas = w.draw_page.canvas
    assert canvas.frame.width() == 320 and not w.draw_page.undo_button.isEnabled()
    w.draw_page.tools.buttons()[1].click()   # the arrow
    pic = canvas.picture()
    a = QPoint(int(pic.x() + pic.width() / 4), int(pic.y() + pic.height() / 2))
    b = QPoint(int(pic.x() + pic.width() * 3 / 4), int(pic.y() + pic.height() / 2))
    qtbot.mousePress(canvas, Qt.LeftButton, pos=a)
    qtbot.mouseMove(canvas, b)
    qtbot.mouseRelease(canvas, Qt.LeftButton, pos=b)
    assert [m.tool for m in canvas.marks] == ["arrow"] and w.draw_page.undo_button.isEnabled()
    qtbot.mouseClick(canvas, Qt.LeftButton, pos=a)   # a click with a shape tool draws nothing
    assert len(canvas.marks) == 1
    image = canvas.image()
    assert image.size() == canvas.frame.size()
    assert max(image.pixelColor(160, y).red() for y in range(85, 96)) > 200   # red, on black
    w.draw_page.copy_button.click()
    assert QGuiApplication.clipboard().image().size() == image.size()
    w.escape()                                 # leaving saves it, beside the clip
    assert w.video_stack.currentWidget() is w.poster
    out = cfg.clips_dir / "a 0m01s.png"        # the poster: the picture's moment
    assert out.exists()
    w.draw_button.click()                      # the same moment again: a name of its own
    qtbot.waitUntil(lambda: w.video_stack.currentWidget() is w.draw_page, timeout=60_000)
    assert not canvas.marks                    # a new drawing
    qtbot.mousePress(canvas, Qt.LeftButton, pos=a)
    qtbot.mouseRelease(canvas, Qt.LeftButton, pos=a)   # a dot with the pen
    w.draw_page.tools.buttons()[0].click()
    qtbot.mouseClick(canvas, Qt.LeftButton, pos=a)
    assert canvas.marks
    w.close()
    assert (cfg.clips_dir / "a 0m01s (2).png").exists()
    w.show()
    w.draw_button.click()                      # nothing drawn: nothing saved
    qtbot.waitUntil(lambda: w.video_stack.currentWidget() is w.draw_page, timeout=60_000)
    w.escape()
    assert sorted(p.name for p in cfg.clips_dir.glob("*.png")) == ["a 0m01s (2).png", "a 0m01s.png"]


def test_full_screen_keeps_the_player_and_timeline(qtbot, cfg):
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed", label="+2 Completed")
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.show()
    QApplication.setActiveWindow(w)   # shortcuts need the window active
    w.full_button.click()
    assert w.full_screen and w.isFullScreen()
    assert not w.left.isVisible() and not w.details_panel.isVisible()
    assert w.timeline.isVisible() and w.play_button.isVisible() and w.video_stack.isVisible()
    qtbot.keyClick(w, Qt.Key_Escape)
    assert not w.full_screen and not w.isFullScreen()
    assert w.left.isVisible() and w.details_panel.isVisible()
    w.tree.setFocus()   # the clip table with focus doesn't take F for its type-ahead search
    qtbot.keyClick(w.tree, Qt.Key_F)
    assert w.full_screen
    w.close()
    assert not w.full_screen


def test_dragging_the_timeline_scrubs_paused_and_plays_on_after(qtbot, cfg, monkeypatch):
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    tl = w.timeline
    tl.resize(416, 70)   # 400 px of track: 1 px is 0.25 s of a 100 s clip
    tl.set_clip(100, {})
    playing, sought = [True], []
    monkeypatch.setattr(w.player, "playbackState", lambda: QMediaPlayer.PlayingState
                        if playing[0] else QMediaPlayer.PausedState)
    monkeypatch.setattr(w.player, "pause", lambda: playing.__setitem__(0, False))
    monkeypatch.setattr(w.player, "play", lambda: playing.__setitem__(0, True))
    monkeypatch.setattr(w.player, "setPosition", lambda ms: sought.append(ms))
    y = sum(tl.TRACK) // 2
    qtbot.mousePress(tl, Qt.LeftButton, pos=QPoint(208, y))
    assert not playing[0] and sought == [50_000] and tl.position == 50
    qtbot.mouseMove(tl, QPoint(209, y))   # a twitch is still a click
    qtbot.mouseMove(tl, QPoint(48, y))    # drawn now, sought once 50 s's frame is up
    assert sought == [50_000] and tl.position == 10
    w.scrub_frame(None)
    assert sought == [50_000, 10_000]
    w.on_position(50_000)   # the player catching up doesn't pull the playhead back
    assert tl.position == 10
    qtbot.mouseMove(tl, QPoint(68, y))
    qtbot.mouseMove(tl, QPoint(88, y))    # only the newest waits
    w.scrub_frame(None)
    assert sought == [50_000, 10_000, 20_000]
    qtbot.mouseMove(tl, QPoint(108, y))
    qtbot.mouseRelease(tl, Qt.LeftButton, pos=QPoint(108, y))   # no waiting for the last one
    assert sought[-1] == 25_000 and playing[0]
    playing[0] = False   # paused before: it stays paused
    qtbot.mousePress(tl, Qt.LeftButton, pos=QPoint(108, y))
    qtbot.mouseRelease(tl, Qt.LeftButton, pos=QPoint(108, y))
    assert not playing[0] and sought[-1] == 25_000


def test_dragging_the_casts_scrubs_paused_and_plays_on_after(qtbot, cfg, monkeypatch):
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    strip = w.cast_strip
    strip.resize(336, strip.height())   # 320 px for 16 s: 20 px a second
    monkeypatch.setattr(w, "clip_seconds", lambda: 100.0)
    playing, sought = [True], []
    monkeypatch.setattr(w.player, "playbackState", lambda: QMediaPlayer.PlayingState
                        if playing[0] else QMediaPlayer.PausedState)
    monkeypatch.setattr(w.player, "pause", lambda: playing.__setitem__(0, False))
    monkeypatch.setattr(w.player, "play", lambda: playing.__setitem__(0, True))
    monkeypatch.setattr(w.player, "setPosition", lambda ms: sought.append(ms))
    strip.set_position(50)
    qtbot.mousePress(strip, Qt.LeftButton, pos=QPoint(200, 10))
    assert not playing[0] and sought == []   # grabbed, not sought yet
    qtbot.mouseMove(strip, QPoint(160, 10))   # pulled 2 s of casts to the left: 2 s later
    assert sought == [52_000] and strip.now() == 52
    w.on_position(50_000)   # the player catching up doesn't pull the strip back
    assert strip.now() == 52
    qtbot.mouseMove(strip, QPoint(260, 10))   # and back: drawn now, sought once 52 s is up
    assert strip.now() == 47 and sought == [52_000]
    w.scrub_frame(None)
    assert sought == [52_000, 47_000]
    w.scrub_frame(None)   # a frame with nothing waiting: nothing more
    assert sought == [52_000, 47_000]
    w.scrub_busy.timeout.emit()   # a seek that showed no frame doesn't hold up the next
    qtbot.mouseMove(strip, QPoint(3000, 10))   # not before the start
    qtbot.mouseRelease(strip, Qt.LeftButton, pos=QPoint(3000, 10))
    assert sought[-1] == 0 and playing[0]
    strip.set_position(98)
    qtbot.mousePress(strip, Qt.LeftButton, pos=QPoint(200, 10))
    qtbot.mouseMove(strip, QPoint(0, 10))   # nor past the end
    qtbot.mouseRelease(strip, Qt.LeftButton, pos=QPoint(0, 10))
    assert sought[-1] == 100_000
    playing[0] = False   # a click while paused: it goes there and stays paused
    strip.set_position(50)
    qtbot.mousePress(strip, Qt.LeftButton, pos=QPoint(268, 10))
    qtbot.mouseRelease(strip, Qt.LeftButton, pos=QPoint(268, 10))
    assert sought[-1] == 51_000 and not playing[0]


def test_the_speaker_mutes(qtbot, cfg):
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.mute_button.click()
    assert w.audio.isMuted() and not w.volume.isEnabled()
    w.mute_button.click()
    assert not w.audio.isMuted() and w.volume.isEnabled()


def test_settings_can_hide_parts_of_the_clips_window(qtbot, cfg, fake_recorder, monkeypatch):
    monkeypatch.setattr(service, "state", lambda: "active")
    installed = []
    monkeypatch.setattr(service, "install",   # records restarts only
                        lambda at_login=True, restart=True: restart and installed.append(at_login))
    monkeypatch.setattr(settings.desktop, "install_autostart", lambda: None)
    monkeypatch.setattr(settings.desktop, "remove_autostart", lambda: None)
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed", label="+2 Completed")
    b = browser.ClipBrowser()
    qtbot.addWidget(b)
    b.set_mode(model.SESSIONS)
    assert b.mode_buttons[model.SESSIONS].isVisibleTo(b)

    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    qtbot.waitUntil(lambda: w.save_button.text() == "Save", timeout=3000)
    for key in ("full_sessions", "youtube", "raids", "tales", "moments", "hide_chat"):
        w.window_parts[key].setChecked(False)
    qtbot.waitUntil(lambda: not w.check_timer.isActive(), timeout=2000)
    assert w.save_button.text() == "Save"   # the desktop app's: no restart
    w.save()
    assert installed == []

    b.reload()
    assert b.mode == model.KEYS and b.current is not None   # back to Keystones
    assert not any(btn.isVisibleTo(b) for btn in b.mode_buttons.values())
    assert not b.youtube_button.isVisibleTo(b) and not b.hide_chat_button.isVisibleTo(b)


def test_first_run_starts_nothing_at_login(qtbot, no_config, fake_recorder, monkeypatch):
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert w.wizard
    assert not w.service_at_login.isChecked() and not w.tray_at_login.isChecked()


def test_saving_can_turn_recording_at_login_on_and_off(qtbot, cfg, fake_recorder, monkeypatch):
    monkeypatch.setattr(service, "state", lambda: "active")
    calls = []
    monkeypatch.setattr(service, "install",
                        lambda at_login=True, restart=True: calls.append((at_login, restart)))
    monkeypatch.setattr(service, "at_login", lambda: False)
    monkeypatch.setattr(settings.desktop, "install_autostart", lambda: None)
    monkeypatch.setattr(settings.desktop, "remove_autostart", lambda: None)
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert not w.service_at_login.isChecked()
    w.service_at_login.setChecked(True)
    qtbot.waitUntil(lambda: not w.check_timer.isActive(), timeout=2000)
    assert w.save_button.text() == "Save"   # enabling alone doesn't restart it
    w.save()
    assert calls == [(True, False)]


def test_the_casts_strip_shows_your_casts_and_plays_from_one(qtbot, cfg):
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed", label="+2 Completed",
              run_start=RUN_START + 60, player="Me-R-US", casters=["Me-R-US", "Healer-R-US"],
              casts=[[20.0, 1, 0], [21.5, 2, 0, 1.5], [21.0, 3, 1], [5.0, 31884, 0]],
              spells={"1": "Judgment", "2": "Flash of Light", "3": "Rejuvenation",
                      "31884": "Avenging Wrath"})
    make_clip(cfg, "b.mp4", dungeon="The Stonevault", result="completed", label="+2 Completed")
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.show()
    w.set_mode(model.KEYS)   # an earlier test may have left another view picked
    w.select(str(cfg.clips_dir / "a.mp4"))
    assert w.cast_strip.isVisible() and w.casts_button.isVisible()
    assert [c.name for c in w.cast_strip.casts] == ["Avenging Wrath", "Judgment", "Rejuvenation",
                                                    "Flash of Light"]
    assert w.cast_strip.shown == ["Me-R-US"]   # yours only, at first
    major, you, healer = [a for a in w.casts_menu.actions() if a.isCheckable()]
    assert major.text() == "Major cooldowns only" and not major.isChecked()
    assert you.text() == "Me (you)" and you.isChecked() and not healer.isChecked()
    w.cast_strip.set_position(22.0)   # not seek(): the fake video's player would say 0:00
    w.cast_strip.grab()   # paints it
    rect, cast = w.cast_strip.boxes[0]
    assert cast.name == "Judgment"
    with qtbot.waitSignal(w.cast_strip.seek) as sought:
        qtbot.mouseClick(w.cast_strip, Qt.LeftButton, pos=rect.center().toPoint())
    assert sought.args == [19.0]   # a second before it
    w.casts_button.click()   # hidden, and remembered
    assert not w.cast_strip.isVisible()
    assert browser.ClipBrowser().settings.value("show_casts") == "false"
    w.casts_button.click()
    healer.setChecked(True)   # a lane each, and remembered
    assert w.cast_strip.shown == ["Me-R-US", "Healer-R-US"]
    w.cast_strip.grab()
    assert {c.name for _, c in w.cast_strip.boxes} == {"Avenging Wrath", "Judgment", "Rejuvenation",
                                                       "Flash of Light"}
    assert browser.ClipBrowser().cast_choice() == (True, {"Healer-R-US"})
    you.setChecked(False)
    assert w.cast_strip.shown == ["Healer-R-US"]
    only_you = next(a for a in w.casts_menu.actions() if a.text() == "Only you")
    only_you.trigger()
    assert w.cast_strip.shown == ["Me-R-US"] and w.cast_choice() == (True, set())
    major.setChecked(True)   # only the big ones (none in this clip but Avenging Wrath)
    w.cast_strip.grab()
    assert [c.name for _, c in w.cast_strip.boxes] == ["Avenging Wrath"]
    assert browser.ClipBrowser().settings.value("cast_major_only") == "true"
    major.setChecked(False)
    w.select(str(cfg.clips_dir / "b.mp4"))   # no casts: no strip, no button
    assert not w.cast_strip.isVisible() and not w.casts_button.isVisible()


def test_the_casts_strip_has_an_enemies_lane(qtbot, cfg):
    spam = [[10.0 + i * 0.2, 9, 1] for i in range(model.SPAM_PER_MINUTE + 1)]
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed", label="+2 Completed",
              run_start=RUN_START + 60, player="Me-R-US", casters=["Me-R-US"],
              casts=[[20.0, 1, 0]], spells={"1": "Judgment", "2": "Web Bolt", "9": "Claws"},
              enemies=["Weaver", "Descendant"],
              enemy_casts=[[18.0, 2, 0, 1.0, "kicked", "Me-R-US"], [21.0, 2, 0, 2.0], *spam])
    make_clip(cfg, "b.mp4", dungeon="The Stonevault", result="completed", label="+2 Completed",
              enemies=["Golem"], enemy_casts=[[3.0, 2, 0]], spells={"2": "Smash"})
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.show()
    w.set_mode(model.KEYS)
    w.select(str(cfg.clips_dir / "a.mp4"))
    assert w.cast_strip.isVisible() and w.cast_strip.enemies_on
    two_lanes = w.cast_strip.height()
    strip = w.cast_strip   # you alone keep two rows, over the enemies' two
    assert two_lanes == strip.TOP * 2 + 4 * strip.ROW + 2
    enemies = next(a for a in w.casts_menu.actions() if a.text() == "Enemies")
    assert enemies.isChecked() and w.enemies_menu is not None
    w.cast_strip.set_position(22.0)
    w.cast_strip.grab()
    shown = [(type(c).__name__, c.name) for _, c in w.cast_strip.boxes]
    assert ("CastMark", "Judgment") in shown
    assert sorted(n for k, n in shown if k == "EnemyMark") == ["Web Bolt", "Web Bolt"]   # no spam
    kicked = next(c for _, c in w.cast_strip.boxes if getattr(c, "result", "") == "kicked")
    assert kicked.label == "✕ Web Bolt"
    spam_tick, *mobs = [a for a in w.enemies_menu.actions() if a.isCheckable()]
    assert spam_tick.text() == "Hide spam" and [a.text() for a in mobs] == ["Weaver", "Descendant"]
    spam_tick.setChecked(False)   # the spam shows, and that's remembered
    w.cast_strip.grab()
    assert any(c.name == "Claws" for _, c in w.cast_strip.boxes)
    assert w.enemy_choice() == (True, set(), False, set())
    mobs[0].setChecked(False)   # no Weaver, remembered by name
    w.cast_strip.grab()
    assert not any(c.name == "Web Bolt" for _, c in w.cast_strip.boxes)
    assert browser.ClipBrowser().enemy_choice()[1] == {"Weaver"}
    enemies.setChecked(False)   # the lane goes
    assert w.cast_strip.height() < two_lanes
    w.cast_strip.grab()
    assert not any(isinstance(c, model.EnemyMark) for _, c in w.cast_strip.boxes)
    enemies.setChecked(True)
    w.select(str(cfg.clips_dir / "b.mp4"))   # enemies' casts only: the strip still shows
    assert w.casts_button.isVisible() and w.cast_strip.isVisible()
    w.cast_strip.set_position(3.5)
    w.cast_strip.grab()
    assert [c.name for _, c in w.cast_strip.boxes] == ["Smash"]
    for key in ("cast_enemies", "cast_hidden_mobs", "cast_hide_spam"):
        w.settings.remove(key)


def test_clicking_the_video_plays_and_pauses(qtbot, cfg, monkeypatch):
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed", label="+2 Completed")
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.show()
    w.set_mode(model.KEYS)
    w.select(str(cfg.clips_dir / "a.mp4"))
    toggles = []
    monkeypatch.setattr(w, "toggle_play", lambda: toggles.append(1))
    qtbot.mouseClick(w.poster, Qt.LeftButton)   # before it's played: the poster
    assert toggles == [1]
    qtbot.mouseClick(w.poster, Qt.RightButton)   # not a right click
    assert toggles == [1]
    qtbot.mouseDClick(w.poster, Qt.LeftButton)   # full screen, and playing as it was
    assert w.full_screen and len(toggles) % 2 == 1
    w.toggle_full_screen()


def test_clicks_on_the_playing_video_reach_the_player(qtbot, cfg, monkeypatch):
    """Qt draws a playing video in a window of its own, which gets the clicks."""
    from PySide6.QtTest import QTest
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    video = w.video_window
    assert video is not None and video.metaObject().className() == "QVideoWindow"
    toggles = []
    monkeypatch.setattr(w, "current", object())
    monkeypatch.setattr(w, "toggle_play", lambda: toggles.append(1))
    QTest.mouseClick(video, Qt.LeftButton)
    assert toggles == [1]


def test_the_speed_button_steps_through_the_speeds(qtbot, cfg):
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    assert w.speed_button.text() == "1x"
    seen = []
    for _ in range(5):
        w.speed_button.click()
        seen.append((w.speed_button.text(), w.player.playbackRate(), w.cast_strip.rate))
    assert seen == [("2x", 2.0, 2.0), ("4x", 4.0, 4.0), ("8x", 8.0, 8.0), ("16x", 16.0, 16.0),
                    ("1x", 1.0, 1.0)]


def test_key_rules_in_settings(qtbot, cfg, fake_recorder):
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert w.key_min_level.text() == "Any" and w.key_min_left.currentText() == "Any"
    assert w.key_min_level.minimum() == 1   # "Any"; keys start at +2
    w.key_min_level.setValue(2)
    assert w.key_min_level.text() == "+2"
    w.key_min_left.setCurrentIndex(w.key_min_left.findData(-5))
    assert w.key_min_left.currentText() == "-5 min"
    assert w.key_max_left.count() == 42   # Any, -20 to +20
    c = w.collect()["clips"]
    assert (c["key_min_level"], c["key_min_time_left"], c["key_max_time_left"]) == (2, -5, "")
    w.key_min_level.setValue(1)
    assert w.collect()["clips"]["key_min_level"] == 0


def test_kicks_coming_up_and_what_killed(qtbot, cfg):
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", level=10, result="completed", label="+10 Completed",
              timer=1500.0, time_limit=1800, run_start=RUN_START + 60, player="Me-R-US",
              casters=["Me-R-US"], casts=[[19.0, 1, 0, 0, "stopped"], [20.0, 1, 0]],
              spells={"1": "Judgment", "2": "Web Bolt", "3": "Slam", "7": "Poison"},
              enemies=["Weaver", "Boss"],
              enemy_casts=[[18.0, 2, 0, 1.0, "kicked", "Me-R-US"], [21.0, 2, 0, 2.0],
                           [21.3, 2, 0, 2.0], [24.0, 3, 1, 3.0]],
              dispels=[[30.0, "Me-R-US", 7, "Tank-R-US"]], log_basic=True, log_version=23,
              encounters=[{"name": "Avanoxx", "start": 60.0, "end": 120.0, "killed": True}],
              deaths=[{"name": "Tank-R-US", "at": 90.0, "hits": [
                  {"at": -0.2, "by": "Weaver", "spell": "Web Bolt", "amount": 400000, "killing": True}]}])
    make_clip(cfg, "best.mp4", dungeon="Ara-Kara", level=11, result="completed", label="+11 Completed",
              timer=1400.0, time_limit=1800, run_start=RUN_START,
              encounters=[{"name": "Avanoxx", "start": 80.0, "end": 140.0, "killed": True}])
    make_clip(cfg, "plain.mp4", dungeon="The Stonevault", result="completed", label="+2 Completed",
              run_start=RUN_START - 60)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.show()
    w.set_mode(model.KEYS)
    w.select(str(cfg.clips_dir / "a.mp4"))
    facts = w.facts.text()
    assert "Advanced Combat Logging was off" in facts and "combat log version 23" in facts
    assert "best +11 in 23m20s" in facts

    # Events: the boss kill against the best run's, the death with what killed and its hits
    pull = w.events.topLevelItem(1)
    assert pull.text(2) == "killed in 1:00 · 1 death · at 1:30, 0:20 faster than best"
    death = pull.child(0)
    assert (death.text(1), death.text(2)) == ("Tank died", "Web Bolt (Weaver), 400k")
    assert not death.font(1).bold() and not death.isExpanded()   # its hits are folded away
    assert (death.child(0).text(1), death.child(0).text(2)) == ("Web Bolt (Weaver)", "400k")
    w.seek_to_event(death.child(0))
    assert w.timeline.position == 86.8   # the hit, 0.2 s before the death
    assert "Tank died: Web Bolt (Weaver), 400k" in [m.text for m in w.timeline.markers]

    # Kicks: a tab of its own, only for a clip with kicks or dispels
    assert w.lists.isTabVisible(1) and w.lists.tabText(1) == "Kicks"
    heads = [w.kicks.topLevelItem(i) for i in range(w.kicks.topLevelItemCount())]
    assert [(h.text(1), h.text(2)) for h in heads] == [("Kicks", "1"), ("Got through", "2"),
                                                      ("Dispels", "1")]
    assert heads[0].isExpanded() and heads[0].child(0).text(2) == "1 kick"
    w.seek_to_event(heads[0])   # a heading: nowhere to go
    w.seek_to_event(heads[1].child(0).child(0))   # the first Web Bolt that went off, at 21 s
    assert w.timeline.position == 18.0

    # The strip: the stopped cast has a ✕, the two Web Bolts cast together are one box
    w.cast_strip.set_position(22.0)
    w.cast_strip.grab()
    labels = [w.cast_strip._label(c) for _, c in w.cast_strip.boxes]
    assert "✕ Judgment" in labels and "Judgment" in labels and "Web Bolt ×2" in labels

    # Coming up: what the strip shows that ends in the next 10 s
    assert w.coming_up.isVisible()
    assert [(round(left, 1), c.label) for left, c in w.coming_up.rows()] == [
        (1.0, "Web Bolt ×2"), (5.0, "Slam")]
    w.coming_up.grab()
    # Hiding a spell (the strip's right-click menu) takes it out of both; it's remembered
    kicked = next(c for c in w.cast_strip.enemy_boxes if c.result)
    w.set_spell_hidden(kicked.who, kicked.name, True)
    assert [c.label for _, c in w.coming_up.rows()] == ["Slam"]
    assert browser.ClipBrowser().hidden_spells() == {("Weaver", "Web Bolt")}
    hidden = next(a.menu() for a in w.enemies_menu.actions() if a.text() == "Hidden spells")
    hidden.actions()[0].setChecked(False)   # unticked there: it's back
    assert len(w.coming_up.rows()) == 2 and w.hidden_spells() == set()
    w.hide_mob("Boss")
    assert [c.label for _, c in w.coming_up.rows()] == ["Web Bolt ×2"]
    soon = next(a for a in w.casts_menu.actions() if a.text() == "Coming up")
    soon.setChecked(False)
    assert not w.coming_up.isVisible()
    soon.setChecked(True)

    w.select(str(cfg.clips_dir / "plain.mp4"))   # nothing to kick: no tab, no list
    assert not w.lists.isTabVisible(1) and not w.coming_up.isVisible()
    assert "best" not in w.facts.text()
    for key in ("cast_hidden_mobs", "cast_hidden_spells", "cast_upcoming"):
        w.settings.remove(key)


def test_the_checklist_says_when_recording_still_works(qtbot, cfg, monkeypatch):
    steps = [model.Step(True, "Recorder"), model.Step(False, "Advanced Combat Logging on", "Turn it on.",
                                                      needed=False)]
    monkeypatch.setattr(model, "setup_checklist", lambda *_: steps)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.show()
    from PySide6.QtWidgets import QLabel
    assert w.checklist.isVisible()
    assert w.checklist.findChildren(QLabel)[0].text() == "Worth a look"
    steps.append(model.Step(False, "Recorder service running"))
    w.update_checklist()
    QApplication.processEvents()
    assert "Not ready to record yet" in [label.text() for label in w.checklist.findChildren(QLabel)]


def test_settings_keeps_a_hand_edited_audio_list_until_sound_is_changed(qtbot, cfg, fake_recorder):
    data = config.load_raw()
    data["recorder"]["audio"] = [config.WOW_SOUND, "app:discord"]   # as a hand edit could leave it
    config.CONFIG_FILE.write_text(config.render(data))
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert w.collect()["recorder"]["audio"] == [config.WOW_SOUND, "app:discord"]
    w.mic.setChecked(True)
    assert w.collect()["recorder"]["audio"] == config.audio_tracks("wow", True, "discord")
    w.app_sound.setCurrentText("")
    assert w.collect()["recorder"]["audio"] == config.audio_tracks("wow", True)


def test_closed_clip_browser_stops_its_timers_and_reloads_when_shown(qtbot, cfg, monkeypatch):
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.show()
    assert w.checklist_timer.isActive()
    w.close()
    assert not w.checklist_timer.isActive() and not w.flash_timer.isActive()
    reloads = []
    monkeypatch.setattr(w, "reload", lambda: reloads.append(1))
    w.reload_if_shown()                 # a folder changed while closed
    assert reloads == []
    w.show()
    assert reloads == [1]


def test_search_shortcut_and_no_match_text(qtbot, cfg):
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="timed", label="+10 Timed", level=10)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.set_mode(model.KEYS)
    qtbot.waitUntil(lambda: w.tree.topLevelItemCount() == 1, timeout=10_000)
    w.search.setText("zzz")
    assert w.shown == 0 and "nothing matches" in w.count.text()
    w.focus_search()
    assert w.search.selectedText() == "zzz"


def test_sort_button_and_arrow_keys(qtbot, cfg):
    make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="timed", label="+10 Timed", level=10)
    make_clip(cfg, "b.mp4", dungeon="Dawnbreaker", result="timed", label="+10 Timed", level=10)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.set_mode(model.KEYS)
    qtbot.waitUntil(lambda: w.cards.count() == 2, timeout=10_000)
    assert w.sort_button.text() == "Sort: Newest first"
    w.sort_button.click()
    assert w.sort_key == "oldest" and w.sort_button.text() == "Sort: Oldest first"
    first = w.cards.item(0).data(Qt.UserRole)
    w.select(first)
    w.step_list(1)
    assert str(w.current.path) == w.cards.item(1).data(Qt.UserRole)
    w.step_list(1)   # at the end: stays
    assert str(w.current.path) == w.cards.item(1).data(Qt.UserRole)
    # The real keys: Ctrl+F into the search box, then Up picks the clip above.
    w.show()
    QApplication.setActiveWindow(w)   # shortcuts need the window active
    qtbot.keyClick(w, Qt.Key_F, Qt.ControlModifier)
    assert w.search.hasFocus()
    qtbot.keyClick(w.search, Qt.Key_Up)
    assert str(w.current.path) == w.cards.item(0).data(Qt.UserRole)


def test_mode_shortcut_buttons_and_help(qtbot, cfg):
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    assert "Ctrl+2" in w.mode_buttons[model.RAIDS].toolTip()
    assert any("Ctrl+F" == k for k, _ in w.SHORTCUTS)


def test_settings_search_hides_other_pages(qtbot, cfg):
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    w.page_search.setText("webhook")
    shown = [i for i in range(w.sidebar.count()) if not w.sidebar.item(i).isHidden()]
    assert shown and len(shown) < w.sidebar.count()
    assert not w.sidebar.item(w.sidebar.currentRow()).isHidden()
    w.page_search.setText("")
    hidden = [i for i in range(w.sidebar.count()) if w.sidebar.item(i).isHidden()]
    assert hidden == [settings.PAGES.index("WildStar")]   # it isn't played
    w.page_search.setText("wildstar")                     # nor is it said, but in the game choice
    assert [i for i in range(w.sidebar.count()) if not w.sidebar.item(i).isHidden()] == [0]


def make_video(clip, seconds=6, tracks=1):
    """A real little video in place of make_clip's stand-in."""
    sounds = [a for i in range(tracks) for a in ("-f", "lavfi", "-i", f"sine={440 * (i + 1)}")]
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=10",
                    *sounds, *(a for i in range(tracks + 1) for a in ("-map", str(i))), "-t", str(seconds),
                    "-g", "10", "-pix_fmt", "yuv420p", "-f", "mp4", str(clip)], check=True)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_a_highlight_to_share(qtbot, cfg, monkeypatch):
    clip = make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed", clip_length=6.0)
    make_video(clip)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.start_highlight()
    w.timeline.set_marks((1.0, 5.0))
    w.highlight_size.setCurrentIndex(w.highlight_size.findData(10))
    w.highlight_tall.setChecked(True)
    monkeypatch.setattr(browser.highlight, "shape", lambda *a: None)
    said = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: said.append(a[2]))
    w.save_highlight()
    assert "Too long for 10 MB" in said[0] and w.highlight_job is None
    monkeypatch.undo()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: said.append(a[2]))
    w.save_highlight()
    qtbot.waitUntil(lambda: w.highlight_job is None, timeout=60_000)
    out = cfg.clips_dir / "a highlight 0m01s-0m05s (tall, 10 MB).mp4"
    assert out.exists() and read_sidecar(out)["highlight"]["of"] == "a.mp4", said
    assert w.save_highlight_button.text() == "Save highlight"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_each_sound_track_has_a_volume(qtbot, cfg):
    make_video(make_clip(cfg, "a.mp4", dungeon="Ara-Kara", result="completed"), tracks=2)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    qtbot.waitUntil(lambda: len(w.mixer.labels) == 2, timeout=30_000)
    assert w.mixer.button.isVisibleTo(w) and w.mixer.volumes() is None
    w.mixer.set_level("Track 2", 25)
    w.volume.setValue(40)
    [(extra, out)] = w.mixer.extras
    assert w.mixer.volumes() == [1.0, 0.25]
    qtbot.waitUntil(lambda: extra.activeAudioTrack() == 1, timeout=30_000)
    w.play()
    qtbot.waitUntil(lambda: extra.position() > 0, timeout=30_000)
    assert out.volume() == pytest.approx(0.1) and w.audio.volume() == pytest.approx(0.4)
    w.set_muted(True)
    assert out.isMuted()
    w.set_muted(False)
    w.toggle_play()
    qtbot.waitUntil(lambda: extra.playbackState() != QMediaPlayer.PlayingState, timeout=30_000)
    w.mixer.set_level("Track 2", 100)


PAUSES = """
import sys, time
from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication
from linux_wow_recorder.gui.mixer import sound_output
app = QApplication([])
for _ in range(8):
    both = [(QMediaPlayer(), sound_output()) for _ in range(3)]
    for p, out in both:
        p.setAudioOutput(out)
        p.setSource(QUrl.fromLocalFile(sys.argv[1]))
        p.play()
    end = time.time() + 0.15
    while time.time() < end:
        app.processEvents()
    for again in (True, False):
        for p, out in both:
            p.pause()
            p.setAudioOutput(None)
        for p, out in both if again else ():
            p.setAudioOutput(out)
            p.play()
"""


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_pausing_never_freezes(tmp_path):
    # In a process of its own: a freeze would take the tests with it.
    sound = tmp_path / "a.m4a"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=5", str(sound)], check=True)
    subprocess.run([sys.executable, "-c", PAUSES, str(sound)], check=True, timeout=30,
                   capture_output=True)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_two_pulls_side_by_side(qtbot, cfg):
    raid = dict(kind="raid", dungeon="Vexie", raid="Undermine", result="wipe", clip_length=6.0)
    make_video(make_clip(cfg, "a.mp4", **raid, pull=1, encounters=[
        {"name": "Vexie", "start": 4.0, "end": 5.5, "killed": False}]))
    make_video(make_clip(cfg, "b.mp4", **{**raid, "run_start": RUN_START + 60}, pull=2, encounters=[
        {"name": "Vexie", "start": 3.5, "end": 5.5, "killed": False}]))
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.set_mode(model.RAIDS)
    w.fill_list(select=cfg.clips_dir / "b.mp4")
    assert w.current.pull == 2 and w.compare_button.isVisibleTo(w)
    w.compare()
    c = w.compare_window
    assert (c.left.clip.pull, c.right.clip.pull) == (2, 1) and c.points.currentText() == "The pull"
    assert c.offset == 0.5
    qtbot.waitUntil(lambda: c.left.player.duration() > 0 and c.right.player.duration() > 0, timeout=30_000)
    c.line_up()
    qtbot.waitUntil(lambda: abs(c.right.player.position() - c.left.player.position() - 500) < 100,
                    timeout=30_000)
    c.toggle_play()
    qtbot.waitUntil(lambda: c.left.playing() and c.right.playing(), timeout=30_000)
    c.toggle_play()
    assert not c.left.playing() and not c.right.playing()
    c.nudge(-2.0)   # the right clip hasn't begun yet there: it waits at its start
    c.seek(0.5)
    c.sync()
    assert c.wanted(0.5) == -1.0 and not c.right.playing()
    c.close()


def test_the_cover_boxes_dialog(qtbot):
    from linux_wow_recorder.gui.coverbox import CoverDialog, CoverPicker
    from PySide6.QtGui import QPixmap
    picker = CoverPicker(QPixmap(640, 360), [(0.0, 0.5, 0.25, 0.25)])
    qtbot.addWidget(picker)
    picker.resize(640, 360)
    qtbot.mousePress(picker, Qt.LeftButton, pos=QPoint(320, 36))   # an empty place: a second box
    qtbot.mouseMove(picker, QPoint(480, 72))
    qtbot.mouseRelease(picker, Qt.LeftButton, pos=QPoint(480, 72))
    assert picker.boxes == [(0.0, 0.5, 0.25, 0.25), (0.5, 0.1, 0.25, 0.1)]
    qtbot.mousePress(picker, Qt.LeftButton, pos=QPoint(80, 200))   # the first one: moved
    qtbot.mouseMove(picker, QPoint(144, 200))
    qtbot.mouseRelease(picker, Qt.LeftButton, pos=QPoint(144, 200))
    assert picker.boxes[0] == (0.1, 0.5, 0.25, 0.25)
    qtbot.mouseClick(picker, Qt.LeftButton, pos=QPoint(600, 350))  # only a click: no box
    assert len(picker.boxes) == 2
    picker.current = 0
    picker.remove()
    assert picker.boxes == [(0.5, 0.1, 0.25, 0.1)]
    d = CoverDialog(None, [])   # no clip to show, and none set yet
    qtbot.addWidget(d)
    assert len(d.boxes) == 1
    d.remove_button.click()
    assert d.boxes == [] and not d.remove_button.isEnabled()


def test_settings_cover_the_chat(qtbot, cfg, fake_recorder, monkeypatch):
    from linux_wow_recorder import cover
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert not w.collect()["recorder"]["cover"] and not w.cover_button.isVisibleTo(w)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: warned.append(a[2]))
    monkeypatch.setattr(cover, "unavailable", lambda cmd: "Not with the recorder's Flatpak")
    w.cover.click()
    assert warned and not w.cover.isChecked()

    class Dialog:
        boxes = [(0.0, 0.7, 0.25, 0.3)]

        def __init__(self, frame, boxes, parent):
            pass

        def exec(self):
            return settings.QDialog.Accepted
    monkeypatch.setattr(cover, "unavailable", lambda cmd: None)
    monkeypatch.setattr(settings, "CoverDialog", Dialog)
    w.cover.click()
    r = w.collect()["recorder"]
    assert r["cover"] and r["cover_boxes"] == ["0,0.7,0.25,0.3"] and w.cover_button.isVisibleTo(w)


# ── WildStar ──

def test_wildstar_settings(qtbot, cfg, fake_recorder, tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    monkeypatch.setattr(service, "install", lambda **k: None)
    monkeypatch.setattr(settings.desktop, "remove_autostart", lambda: None)
    monkeypatch.setattr(settings.desktop, "install_menu_entry", lambda: None)
    data_dir = tmp_path / "NCSOFT" / "WildStar"
    (data_dir / "AddonSaveData").mkdir(parents=True)
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert w.game_buttons[config.WOW].isChecked() and w.wildstar_cover.isChecked()   # off by default
    assert not w.wildstar_dir.isVisibleTo(w)
    assert not w.wildstar_after_clips.isChecked() and not w.wildstar_button.isEnabled()

    w.game_buttons[config.BOTH].click()                    # not found: the page says so
    w.update_checks()
    assert w.wildstar_dir.text() == "" and "Needed for clips" in w.checks["wildstar_dir"].text()
    assert w.sidebar.item(0).text() == "Game and capture  ⚠" and w.wildstar_dir.isVisibleTo(w)
    monkeypatch.setattr(wildstar, "find_data_dir", lambda: data_dir)
    w.game_buttons[config.WOW].click()
    w.game_buttons[config.BOTH].click()
    assert w.wildstar_dir.text() == str(data_dir)
    w.wildstar_button.click()
    assert wildstar.addon_status(data_dir) == addon.INSTALLED and "Installed" in w.wildstar_hint.text()
    assert w.wildstar_fights.currentData() == "all"
    w.wildstar_fights.setCurrentIndex(1)
    w.wildstar_cover.click()
    w.wildstar_after_clips.click()
    w.save()
    saved = config.load()
    assert saved.wildstar and saved.wildstar_dir == data_dir
    assert not saved.wildstar_cover and saved.wildstar_after_clips

    w = settings.SettingsWindow()                          # another setting saved: these stay
    qtbot.addWidget(w)
    w.pad_after.setValue(w.pad_after.value() + 5)
    w.save()
    again = config.load()
    assert again.pad_after == saved.pad_after + 5
    assert again.wildstar_fights == "best"
    assert (again.wildstar, again.wildstar_dir, again.wildstar_cover, again.wildstar_after_clips) \
        == (True, data_dir, False, True)


def make_moment(cfg, name, dungeon, **details):
    return make_clip(cfg, name, kind="moment", dungeon=dungeon, label="Somewhere", result="kill",
                     moments=[{"kind": "kill", "what": dungeon, "at": 35.0}], **details)


def test_moments_of_both_games(qtbot, cfg):
    make_moment(cfg, "a.mp4", "Killed Rare")
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.set_mode(model.MOMENTS)
    assert not w.filter_button.isVisibleTo(w)              # only WoW's: as before
    assert w.tree.headerItem().text(2) == "Level"
    make_moment(cfg, "b.mp4", "Killed Yeti", game="WildStar", run_start=RUN_START + 60)
    w.reload()
    assert w.filter_button.isVisibleTo(w) and w.filter_button.text() == "Showing: All"
    assert w.tree.headerItem().text(2) == "Game"
    assert [w.tree.topLevelItem(i).text(2) for i in range(2)] == ["WildStar", "WoW"]
    w.filter_button.click()
    assert w.filter_button.text() == "Showing: WoW" and w.current.dungeon == "Killed Rare"
    w.filter_button.click()
    assert w.filter_button.text() == "Showing: WildStar" and w.current.dungeon == "Killed Yeti"
    assert w.facts.text().startswith("WildStar · ")
    w.grab()                                               # its card is painted
    w.set_mode(model.KEYS)
    assert w.filter_button.text() == "Showing: All" and w.filter_button.isVisibleTo(w)
    w.set_mode(model.MOMENTS)
    assert w.cards.count() == 1                            # still WildStar's
    (cfg.clips_dir / "a.mp4").unlink()
    w.reload()
    assert not w.filter_button.isVisibleTo(w) and w.cards.count() == 1
    w.filter_button.click()
    w.search.setText("wildstar")
    assert w.cards.count() == 1


# ── Which game is played ──

@pytest.fixture
def own_theme(qapp):
    """The theme can follow the game: back to what the other tests have."""
    theme.SETTINGS_FILE.unlink(missing_ok=True)
    yield qapp
    theme.SETTINGS_FILE.unlink(missing_ok=True)
    theme.switch(qapp, theme.DESKTOP)
    theme._current = theme.DEFAULT


@pytest.fixture
def data_dir(tmp_path):
    folder = tmp_path / "NCSOFT" / "WildStar"
    (folder / "AddonSaveData").mkdir(parents=True)
    return folder


@pytest.fixture
def wild_cfg(cfg, data_dir):
    data = config.load_raw()
    config.choose_games(data, config.WILDSTAR)
    data["paths"]["combat_log_dir"] = ""
    data["wildstar"]["data_dir"] = str(data_dir)
    config.save(data)
    return config.load()


def said(window, without=()) -> str:
    """Every text a user can find in the window, tooltips too, on any page but those in without."""
    from PySide6.QtWidgets import QAbstractButton, QGroupBox, QLabel, QLineEdit, QWidget
    texts = []
    for w in [window, *window.findChildren(QWidget)]:
        page, hidden = w, any(p is w or p.isAncestorOf(w) for p in without)
        while page is not None and page is not window:   # a page that isn't on top counts too
            stacked = page.parentWidget() is not None and hasattr(page.parentWidget(), "setCurrentIndex")
            hidden |= page.isHidden() and not stacked
            page = page.parentWidget()
        if hidden:
            continue
        texts.append(w.toolTip())
        if isinstance(w, (QAbstractButton, QLabel)):
            texts.append(w.text())
        if isinstance(w, QGroupBox):
            texts.append(w.title())
        if isinstance(w, QLineEdit):
            texts.append(w.placeholderText())
    return "\n".join(texts)


WOW_WORDS = ("WoW", "World of Warcraft", "ombat log", "Mythic", "keystone", "Keystone", "Talebound",
             "raid", "Raid", "Moments", "lust")


def wizard(qtbot, choice, out, monkeypatch, answer=QMessageBox.Yes):
    """The first-run setup, through to its folders step with choice picked."""
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or answer)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    w.game_buttons[choice].click()
    w.next_button.click()
    assert w.stack.currentIndex() == 1
    w.out_dir.setText(str(out))
    return w, asked


def test_wizard_for_wildstar(qtbot, no_config, fake_recorder, tmp_path, data_dir, monkeypatch, own_theme):
    monkeypatch.setattr(wildstar, "find_data_dir", lambda: data_dir)
    w, asked = wizard(qtbot, config.WILDSTAR, tmp_path / "out", monkeypatch)
    assert theme.current() == "toon"
    assert w.wildstar_dir.text() == str(data_dir)                 # found by itself
    assert w.wildstar_button.isVisibleTo(w) and w.wildstar_button.text() == "Install add-on"
    assert not w.log_dir.isVisibleTo(w)
    w.next_button.click()                                         # no combat log folder needed
    assert w.stack.currentIndex() == 2 and len(asked) == 1 and "Fight Notes" in asked[0]
    assert wildstar.addon_status(data_dir) == addon.INSTALLED
    w.write()
    saved = config.load()
    monkeypatch.setattr(config.shutil, "which", lambda name: f"/usr/bin/{name}")   # also without ffmpeg here
    assert saved.wildstar_only and saved.wildstar_dir == data_dir and config.problems(saved) == []
    assert not theme.SETTINGS_FILE.exists() or theme._picked() is None


def test_wizard_for_both_and_without_wildstars_folder(qtbot, no_config, fake_recorder, tmp_path,
                                                      monkeypatch, own_theme):
    w, asked = wizard(qtbot, config.BOTH, tmp_path / "out", monkeypatch)
    assert theme.current() == theme.DEFAULT
    assert w.log_dir.isVisibleTo(w) and w.wildstar_dir.isVisibleTo(w)
    w.next_button.click()
    assert w.stack.currentIndex() == 1                            # WoW's folder is needed
    w.log_dir.setText(str(tmp_path))
    w.next_button.click()                                         # WildStar's can come later
    assert w.stack.currentIndex() == 2 and asked == []
    w.write()
    assert config.load().wow and config.load().wildstar


def test_the_theme_follows_the_game_until_one_is_picked(qtbot, wild_cfg, own_theme):
    theme._current = theme.DEFAULT
    theme.follow(own_theme)
    assert theme.current() == "toon"
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    assert w.theme_buttons["toon"].isChecked()
    w.game_buttons[config.BOTH].click()
    assert theme.current() == theme.DEFAULT and w.theme_buttons[theme.DEFAULT].isChecked()
    w.reject()                                                    # not saved: back to WildStar's
    assert theme.current() == "toon"
    theme.pick(own_theme, theme.DEFAULT)                          # their own pick, even the default
    theme.follow(own_theme, config.WILDSTAR)
    theme.follow(own_theme)
    assert theme.current() == theme.DEFAULT


def test_settings_for_wildstar_alone_say_nothing_of_wow(qtbot, wild_cfg, fake_recorder, own_theme):
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    shown = [settings.PAGES[i] for i in range(w.sidebar.count()) if not w.sidebar.item(i).isHidden()]
    assert "WoW addon" not in shown and "WildStar" not in shown and len(shown) == len(settings.PAGES) - 2
    text = said(w, without=(w.stack.widget(4), w.stack.widget(5)))   # not in the list
    text = text.replace("Linux WoW Recorder", "").replace("linux-wow-recorder", "") \
        .replace("World of Warcraft", "", 1).replace("Your WoW clips are kept.", "")
    found = [line for line in text.splitlines() if any(word in line for word in WOW_WORDS)]
    assert found == []
    before = config.load_raw()
    assert w.collect() == before                                  # what's hidden is kept


def test_settings_for_wow_alone_name_wildstar_only_in_the_choice(qtbot, cfg, fake_recorder):
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    found = [i for i in range(w.sidebar.count()) if not w.sidebar.item(i).isHidden()
             and "wildstar" in w.page_text(i).lower()]
    assert found == [0] and w.page_text(0).lower().count("wildstar") == 1
    assert w.log_dir.isVisibleTo(w)


def test_turning_wildstar_on_offers_the_addon(qtbot, cfg, fake_recorder, data_dir, monkeypatch, own_theme):
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: None)
    monkeypatch.setattr(service, "install", lambda **k: None)
    monkeypatch.setattr(settings.desktop, "remove_autostart", lambda: None)
    monkeypatch.setattr(settings.desktop, "install_menu_entry", lambda: None)
    monkeypatch.setattr(wildstar, "find_data_dir", lambda: data_dir)
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    w.game_buttons[config.WILDSTAR].click()
    w.save()
    assert len(asked) == 1 and wildstar.addon_status(data_dir) == addon.INSTALLED
    assert config.load().wildstar_only and config.load().combat_log_dir   # WoW's folder is kept


def test_turning_off_the_game_being_recorded_says_its_recording_waits(qtbot, cfg, fake_recorder,
                                                                      data_dir, monkeypatch, own_theme):
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.No)
    monkeypatch.setattr(settings.state, "read", lambda *a: {"state": "recording", "flavor": "Retail"})
    monkeypatch.setattr(wildstar, "find_data_dir", lambda: data_dir)
    w = settings.SettingsWindow()
    qtbot.addWidget(w)
    w.game_buttons[config.WILDSTAR].click()
    w.save()
    w.game_buttons[config.BOTH].click()
    w.save()
    assert "waits uncut until WoW is on again" in asked[0] and "after the next session" not in asked[0]
    assert "cut after the next session" in asked[1]


def wildstar_clips(cfg):
    make_moment(cfg, "wow.mp4", "Killed Rare")
    make_moment(cfg, "f1.mp4", "Killed Yeti", game="WildStar", run_start=RUN_START + 60)
    make_moment(cfg, "f2.mp4", "Death", game="WildStar", run_start=RUN_START + 120,
                deaths=[{"name": "Me", "at": 9.0}])
    make_clip(cfg, "d.mp4", dungeon="Stormtalon's Lair", label="Dungeon", result="dungeon",
              kind="dungeon", game="WildStar", run_start=RUN_START + 30, deaths_total=1,
              bosses_killed=1, clip_start=RUN_START, recording="s.mkv",
              encounters=[{"name": "Stormtalon", "start": 60.0, "end": 120.0, "killed": True},
                          {"name": "Arcanist", "start": 200.0, "end": 220.0, "killed": False}],
              deaths=[{"name": "You", "at": 90.0}])


def names(w):
    return [w.tree.topLevelItem(i).text(1) for i in range(w.tree.topLevelItemCount())]


def test_browser_for_wildstar_alone(qtbot, wild_cfg, own_theme, monkeypatch):
    wildstar_clips(wild_cfg)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    tabs = [b.text() for b in w.mode_buttons.values() if b.isVisibleTo(w)]
    assert tabs == ["Fights", "Deaths", "Dungeons", "Full sessions"]
    assert not any(b.isVisibleTo(w) for b in (*w.game_buttons.values(), w.filter_button, w.tell_button))
    assert sorted(names(w)) == ["Death", "Killed Yeti"]           # WoW's aren't listed
    assert "WildStar" not in w.facts.text()
    w.pick_view(2)
    assert w.mode == model.DEATHS and names(w) == ["Death"]
    w.pick_view(3)
    assert names(w) == ["Stormtalon's Lair"] and w.tell_button.isVisibleTo(w)
    assert "1/2 tough foes killed" in w.facts.text() and w.result_chip.text() == "Dungeon"
    w.pick_view(5)                                                # there's no fifth
    assert w.mode == model.DUNGEONS
    w.grab()
    told = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: told.append(a[2]))
    w.show_shortcuts()                                            # what it lists follows the game
    assert "Fights, Deaths, Dungeons, Full sessions" in told[0] and "casts" not in told[0]
    for path in wild_cfg.clips_dir.iterdir():
        path.unlink()
    for mode in model.WILDSTAR_MODES:
        w.set_mode(mode)
        w.reload()
        text = said(w) + w.no_video.text()
        assert not any(word in text for word in WOW_WORDS), mode
    again = browser.ClipBrowser()
    qtbot.addWidget(again)
    assert again.mode == model.SESSIONS                           # the view is remembered


def test_browser_for_both(qtbot, wild_cfg):
    data = config.load_raw()
    config.choose_games(data, config.BOTH)
    data["paths"]["combat_log_dir"] = str(wild_cfg.output_dir)
    config.save(data)
    wildstar_clips(wild_cfg)
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    assert w.mode == model.KEYS and w.mode_buttons[model.RAIDS].isVisibleTo(w)   # as before
    w.set_mode(model.MOMENTS)
    assert w.cards.count() == 4 and w.filter_button.isVisibleTo(w)
    w.game_buttons[config.WILDSTAR].click()
    assert w.mode == model.FIGHTS and w.cards.count() == 2
    assert not w.mode_buttons[model.RAIDS].isVisibleTo(w)
    w.game_buttons[config.WOW].click()
    assert w.mode == model.MOMENTS and w.cards.count() == 4


def test_browser_for_wow_alone_doesnt_name_wildstar(qtbot, cfg):
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    for mode in model.WOW_MODES:
        w.set_mode(mode)
        assert "WildStar" not in said(w) + w.no_video.text()
    assert not w.tell_button.isVisibleTo(w)


def test_tell_us_makes_the_file_and_opens_the_page(qtbot, wild_cfg, tmp_path, monkeypatch, own_theme):
    from PySide6.QtGui import QDesktopServices
    wildstar_clips(wild_cfg)
    asked, told, opened, spans = [], [], [], []
    answer = [QMessageBox.No]
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or answer[0])
    monkeypatch.setattr(QMessageBox, "information", lambda *a: told.append(a[2]))
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    monkeypatch.setattr(tellus.logs, "default_report_folder", lambda: tmp_path / "Documents")
    tellus.tell_us(None)
    assert not opened and not (tmp_path / "Documents").exists()   # they said no
    assert "your characters' names" in asked[0] and "can still slip through" in asked[0] and "Nothing is sent" in asked[0]
    answer[0] = QMessageBox.Yes
    tellus.tell_us(None)
    [made] = (tmp_path / "Documents").iterdir()
    assert made.name in told[0] and "Fight Notes" in made.read_text()
    assert opened[0].startswith("file:") and opened[1].endswith("/issues")
    w = browser.ClipBrowser()
    qtbot.addWidget(w)
    w.set_mode(model.DUNGEONS)
    monkeypatch.setattr(browser, "tell_us", lambda parent, span: spans.append(span))
    w.tell_button.click()                                         # its recording is gone
    wild_cfg.processed_dir.mkdir(parents=True)
    write_sidecar(wild_cfg.processed_dir / "s.mkv", {"recording_start": 5.0, "length": 100.0})
    w.tell_button.click()
    assert spans == [(RUN_START, RUN_START + 500.0), (5.0, 105.0)]
