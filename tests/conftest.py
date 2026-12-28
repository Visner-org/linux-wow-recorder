"""Runs before any test module imports the app: its config, state, log, autostart and status
paths are worked out at import time from these variables, so the tests never touch the real
ones. Windows open offscreen, so the GUI tests need no display."""

import atexit
import os
import shutil
import tempfile

import pytest

_root = tempfile.mkdtemp(prefix="lwr-tests-")   # mode 0700, as XDG_RUNTIME_DIR must be
for _name in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME", "XDG_RUNTIME_DIR"):
    os.environ[_name] = os.path.join(_root, _name.lower())
    os.makedirs(os.environ[_name], mode=0o700)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
atexit.register(shutil.rmtree, _root, ignore_errors=True)   # nothing left in the temp folder


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # --no-qt-log, when pytest-qt is there (the core tests run without it): its Qt message
    # catcher is Python code, and Qt Multimedia's threads can call it while the run shuts
    # down, which crashes the interpreter. No test reads Qt's messages.
    if config.pluginmanager.hasplugin("pytest-qt"):
        config.option.qt_log = False


@pytest.fixture(autouse=True)
def _no_wow_running(monkeypatch):
    """Moment clips wait for WoW to close (clips.cut_moments): a WoW (or WildStar) running on this
    computer mustn't change what the tests do."""
    from linux_wow_recorder import clips
    monkeypatch.setattr(clips, "find_wow", lambda: None)
    from linux_wow_recorder import wildstar
    monkeypatch.setattr(wildstar, "find_game", lambda *_: None)
    monkeypatch.setattr(wildstar, "find_data_dir", lambda: None)   # nor one installed on it


@pytest.fixture(autouse=True)
def _own_wildstar_files(monkeypatch, tmp_path_factory):
    """Where WildStar's screen-share pick is kept: one place is in the real home folder. And the
    list of folders its add-on was put in: a test's own."""
    from pathlib import Path

    from linux_wow_recorder import recorder, wildstar
    folder = Path(tmp_path_factory.mktemp("wildstar"))
    monkeypatch.setattr(recorder, "WILDSTAR_PICKS", (folder / "own" / "wildstar-pick",
                                                     folder / "flatpak" / "wildstar-pick"))
    monkeypatch.setattr(wildstar, "INSTALLED_IN", folder / "wildstar-addon.json")


@pytest.fixture(autouse=True)
def _screen_sharing_works(monkeypatch):
    """The screen-share check asks this computer's D-Bus and can restart its portal: tests
    get a working one unless they say otherwise."""
    from linux_wow_recorder import portal
    monkeypatch.setattr(portal, "screencast_ok", lambda: True)
    monkeypatch.setattr(portal, "restart", lambda: True)


@pytest.fixture(autouse=True)
def _no_kwin(monkeypatch):
    """WoW's window as KWin sees it: not asked of this computer's KWin."""
    from linux_wow_recorder import detect
    monkeypatch.setattr(detect, "_kwin_window", lambda *_: None)
