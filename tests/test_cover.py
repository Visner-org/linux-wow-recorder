"""Covering the chat while recording. No test records anything: a script stands in for
gpu-screen-recorder."""

import ctypes
import shutil
import struct
import subprocess
import time

import pytest

from linux_wow_recorder import config, cover, recorder

HAS_CC = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")


@pytest.fixture
def make(tmp_path, monkeypatch):
    """A Recorder whose command is a script; its output ends up in the session log."""
    monkeypatch.setattr(recorder.time, "sleep", lambda s: None)
    monkeypatch.setattr(recorder.detect, "desktop_env", lambda: {})
    monkeypatch.setattr(cover, "library", lambda: tmp_path / "cover.so")

    def make(script, **settings):
        exe = tmp_path / "gpu-screen-recorder"
        exe.write_text(f"#!/bin/sh\n{script}\n")
        exe.chmod(0o755)
        data = config.load_raw(tmp_path / "missing.toml")
        data["paths"]["output_dir"] = str(tmp_path)
        data["recorder"].update({"command": str(exe), "capture": "DP-1", "cover": True,
                                 "cover_boxes": ["0,0.7,0.25,0.3", "0.5,0.5,0.1,0.1"], **settings})
        return recorder.Recorder(config.from_dict(data))
    return make


def test_boxes_from_the_config():
    assert cover.boxes(["0,0.7,0.25,0.3", "nonsense", "1,2,3", "nan,0,1,1"]) == [(0.0, 0.7, 0.25, 0.3)]
    assert len(cover.boxes(["0,0,0.1,0.1"] * 20)) == cover.MAX_BOXES
    assert cover.box_texts([(0.0, 0.7, 0.25, 0.3)]) == ["0,0.7,0.25,0.3"]


def test_the_settings_round_trip(tmp_path):
    path = tmp_path / "config.toml"
    data = config.load_raw(path)
    assert not config.from_dict(data).cover
    data["recorder"].update(cover=True, cover_boxes=["0,0.7,0.25,0.3"], cover_picture="~/a.png")
    config.save(data, path)
    cfg = config.load(path)
    assert cfg.cover and cfg.cover_boxes == ["0,0.7,0.25,0.3"] and cfg.cover_picture == "~/a.png"


def test_the_recorder_loads_the_cover(make, monkeypatch, tmp_path):
    monkeypatch.setattr(cover, "nvidia", lambda: True)
    rec = make("exec sleep 5")
    try:
        assert rec.start(tmp_path / "a.mkv")
        assert rec.covering and not rec.uncovered
        said = rec.output_log.read_text()
        assert f"-p {tmp_path / 'cover.so'} -cursor no" in said
        assert (recorder.STATE_DIR / "cover.txt").read_text() == "0 7000 2500 3000\n5000 5000 1000 1000\n"
    finally:
        rec.stop()
    assert "-cursor" not in " ".join(make("", capture="portal").command(tmp_path / "a", ["-p", "x"]))
    own = make("", extra_args=["-cursor", "yes"]).command(tmp_path / "a", ["-p", "x"])
    assert own.count("-cursor") == 1   # the user's own choice stands


def test_a_recorder_that_wont_start_covered_records_without(make, monkeypatch, tmp_path):
    rec = make('case "$*" in *" -p "*) echo "unknown option -p"; exit 1;; esac\nexec sleep 5')
    monkeypatch.setattr(recorder.time, "sleep", lambda s: rec.proc and _wait(rec.proc))
    try:
        assert rec.start(tmp_path / "a.mkv")
        assert rec.uncovered and rec.no_cover and not rec.covering
    finally:
        rec.stop()


_sleep = time.sleep   # the fixture replaces it


def _wait(proc):
    """Gives the script a moment to end."""
    for _ in range(20):
        if proc.poll() is not None:
            return
        _sleep(0.02)


def test_a_recorder_that_fails_either_way_isnt_blamed_on_the_cover(make, monkeypatch, tmp_path):
    rec = make("echo no such monitor; exit 1")
    monkeypatch.setattr(recorder.time, "sleep", lambda s: rec.proc and _wait(rec.proc))
    assert not rec.start(tmp_path / "a.mkv")
    assert not rec.no_cover and "no such monitor" in rec.log_tail()


def test_a_crash_in_the_drawing_code_is_told_apart(make, tmp_path):
    rec = make("")
    rec.covering, rec.output_log = True, tmp_path / "log"
    rec.output_log.write_text("gsr info: update fps: 30\n")
    assert not rec.cover_failed()
    rec.output_log.write_text("gsr_color_conversion_draw: Assertion `x' failed.\n")
    assert rec.cover_failed()


def test_no_cover_with_the_flatpak_or_without_boxes(make, monkeypatch, tmp_path):
    assert cover.unavailable(["flatpak", "run", "x"]) and not cover.unavailable(["gpu-screen-recorder"])
    monkeypatch.setattr(cover, "library", lambda: None)
    assert "compiler" in cover.unavailable(["gpu-screen-recorder"])
    assert cover.prepare(make("").cfg) is None


@pytest.mark.skipif(not HAS_CC, reason="needs a C compiler")
def test_the_plugin_builds_and_has_what_the_recorder_calls(tmp_path):
    lib = tmp_path / "cover.so"
    assert cover.build_library(lib)
    loaded = ctypes.CDLL(str(lib))
    assert loaded.gsr_plugin_init and loaded.gsr_plugin_deinit


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_the_picture_is_made_small_and_solid(tmp_path):
    png = tmp_path / "a.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                    "color=red@0.0:size=2048x512,format=rgba", "-frames:v", "1", str(png)], check=True)
    data = cover.picture_data(png)
    assert data[:4] == b"LWRI" and struct.unpack("<II", data[4:12]) == (1024, 256)
    assert data[12:16] == b"\x00\x00\x00\xff"   # see-through: black, and solid
    assert cover.picture_data(tmp_path / "missing.png") is None
