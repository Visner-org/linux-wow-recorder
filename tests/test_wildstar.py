import os
import re
import shutil
import subprocess
import threading
import types
from pathlib import Path

import pytest
from test_daemon import FakeRecorder, make  # noqa: F401 (make is a fixture)

from linux_wow_recorder import (addon, cli, clips, config, daemon, handoff, logs, recorder, state,
                                wildstar)

# A real fight on 2026-12-27, as Fight Notes 0.1.0 saved it (shortened).
T = 1798422810
NOTES = [
    "1798422578;load;0.1.0",
    f"{T};shape;UnitEnteredCombat userdata:userdata: 0000000322DE6B30, boolean:true",
    f"{T};foe;Virtual Eldan Defense Construct id 1074195906 type NonPlayer rank 3 level 3 health 741",
    f"{T};start;fight 1",
    f"{T + 23};kill;Virtual Eldan Defense Construct by Me",
    f"{T + 23};foe-end;Virtual Eldan Defense Construct id 1074195906 alive",
    f"{T + 23};end;fight 1 hits 41 damage 960",
    f"{T + 48};zone;5998 Arkship Docking Bay",
]
# The real ones: conftest puts fakes in their place.
find_game, find_data_dir = wildstar.find_game, wildstar.find_data_dir
LUA = shutil.which("luajit") or shutil.which("lua")


def save(data_dir, lines, account="account"):
    folder = wildstar.notes_dir(data_dir) / account
    folder.mkdir(parents=True, exist_ok=True)
    rows = "".join(f'<N F="{i}" T="s" V="{l}"/>' for i, l in enumerate(lines, 1))
    (folder / wildstar.NOTES_FILE).write_text(
        f'<?xml version="1.0" encoding="UTF-8"?>\n<Document><N K="lines" T="t">{rows}</N></Document>')


def notes(*lines):
    return [(float(t), kind, text) for t, kind, text in (l.split(";", 2) for l in lines)]


def proc(tmp_path, **commands):
    for pid, args in commands.items():
        d = tmp_path / "proc" / pid[1:]
        d.mkdir(parents=True)
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in args))
    return tmp_path / "proc"


def test_finds_the_game_and_not_its_launcher(tmp_path):
    p = proc(tmp_path, p10=["/usr/bin/python3", "/usr/bin/umu-run", "/x/wildstar-start.exe"],
             p11=["X:\\share\\wildstar-start.exe"], p12=["grep", "WildStar"])
    assert find_game(p) is None
    proc(tmp_path, p20=["/auth", "example.com", "/SettingsKey", "WildStar", "", ""])
    assert find_game(p) == ("WildStar", "WildStar", 20)


def test_the_real_fight(tmp_path):
    save(tmp_path, NOTES)
    [run] = wildstar.find_runs(wildstar.read_notes(tmp_path)[0], T - 100, T + 100)
    assert (run.name, run.start, run.end) == ("Killed Virtual Eldan Defense Construct", T, T + 23)
    assert run.is_moment and run.pad == wildstar.PAD
    assert not wildstar.find_runs(wildstar.read_notes(tmp_path)[0], T + 100, T + 200)


def test_a_broken_notes_file_is_skipped(tmp_path, caplog):
    bad = wildstar.notes_dir(tmp_path) / "someone@example.com"
    bad.mkdir(parents=True)
    (bad / wildstar.NOTES_FILE).write_text("<Document><N")
    save(tmp_path, NOTES)
    found, all_read = wildstar.read_notes(tmp_path)
    assert len(found) == len(NOTES) and not all_read
    (bad / wildstar.NOTES_FILE).write_text('<?xml version="1.0" encoding="no-such"?><Document/>')
    assert wildstar.read_notes(tmp_path) == (found, False)
    assert "Couldn't read" in caplog.text and "example.com" not in caplog.text


def test_deaths_escapes_zones_and_close_fights():
    runs = wildstar.find_runs(notes(
        "1000000000;zone;12 Northern Wilds",
        "1000000099;foe;Dagun id 1 type NonPlayer rank 1", "1000000100;start;fight 1",
        "1000000110;end;fight 1",                                   # it got away
        "1000000115;foe;Yeti id 2 type NonPlayer rank 1", "1000000115;start;fight 2", "1000000120;kill;Yeti by Me", "1000000120;end;fight 2",
        "1000000300;start;fight 3", "1000000310;death;Me (me)", "1000000310;death;Someone",
        "1000000311;end;fight 3",
        "1000000400;foe;Old id 5 type NonPlayer rank 1",            # not the player's
        "1000000500;foe;Boar id 6 type NonPlayer rank 1", "1000000500;start;fight 4", "1000000505;kill;Boar by Me",   # the game crashed
        "1000000900;load;0.1.0"), 0, 2e9)
    assert [r.name for r in runs] == ["Fought Dagun + Killed Yeti", "Death", "Killed Boar"]
    assert [r.label for r in runs] == ["Northern Wilds"] * 3
    assert [d.name for d in runs[1].deaths] == ["Me"]
    assert (runs[2].start, runs[2].end) == (1000000500, 1000000505)


def test_a_clip_runs_to_the_end_of_its_fight():
    [run] = wildstar.find_runs(notes(
        "1000000100;foe;Yeti id 1 type NonPlayer rank 1", "1000000100;start;fight 1",
        "1000000110;kill;Yeti by Me", "1000000150;end;fight 1",
        "1000000158;start;fight 2", "1000000160;death;Me (me)", "1000000170;end;fight 2"), 0, 2e9)
    assert (run.name, run.start, run.end) == ("Killed Yeti + Death", 1000000100, 1000000170)


def test_only_the_fights_that_stand_out():
    foe = "foe;{} id 1 type NonPlayer rank {} level 5 health 600"
    found = notes(
        "1000000100;" + foe.format("Boar", 3), "1000000100;start;fight 1",          # ordinary
        "1000000105;kill;Boar by Me", "1000000105;end;fight 1",
        "1000000112;" + foe.format("Queen", 4), "1000000112;start;fight 2",         # a boss
        "1000000113;" + foe.format("Queen", "?"),
        "1000000120;kill;Queen by Me", "1000000120;end;fight 2",
        "1000000200;start;fight 3", "1000000205;kill;Boar by Me",                   # three at once
        "1000000206;kill;Boar by Me", "1000000206;kill;Boar by Me", "1000000207;end;fight 3",
        "1000000300;start;fight 4", "1000000305;death;Me (me)", "1000000306;end;fight 4",
        "1000000400;" + foe.format("Queen", 4), "1000000400;start;fight 5",         # it got away
        "1000000410;end;fight 5",
        "1000000500;start;fight 6", "1000000501;kill;Boar by Me",                   # two, and eggs
        "1000000502;kill;Big Egg by Me", "1000000503;kill;Boar by Me", "1000000504;end;fight 6")
    everything = wildstar.find_runs(found, 0, 2e9)
    assert len(everything) == 5 and everything[-1].name == "Killed Boar"   # the egg isn't named
    runs = wildstar.find_runs(found, 0, 2e9, "best")
    assert [r.start for r in runs] == [1000000112, 1000000200, 1000000300]
    assert [r.name for r in runs][0] == "Killed Queen" and runs[2].deaths


def test_what_the_newest_addon_writes(tmp_path):
    save(tmp_path, ["1000000000;who;Me | Aurin | Stalker | Realm | level 3",
                    "1000000001;zone;12 Northern  &#10; Wilds",
                    "1000000100;start;fight 1", "1000000105;kill;a player by Me",
                    "1000000106;kill;Yeti by a player", "1000000107;kill;Me by a player",
                    "1000000107;death;a player", "1000000110;end;fight 1"])
    found, all_read = wildstar.read_notes(tmp_path)
    [run] = wildstar.find_runs(found, 0, 2e9)
    assert all_read and (run.name, run.label) == ("Killed a player", "Northern Wilds")


def test_only_mobs_are_named():
    """Other players' names never reach a clip's name, which goes in messages and the log."""
    runs = wildstar.find_runs(notes(
        "1000000000;who;Me | Aurin | Stalker | Realm | level 3",
        "1000000100;foe;Rival id 1 type Player rank 1", "1000000100;start;fight 1",
        "1000000105;kill;Rival by Me", "1000000106;kill;Ally by Rival", "1000000110;end;fight 1",
        "1000000200;foe;Ally id 2 type Player rank 1", "1000000200;start;fight 2",
        "1000000210;end;fight 2",
        "1000000300;start;fight 3", "1000000305;kill;Unseen by Me", "1000000305;kill;Me by Rival",
        "1000000306;death;Me (me)", "1000000310;end;fight 3"), 0, 2e9)
    assert [r.name for r in runs] == ["Killed a player", "Fought something",
                                      "Killed something + Death"]


def test_players_nearby_in_old_notes_and_zones_without_a_name():
    """Fight Notes 0.2.1 noted other players near a fight as foes, before and during it."""
    runs = wildstar.find_runs(notes(
        "1000000000;zone;1416 Elderoot Refuge", "1000000050;zone;1966 ",
        "1000000099;foe;Bystander id 1 type Player rank 1 level 3 health 900",
        "1000000100;start;fight 1",
        "1000000101;foe;Passerby id 2 type Player rank 1 level 3 health 900",
        "1000000102;foe;Yeti id 3 type NonPlayer rank 1", "1000000110;end;fight 1",
        "1000000200;foe;Bystander id 1 type Player rank 1", "1000000200;start;fight 2",
        "1000000205;kill;Yeti by Bystander", "1000000206;kill;Bystander by Yeti",
        "1000000207;death;Bystander", "1000000210;end;fight 2",
        "1000000300;foe;Bystander id 1 type Player rank 1", "1000000300;start;fight 3",
        "1000000310;end;fight 3"), 0, 2e9)
    assert [r.name for r in runs] == ["Fought Yeti", "Killed Yeti", "Fought something"]
    assert [r.label for r in runs] == ["Elderoot Refuge"] * 3
    assert not any(name in repr(runs) for name in ("Bystander", "Passerby"))


@pytest.mark.skipif(not LUA, reason="needs luajit or lua")
def test_the_addon_in_a_pretend_game(tmp_path):
    out = subprocess.run([LUA, str(Path(__file__).parent / "fixtures" / "journey.lua"),
                          str(wildstar.ADDON_SOURCE / "Journey.lua")],
                         capture_output=True, text=True)
    assert out.returncode == 0 and "ALL OK" in out.stdout, out.stderr
    lines = [l for l in out.stdout.splitlines() if l[:10].isdigit() and l.count(";") == 2]
    fights = wildstar.find_fights(notes(*lines))
    assert [name for _, name in fights[0].kills] == ["Big  Boss", "a player", "Big  Boss"] and fights[0].deaths


# ── The data folder and the add-on ──

def test_finds_the_data_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(wildstar, "find_game", find_game)
    inside = "drive_c/users/me/AppData/Roaming/NCSOFT/WildStar"
    home, empty = tmp_path / "home", tmp_path / "proc"
    empty.mkdir()
    home.mkdir()
    assert find_data_dir(empty, home) is None
    (home / "Games/other" / inside).mkdir(parents=True)   # no settings in it: not it
    assert find_data_dir(empty, home) is None
    old, new = home / "Games/a" / inside, home / ".local/share/launcher/prefix" / inside
    for d, t in ((old, 1000), (new, 2000)):
        (d / "AddonSaveData").mkdir(parents=True)
        os.utime(d, (t, t))
    assert find_data_dir(empty, home) == new              # the one used last

    p = proc(tmp_path, p20=["/auth", "example.com", "/SettingsKey", "WildStar"])
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / inside / "Addons").mkdir(parents=True)
    (p / "20" / "environ").write_bytes(b"A=1\0WINEPREFIX=" + os.fsencode(elsewhere) + b"\0")
    assert find_data_dir(p, home) == elsewhere / inside   # the running game's first
    (p / "20" / "environ").write_bytes(b"STEAM_COMPAT_DATA_PATH=/nowhere\0")
    assert find_data_dir(p, home) == new


@pytest.fixture
def data_dir(tmp_path):
    folder = tmp_path / "NCSOFT" / "WildStar"
    (folder / "AddonSaveData").mkdir(parents=True)
    return folder


def set_version(data_dir, version, author="Visner-org"):
    toc = data_dir / "Addons" / wildstar.ADDON / "toc.xml"
    toc.write_text(f'<Addon Name="{wildstar.ADDON}" Version="{version}" Author="{author}"/>')
    return toc


def test_addon_install_update_and_remove(data_dir, tmp_path):
    assert wildstar.addon_status(None) == wildstar.addon_status(tmp_path) == wildstar.NO_GAME
    assert wildstar.install_addon(tmp_path) and wildstar.addon_status(data_dir) == addon.MISSING
    wildstar.refresh_addon(data_dir)                       # only updates one that's there
    assert wildstar.addon_status(data_dir) == addon.MISSING
    assert wildstar.install_addon(data_dir) is None
    assert wildstar.addon_status(data_dir) == addon.INSTALLED
    installed = data_dir / "Addons" / "Journey"
    assert {f.name for f in installed.iterdir()} == {"toc.xml", "Journey.lua"}

    set_version(data_dir, "0.2.1")
    assert wildstar.addon_status(data_dir) == addon.OLD
    wildstar.refresh_addon(data_dir)
    assert wildstar.addon_status(data_dir) == addon.INSTALLED
    assert (installed / "toc.xml").read_bytes() == (wildstar.ADDON_SOURCE / "toc.xml").read_bytes()

    save(data_dir, NOTES)
    assert wildstar.remove_addon(data_dir) == installed and not installed.exists()
    assert wildstar.remove_addon(data_dir) is None and wildstar.read_notes(data_dir)[0]   # notes stay


def test_a_newer_addon_is_never_replaced(data_dir):
    wildstar.install_addon(data_dir)
    for newer in ("0.10.0", "1.0"):
        toc = set_version(data_dir, newer)
        assert wildstar.addon_status(data_dir) == addon.INSTALLED
        wildstar.refresh_addon(data_dir)
        assert wildstar.install_addon(data_dir) is None and f'"{newer}"' in toc.read_text()


def test_another_authors_addon_of_the_same_name_is_left_alone(data_dir, tmp_path, monkeypatch, capsys):
    wildstar.install_addon(data_dir)
    toc = set_version(data_dir, "0.0.1", author="Somebody")
    before = toc.read_text()
    assert wildstar.addon_status(data_dir) == wildstar.CLASH
    wildstar.refresh_addon(data_dir)
    assert "left alone" in wildstar.install_addon(data_dir)
    assert wildstar.remove_addon(data_dir) is None and toc.read_text() == before
    cli_config(tmp_path, monkeypatch, data_dir)
    assert cli.cmd_status(None) == 1 and "another add-on named" in capsys.readouterr().out
    set_version(data_dir, "0.0.1", author="Visner")        # ours, from before it came with the app
    assert wildstar.addon_status(data_dir) == addon.OLD


def test_the_apps_own_copy_of_the_addon_missing(data_dir, tmp_path, monkeypatch):
    wildstar.install_addon(data_dir)
    monkeypatch.setattr(wildstar, "ADDON_SOURCE", tmp_path / "gone")
    assert wildstar.addon_status(data_dir) == addon.INSTALLED


def test_a_folder_that_cant_be_read_isnt_it(data_dir, monkeypatch):
    def fail(self, **_):
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(Path, "exists", fail)
    assert not wildstar.is_data_dir(data_dir) and wildstar.addon_status(data_dir) == wildstar.NO_GAME


def test_the_addon_is_remembered_where_it_was_put(data_dir):
    assert wildstar.installed_in() == []
    wildstar.install_addon(data_dir)
    set_version(data_dir, "0.0.1")
    wildstar.install_addon(data_dir)
    assert wildstar.installed_in() == [data_dir]
    wildstar.INSTALLED_IN.write_text("{half")
    assert wildstar.installed_in() == []


# ── Cutting ──

def wildstar_cfg(tmp_path, data_dir, **options):
    data = config.load_raw(tmp_path / "missing.toml")
    (tmp_path / "logs").mkdir(exist_ok=True)
    data["paths"] = {"combat_log_dir": str(tmp_path / "logs"), "output_dir": str(tmp_path / "out")}
    data["wildstar"].update(enabled=bool(data_dir), data_dir=str(data_dir or ""), **options)
    return config.from_dict(data)


def recording(cfg, data=b"x" * 2_000_000):
    cfg.sessions_dir.mkdir(parents=True, exist_ok=True)
    rec = cfg.sessions_dir / "2026-12-27_17-53-00.mkv"
    rec.write_bytes(data)
    clips.mark_wildstar(rec)
    return rec


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")
def test_cuts_a_real_video(tmp_path, monkeypatch):
    save(tmp_path / "game", NOTES)
    cfg = wildstar_cfg(tmp_path, tmp_path / "game")
    cfg.sessions_dir.mkdir(parents=True)
    rec = cfg.sessions_dir / "2026-12-27_17-53-00.mkv"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:r=10:d=60",
                    "-g", "10", "-c:v", "mpeg4", str(rec)], check=True)
    os.utime(rec, (T + 40, T + 40))   # recorded from T - 20
    clips.mark_wildstar(rec)
    monkeypatch.setattr(clips, "MIN_RECORDING_BYTES", 1)
    handed = []

    monkeypatch.setattr(wildstar, "find_game", lambda: ("WildStar", "WildStar", 1))
    assert clips.process_pending(cfg, on_cut=handed.extend) == [] and rec.exists()   # still playing

    monkeypatch.setattr(wildstar, "find_game", lambda: None)
    [result] = clips.process_pending(cfg, on_cut=handed.extend)
    assert not result.problem
    [(_, clip)] = result.clips
    assert "Killed Virtual Eldan Defense Construct" in clip.name
    assert clips.media_length(clip) == pytest.approx(33, abs=2)   # 23 s, and 5 either side
    details = clips.read_sidecar(clip)
    assert details["game"] == "WildStar" and details["kind"] == "moment"
    assert details["run_offset"] == 5
    full = clips.read_sidecar(cfg.processed_dir / rec.name)
    assert "moments" not in full and full["marks"][0]["at"] == pytest.approx(43, abs=1)
    assert not rec.exists() and not clips.sidecar_path(rec).exists()
    assert handed == []   # never given to the after_clips command (an upload)


def fake_cutting(monkeypatch):
    monkeypatch.setattr(clips, "recording_span", lambda src: (T - 100, T + 100))
    monkeypatch.setattr(clips, "_try_cut", lambda cfg, src, a, b, run, *_: cfg.clips_dir / "x.mp4")


def test_after_clips_only_when_asked(tmp_path, data_dir, monkeypatch):
    save(data_dir, NOTES)
    fake_cutting(monkeypatch)
    for on in (False, True):
        cfg, handed = wildstar_cfg(tmp_path, data_dir, after_clips=on), []
        recording(cfg)
        [result] = clips.process_pending(cfg, on_cut=handed.extend, wait=False)
        assert len(result.clips) == 1 and bool(handed) == on


def test_turned_off_keeps_the_recording_and_on_again_cuts_it(tmp_path, data_dir, monkeypatch):
    save(data_dir, NOTES)
    fake_cutting(monkeypatch)
    off, on = wildstar_cfg(tmp_path, None), wildstar_cfg(tmp_path, data_dir)
    rec = recording(off)
    assert clips.process_pending(off, wait=False) == [] and rec.exists()
    assert clips.is_wildstar(rec) and clips.off_waiting(off) == {"WildStar": 1}
    assert clips.off_waiting(on) == {}
    [result] = clips.process_pending(on, wait=False)
    assert result.clips and not rec.exists()


def test_without_its_folder_or_notes(tmp_path, data_dir, monkeypatch):
    fake_cutting(monkeypatch)
    cfg = wildstar_cfg(tmp_path, tmp_path / "not mounted")
    rec = recording(cfg)
    [result] = clips.process_pending(cfg, wait=False)
    assert result.problem == "clip_failed" and rec.exists()   # tried again later
    cfg = wildstar_cfg(tmp_path, data_dir)
    save(data_dir, NOTES)
    notes_file = next(wildstar.notes_dir(data_dir).glob("*/*.xml"))
    whole = notes_file.read_text()
    notes_file.write_text(whole[:200])                      # half-written: tried again later
    [result] = clips.process_pending(cfg, wait=False)
    assert result.problem == "clip_failed" and rec.exists() and clips.is_wildstar(rec)
    notes_file.unlink()
    [result] = clips.process_pending(cfg, wait=False)
    assert result.problem == "no_combat_log" and "Journey" in result.detail
    assert clips.is_wildstar(cfg.processed_dir / rec.name) and not rec.exists()


def test_a_fight_over_two_recordings_gives_two_clips():
    [run] = wildstar.find_runs(notes(*NOTES), T - 100, T + 100)
    first, second = clips.clip_name(run, T - 100, T + 10), clips.clip_name(run, T + 12, T + 100)
    assert first == clips.clip_name(run, T - 100, T + 100) and "part from" not in first
    assert second.startswith(first.removesuffix(".mp4") + " (part from ")


def test_no_word_about_old_recordings_while_its_off(tmp_path, data_dir):
    off, on = wildstar_cfg(tmp_path, None), wildstar_cfg(tmp_path, data_dir)
    off.session_retention_days = on.session_retention_days = 3
    rec = recording(off)
    os.utime(rec, (1_000_000_000, 1_000_000_000))
    assert clips.stale_recordings(off) == [] and clips.stale_recordings(on) == [rec]


def test_the_report_shows_its_switches(tmp_path):
    cfg = tmp_path / "config.toml"
    data = config._merge(config.DEFAULTS, {})
    data["hooks"]["after_clips"] = "upload-to example"
    cfg.write_text(config.render(data))
    text = logs._config_text(cfg, [])
    assert "after_clips = false" in text and "after_clips = <set, removed>" in text
    assert "upload-to" not in text


# ── The service ──

GAME, WOW = ("WildStar", "WildStar", 50), ("Retail", "Wow.exe", 60)


def test_the_service_looks_for_it_only_when_on(make, monkeypatch, tmp_path):  # noqa: F811
    d, _, _ = make()
    running = types.SimpleNamespace(wow=None, ws=GAME)
    monkeypatch.setattr(daemon, "find_wow_process", lambda: running.wow)
    monkeypatch.setattr(wildstar, "find_game", lambda: running.ws)
    assert d.find_game() is None                 # off
    d.cfg.wildstar = True
    assert d.find_game() == GAME
    running.wow = WOW
    assert d.find_game() == WOW                  # both open: WoW
    d.session = daemon.Session("WildStar")
    assert d.find_game() == GAME                 # its session goes on
    d.session = daemon.Session("Retail")
    running.wow = None
    assert d.find_game() is None                 # WildStar can't carry on WoW's session


def test_a_session(make, data_dir):  # noqa: F811
    d, clock, _ = make()
    d.cfg.wildstar, d.cfg.wildstar_dir = True, data_dir
    wildstar.install_addon(data_dir)
    d.cfg.sessions_dir.mkdir(parents=True)   # the real recorder makes it
    d.start_session(*GAME)
    assert isinstance(d.recorder, FakeRecorder) and d.recorder.running
    assert clips.is_wildstar(d.recorder.file) and d.recorder.token.name == "wildstar-pick"
    clock.now += daemon.LOG_CHECK_AFTER + 100
    d.check_session(50)
    assert "combat_log_off" not in d.notifier.sent and not d.status.data["problem"]
    clips.sidecar_path(d.recorder.file).unlink()   # the next one may get the same second's name
    d.recorder.stop()
    d.session = None
    d.start_session(*WOW)
    assert d.recorder.token is None and not clips.is_wildstar(d.recorder.file)


def test_a_session_without_the_addon(make, data_dir):  # noqa: F811
    d, clock, _ = make()
    d.cfg.wildstar, d.cfg.wildstar_dir = True, data_dir
    d.cfg.sessions_dir.mkdir(parents=True)
    d.start_session(*GAME)
    clock.now += daemon.LOG_RECHECK_INTERVAL
    d.check_session(50)
    clock.now += daemon.LOG_RECHECK_INTERVAL
    d.check_session(50)
    assert d.notifier.sent.count("combat_log_off") == 1
    assert d.status.data["problem"] == daemon.NO_ADDON_PROBLEM
    wildstar.install_addon(data_dir)
    clock.now += daemon.LOG_RECHECK_INTERVAL
    d.check_session(50)
    assert not d.status.data["problem"]


def test_the_chat_cover_can_be_for_wow_only(make, data_dir):  # noqa: F811
    d, _, _ = make()
    d.cfg.wildstar, d.cfg.wildstar_dir, d.cfg.cover = True, data_dir, True
    d.cfg.sessions_dir.mkdir(parents=True)
    for on in (True, False):
        d.cfg.wildstar_cover = on
        d.start_session(*GAME)
        assert d.recorder.covering == on and not d.recorder.uncovered
        clips.sidecar_path(d.recorder.file).unlink(missing_ok=True)
        d.recorder.stop()
        d.session = None
    d.start_session(*WOW)
    assert d.recorder.covering                             # WoW's is as it was


def test_cutting_early_is_refused(tmp_path):
    status, control = tmp_path / "status.json", tmp_path / "control.json"
    s = state.Status(status)
    s.update(session_start=5.0, flavor="WildStar", state=state.RECORDING)
    assert state.game(s.data) == "WildStar"
    assert "when it closes" in state.request_cut(control, status) and not control.exists()
    assert state.request_pause(True, control, status) is None
    s.update(flavor="Retail")
    assert state.request_cut(control, status) is None


# ── The command line ──

def cli_config(tmp_path, monkeypatch, data_dir, enabled=True):
    data = config.load_raw(tmp_path / "missing.toml")
    (tmp_path / "logs").mkdir(exist_ok=True)
    data["paths"] = {"combat_log_dir": str(tmp_path / "logs"), "output_dir": str(tmp_path / "out")}
    data["wildstar"].update(enabled=enabled, data_dir=str(data_dir or ""))
    monkeypatch.setattr(config, "load", lambda: config.from_dict(data))


def test_install_addon_and_status(tmp_path, monkeypatch, data_dir, capsys):
    args = types.SimpleNamespace(wildstar=True)
    cli_config(tmp_path, monkeypatch, None, enabled=False)
    assert cli.cmd_install_addon(args) == 1 and "wasn't found" in capsys.readouterr().out
    monkeypatch.setattr(wildstar, "find_data_dir", lambda: data_dir)
    assert cli.cmd_install_addon(args) == 0
    out = capsys.readouterr().out
    assert f'data_dir = "{data_dir}"' in out and "/reloadui" in out

    cli_config(tmp_path, monkeypatch, data_dir)
    assert cli.cmd_install_addon(args) == 0 and "data_dir" not in capsys.readouterr().out
    cli.cmd_status(None)
    out = capsys.readouterr().out
    assert "WildStar : on" in out and "WildStar's" not in out
    wildstar.remove_addon(data_dir)
    assert cli.cmd_status(None) == 1 and "add-on isn't installed" in capsys.readouterr().out


def test_process_waits_while_it_runs(tmp_path, monkeypatch, data_dir, capsys):
    monkeypatch.setattr(cli, "find_wow", lambda: None)
    monkeypatch.setattr(wildstar, "find_game", lambda: GAME)
    cli_config(tmp_path, monkeypatch, data_dir)
    assert cli.cmd_process(None) == 1 and "WildStar is running" in capsys.readouterr().out


def test_its_screen_share_pick_is_its_own(tmp_path, monkeypatch):
    cfg = wildstar_cfg(tmp_path, tmp_path)
    r = recorder.Recorder(cfg)
    assert "-portal-session-token-filepath" not in r.command(tmp_path / "a.mkv")
    r.token = tmp_path / "pick"
    r.token.write_text("x")
    cmd = r.command(tmp_path / "a.mkv")
    assert cmd[cmd.index("-portal-session-token-filepath") + 1] == str(r.token)
    wow_pick = tmp_path / "wow"
    wow_pick.write_text("y")
    monkeypatch.setattr(recorder, "RESTORE_TOKENS", (wow_pick,))
    r.forget_pick()
    assert not r.token.exists() and wow_pick.exists()
    assert handoff.waiting() == []


def test_a_pick_the_flatpak_can_write(tmp_path, monkeypatch):
    own, flatpak = recorder.WILDSTAR_PICKS
    assert recorder.wildstar_pick(["/usr/bin/gpu-screen-recorder"]) == own
    assert recorder.wildstar_pick(["flatpak", "run", "--command=gpu-screen-recorder", "x"]) == flatpak
    wow = tmp_path / "wow"
    monkeypatch.setattr(recorder, "RESTORE_TOKENS", (wow,))

    def picked():
        for f in (own, flatpak, wow):
            f.parent.mkdir(exist_ok=True)
            f.write_text("x")
    r = recorder.Recorder(wildstar_cfg(tmp_path, tmp_path))
    picked()
    r.token = flatpak
    r.forget_pick()
    assert not own.exists() and not flatpak.exists() and wow.exists()
    picked()
    r.token = None
    r.forget_pick()
    assert own.exists() and flatpak.exists() and not wow.exists()
    picked()
    recorder.forget_pick()                                  # Settings: both games'
    assert not own.exists() and not flatpak.exists() and not wow.exists()


def test_marked_before_the_recorder_starts(make, data_dir, monkeypatch):  # noqa: F811
    d, _, _ = make()
    d.cfg.wildstar, d.cfg.wildstar_dir = True, data_dir
    start, marked = d.recorder.start, []
    monkeypatch.setattr(d.recorder, "start",
                        lambda path: (marked.append(clips.is_wildstar(path)), start(path))[1])
    d.start_session(*GAME)
    assert marked == [True] and clips.is_wildstar(d.recorder.file)
    clips.sidecar_path(d.recorder.file).unlink()
    d.recorder.stop()
    d.recorder.works, d.session = False, None
    d.start_session(*GAME)
    assert marked == [True, True] and not list(d.cfg.sessions_dir.iterdir())   # nothing left behind


def test_messages_leave_out_its_zones(make):  # noqa: F811
    from linux_wow_recorder.combatlog import Moment, Run
    d, _, _ = make()
    run = Run("Killed Yeti", 0, 9, "Somebody's Plot", result="moment", moments=[Moment("kill", 1, "Killed Yeti")])
    d.report([clips.SessionResult(Path("a.mkv"), [(run, Path("a.mp4"))], game="WildStar"),
              clips.SessionResult(Path("b.mkv"), [(run, Path("b.mp4"))])])
    assert d.notifier.texts[0].splitlines()[1:] == ["• Killed Yeti", "• Killed Yeti (Somebody's Plot)"]


def test_a_recording_that_cant_be_cut_is_told_once(make):  # noqa: F811
    d, _, _ = make()
    def results(name):
        return [clips.SessionResult(Path(name), problem="clip_failed", detail=f"`{name}` can't be cut",
                                    game="WildStar")]
    for name in ("a.mkv", "a.mkv", "b.mkv"):
        d.report(results(name))
    assert d.notifier.sent == ["clip_failed"] * 2


def test_trouble_with_its_folder_doesnt_stop_the_service(make, data_dir, monkeypatch):  # noqa: F811
    d, _, _ = make()
    d.cfg.wildstar, d.cfg.wildstar_dir = True, data_dir

    def fail(folder):
        raise OSError(107, "Transport endpoint is not connected")
    monkeypatch.setattr(wildstar, "refresh_addon", fail)
    monkeypatch.setattr(daemon.signal, "signal", lambda *_: None)
    monkeypatch.setattr(d, "start_cutting", lambda: None)
    monkeypatch.setattr(daemon, "find_wow", lambda: None)
    looked = []
    monkeypatch.setattr(d, "find_game", lambda: (looked.append(1), d._stop.set())[1])
    d.run()
    assert looked and d.status.data["state"] == state.STOPPED


def test_an_output_folder_that_cant_be_written_is_told(make, data_dir, monkeypatch):  # noqa: F811
    d, _, _ = make()
    d.cfg.wildstar, d.cfg.wildstar_dir = True, data_dir

    def fail(path):
        raise OSError(30, "Read-only file system")
    monkeypatch.setattr(daemon, "mark_wildstar", fail)
    d.start_session(*GAME)
    assert d.status.data["state"] == state.NOT_RECORDING and d.status.data["problem"]
    assert d.notifier.sent == ["recording_failed"] and not d.recorder.is_running()


# ── Dungeons ──

DUNGEON = [
    "1000000000;load;0.2.3", "1000000001;who;Me | Aurin | Stalker | Realm | level 20",
    "1000000002;zone;12 Thayd",
    "1000000100;world;changed", "1000000102;match;entered", "1000000103;zone;19 Stormtalon's Lair",
    "1000000120;foe;Raider id 1 type NonPlayer rank 1 level 20 health 1000", "1000000120;start;fight 1",
    "1000000130;kill;Raider by Me", "1000000130;end;fight 1 hits 4 damage 10",
    "1000000200;foe;Raider id 2 type NonPlayer rank 1 level 20 health 1000", "1000000200;start;fight 2",
    "1000000201;foe;Stormtalon id 3 type NonPlayer rank 5 level 20 health 9000",
    "1000000220;death;Me (me)", "1000000260;kill;Stormtalon by Me", "1000000261;end;fight 2 hits 4 damage 10",
    "1000000300;match;exited", "1000000301;world;changed", "1000000303;zone;12 Thayd",
    "1000000400;foe;Boar id 9 type NonPlayer rank 1 level 20 health 10", "1000000400;start;fight 3",
    "1000000405;kill;Boar by Me", "1000000405;end;fight 3 hits 1 damage 1",
]


def test_a_dungeon_is_one_run_with_its_tough_foes_and_deaths():
    [run] = wildstar.find_dungeons(notes(*DUNGEON), 0, 2e9)
    assert (run.name, run.label, run.kind) == ("Stormtalon's Lair", "Dungeon", "dungeon")
    assert (run.start, run.end) == (1000000100, 1000000300)
    assert [(e.name, e.killed) for e in run.encounters] == [("Stormtalon", True)]
    assert [(d.name, d.time) for d in run.deaths] == [("You", 1000000220)]
    # Its fights keep their own clips.
    assert len(wildstar.find_runs(notes(*DUNGEON), 0, 2e9)) == 3


def test_in_a_dungeon_only_bosses_and_deaths_stand_out():
    raider = "1000000140;foe;Raider id {} type NonPlayer rank 1 level 20 health 1000"
    pack = [raider.format(6), raider.format(7), "1000000140;start;fight 8", *["1000000145;kill;Raider by Me"] * 4, "1000000146;end;fight 8"]
    brute = ["1000000280;foe;Brute id 5 type NonPlayer rank 3 level 20 health 3500",   # no boss by its rank
             "1000000281;start;fight 9", "1000000290;end;fight 9"]
    found = notes(*DUNGEON[:10], *pack, *DUNGEON[10:16], *brute, *DUNGEON[16:])
    dungeons = wildstar.find_dungeons(found, 0, 2e9)
    assert [r.start for r in wildstar.find_runs(found, 0, 2e9, "best")] == [1000000140, 1000000200]
    assert [r.start for r in wildstar.find_runs(found, 0, 2e9, "best", dungeons)] == [1000000200, 1000000281]
    assert len(wildstar.find_runs(found, 0, 2e9, "all", dungeons)) == 4   # fights 1 and 8 share one


@pytest.mark.parametrize("change, found", [
    (lambda l: ";match;" not in l, [("Stormtalon's Lair", "Dungeon")]),         # told by its name
    (lambda l: "Stormtalon's" not in l, [("Dungeon or match", "Best guess")]),  # ... or the match
    (lambda l: "exited" not in l, [("Stormtalon's Lair", "Dungeon")]),          # ends at the loading screen
    (lambda l: ";match;" not in l and "Stormtalon's" not in l, []),
    (lambda l: ";start;" not in l, [])])                                       # no fight in it
def test_what_tells_a_dungeon(change, found):
    runs = wildstar.find_dungeons(notes(*filter(change, DUNGEON)), 0, 2e9)
    assert [(r.name, r.label) for r in runs] == found


def test_a_boss_that_vanished_isnt_called_not_killed():
    """The game doesn't always tell of a kill. A death in the fight says who won."""
    model = pytest.importorskip("linux_wow_recorder.gui.model")
    boss = {"name": "Alpha", "start": 10.0, "end": 30.0, "killed": False}
    clip = {"kind": "dungeon", "game": "WildStar", "encounters": [boss], "deaths": []}

    def ends(d):
        return ([(m.kind, m.text) for m in model.markers(d) if m.at == 30],
                [(s.kind, s.end) for s in model.boss_spans(d, 100)])
    assert ends(clip) == ([("pull", "Alpha fight over")], [("pull", 30.0)])
    [row] = model.event_rows(clip)
    assert row.detail == "fought for 0:20" and row.children[-1].text == "Fight over"
    lost = {**clip, "deaths": [{"name": "You", "at": 31.0}]}
    assert ends(lost) == ([("wipe", "Alpha not killed")], [("wipe", 30.0)])
    assert model.markers({**clip, "encounters": [{**boss, "killed": True}]})[-1].text == "Alpha killed"


def test_reloading_the_ui_in_a_dungeon_doesnt_split_it():
    lines = [*DUNGEON[:10], "1000000150;load;0.2.3", "1000000151;match;entered", *DUNGEON[10:]]
    [run] = wildstar.find_dungeons(notes(*lines), 0, 2e9)
    assert (run.start, run.end) == (1000000100, 1000000300)


# Protogames Academy, alone, 2026-12-28: a loading screen after each death, and no "match" notes.
ACADEMY = [
    "1000000000;load;0.2.3", "1000000001;zone;300 Sylvan Glade",
    "1000000012;world;changed", "1000000013;zone;4509 Protogames Academy",
    "1000000014;event-start;Protogames Academy", "1000000047;zone;4651 Basic Confrontation Zone",
    "1000000084;foe;Invulnotron id 1 type NonPlayer rank 5 level 10 health 9000", "1000000084;start;fight 1",
    "1000000151;death;Me (me)", "1000000151;foe-end;Invulnotron id 1 alive", "1000000151;end;fight 1 hits 0 damage 0",
    "1000000159;world;changed", "1000000162;event-start;Protogames Academy",
    "1000002119;foe;Invulnotron id 2 type NonPlayer rank 5 level 10 health 9000", "1000002119;start;fight 2",
    "1000002186;death;Me (me)", "1000002186;foe-end;Invulnotron id 2 alive", "1000002186;end;fight 2 hits 0 damage 0",
    "1000002195;world;changed", "1000002197;event-start;Protogames Academy",
    "1000003000;world;changed", "1000003005;zone;300 Sylvan Glade",
]


@pytest.mark.parametrize("matched", [False, True])
def test_dying_in_a_dungeon_doesnt_split_it(matched):
    lines = [*ACADEMY[:3], *["1000000012;match;entered"] * matched, *ACADEMY[3:]]
    [run] = wildstar.find_dungeons(notes(*lines), 0, 2e9)
    assert (run.name, run.start, run.end) == ("Protogames Academy", 1000000012, 1000003000)
    assert [d.time for d in run.deaths] == [1000000151, 1000002186]
    assert [(e.name, e.killed) for e in run.encounters] == [("Invulnotron", False)] * 2


@pytest.mark.parametrize("there, names", [
    (["1000002197;event-start;Skullcano"], ["Protogames Academy", "Skullcano"]),   # another dungeon
    (["1000002197;zone;300 Sylvan Glade", "1000002230;world;changed",              # out, and in again
      "1000002232;event-start;Protogames Academy"], ["Protogames Academy"] * 2),
    (["1000002270;event-start;Protogames Academy"], ["Protogames Academy"])])      # told too late
def test_leaving_a_dungeon_still_ends_it(there, names):
    fight = ["1000002300;foe;Foe id 3 type NonPlayer rank 1 level 10 health 10", "1000002300;start;fight 3",
             "1000002310;end;fight 3 hits 1 damage 1"]
    runs = wildstar.find_dungeons(notes(*ACADEMY[:19], *there, *fight, *ACADEMY[20:]), 0, 2e9)
    assert [r.name for r in runs] == names and runs[0].end == 1000002195


def test_a_wrong_dungeon_never_costs_a_fight(tmp_path, data_dir, monkeypatch):
    """Whatever the dungeon part does, every fight is cut."""
    moved = [f"{int(l.split(';', 1)[0]) + T - 1000000100};{l.split(';', 1)[1]}" for l in DUNGEON]
    save(data_dir, moved)
    fake_cutting(monkeypatch)
    cfg = wildstar_cfg(tmp_path, data_dir)
    recording(cfg)
    [result] = clips.process_pending(cfg, wait=False)
    kinds = [run.kind for run, _ in result.clips]
    assert kinds.count("dungeon") == 1 and len(kinds) >= 2
    fights = len(kinds) - 1

    def broken(*_):
        raise ValueError("a note nobody expected")
    monkeypatch.setattr(wildstar, "find_dungeons", broken)
    recording(cfg)
    [result] = clips.process_pending(cfg, wait=False)
    assert len(result.clips) == fights and not result.problem


# ── Only WildStar ──

def test_choosing_the_games(tmp_path):
    data = config.load_raw(tmp_path / "none.toml")
    assert config.game_choice(data) == config.WOW
    for choice in config.GAMES:
        config.choose_games(data, choice)
        assert config.game_choice(data) == choice
        config.save(data, tmp_path / "c.toml")
        assert config.game_choice(config.load_raw(tmp_path / "c.toml")) == choice


def test_an_old_config_works_as_before(tmp_path):
    old = tmp_path / "old.toml"
    old.write_text(f'[paths]\ncombat_log_dir = "{tmp_path}"\noutput_dir = "{tmp_path}"\n')
    cfg = config.load(old)
    assert cfg.wow and not cfg.wildstar and cfg.games == "WoW"
    old.write_text(old.read_text() + "[wildstar]\nenabled = true\n")
    cfg = config.load(old)
    assert cfg.wow and cfg.wildstar and not cfg.wildstar_only and cfg.games == "WoW and WildStar"


def test_the_daemon_for_wildstar_alone_never_looks_for_wow(tmp_path, data_dir, monkeypatch, make):  # noqa: F811
    d, _clock, _disk = make()
    d.cfg.wow, d.cfg.wildstar, d.cfg.combat_log_dir = False, True, None
    monkeypatch.setattr(daemon, "find_wow_process", lambda *a: pytest.fail("looked for WoW"))
    assert d.find_game() is None
    monkeypatch.setattr(wildstar, "find_game", lambda *_: ("WildStar", "WildStar", 7))
    assert d.find_game() == ("WildStar", "WildStar", 7)
    assert "WoW" not in d.watching
    from linux_wow_recorder.gui import model
    view = model.describe({"state": "waiting", "wow": False, "wildstar": True}, "active")
    assert view.title == "Waiting for WildStar"


# ── Its notes in a report ──

def test_a_report_names_nobody(tmp_path, data_dir, monkeypatch):
    save(data_dir, [*DUNGEON[:12],
                    "1000000202;foe;Rival id 7 type Player rank 1 level 20 health 900",
                    "1000000203;kill;Friend by Rival", "1000000204;death;Buddy",
                    '1000000205;shape;MatchEntered string:Rival, userdata:userdata: 00000003, number:7',
                    *DUNGEON[12:],
                    "1000000500;world;changed", "1000000501;zone;60 Buddy's Skyplot",
                    "1000000502;surprise;Buddy was here"], account="someone@example.com")
    monkeypatch.setattr(logs, "LOG_DIR", tmp_path / "logs")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "recorder.log").write_text(f"Cut Rival's clip to {tmp_path}/out/x.mp4\n")
    path = tmp_path / "config.toml"
    data = config.load_raw(path)
    config.choose_games(data, config.WILDSTAR)
    data["paths"]["output_dir"], data["wildstar"]["data_dir"] = str(tmp_path / "out"), str(data_dir)
    config.save(data, path)
    text = logs.write_report(tmp_path / "r", path, wildstar=True).read_text()
    for private in ("Rival", "Friend", "Buddy", "Me ", " Me", "example.com", "Skyplot", str(tmp_path),
                    str(Path.home()), "Aurin", "Realm", "00000003"):
        assert private not in text, private
    for kept in ("Stormtalon's Lair", "Stormtalon id 3", "match", "entered", "<you>", "rank 5"):
        assert kept in text, kept
    assert "Taken out: your characters' names" in text
    assert "Journey notes (min" not in logs.write_report(tmp_path / "r2", path).read_text()


@pytest.mark.parametrize("change", [
    # Left into housing in the same second as the match ended ...
    lambda l: [*l, "1000000300;match;exited", "1000000300;world;changed",
               "1000000300;zone;60 Bobby Friend's House"],
    # ... or the plot loaded shortly before it, with nothing the app knows in it.
    lambda l: ["1000000085;world;changed", "1000000086;zone;60 Bobby Friend's House", *l,
               "1000000300;match;exited"],
    # ... or a plot is what's noted inside.
    lambda l: [*l, "1000000150;zone;60 Bobby Friend's House", "1000000300;match;exited"]])
def test_a_housing_plots_name_gets_nowhere(change):
    found = notes(*change(["1000000100;match;entered",
                           "1000000120;foe;Raider id 1 type NonPlayer rank 1 level 20 health 1000",
                           "1000000120;start;fight 1", "1000000130;kill;Raider by Me",
                           "1000000130;end;fight 1 hits 4 damage 10"]))
    [run] = wildstar.find_dungeons(sorted(found, key=lambda n: n[0]), 0, 2e9)
    assert (run.name, run.label) == (wildstar.UNNAMED, wildstar.GUESS)
    text = "\n".join(wildstar.report_lines(found, 0, 2e9))
    assert "Bobby" not in text and "zone 60 (name left out)" in text


def test_a_report_hides_a_folder_with_the_users_name_in_it(tmp_path, monkeypatch):
    home = tmp_path / "home" / "alice"
    monkeypatch.setattr(logs, "_IDENTITY", [
        (re.compile(re.escape(str(home)) + r"(?=/|\b|$)"), "~"),
        (re.compile(r"(?<![\w.-])alice(?![\w-])", re.IGNORECASE), "<user>")])
    data_dir = home / "Secret Prefix" / "users" / "alice" / "WildStar"
    (data_dir / "AddonSaveData").mkdir(parents=True)
    monkeypatch.setattr(logs, "LOG_DIR", tmp_path / "logs")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "recorder.log").write_text(logs.clean(f"Reading {data_dir}/x\n"))
    data = config.load_raw(tmp_path / "none.toml")
    config.choose_games(data, config.WILDSTAR)
    data["paths"]["output_dir"], data["wildstar"]["data_dir"] = str(home / "Private Clips"), str(data_dir)
    config.save(data, tmp_path / "config.toml")
    text = logs.write_report(tmp_path / "r", tmp_path / "config.toml", wildstar=True).read_text()
    assert "Secret Prefix" not in text and "Private Clips" not in text and "alice" not in text
    assert "Reading <WildStar's folder>/x" in text


def test_a_dungeon_that_cant_be_cut_is_left_out_after_three_tries(tmp_path, data_dir, monkeypatch, caplog):
    save(data_dir, [f"{int(l.split(';', 1)[0]) + T - 1000000100};{l.split(';', 1)[1]}" for l in DUNGEON])
    monkeypatch.setattr(clips, "recording_span", lambda src: (T - 100, T + 400))
    monkeypatch.setattr(clips, "_try_cut", lambda cfg, src, a, b, run, *_:
                        None if run.kind else cfg.clips_dir / clips.clip_name(run, a, b))
    cfg = wildstar_cfg(tmp_path, data_dir)
    rec = recording(cfg)
    fights = []
    for _ in range(2):
        [result] = clips.process_pending(cfg, wait=False)
        fights += result.clips
        assert result.problem == "clip_failed" and rec.exists()
    stop = threading.Event()   # a try cut off by the service stopping doesn't count
    monkeypatch.setattr(clips, "_try_cut", lambda *_: stop.set())
    assert clips.process_recording(cfg, rec, stop).problem and rec.exists()
    monkeypatch.setattr(clips, "_try_cut", lambda *_: None)
    [result] = clips.process_pending(cfg, wait=False)
    assert not result.problem and not rec.exists() and len(fights) == 3
    assert (cfg.processed_dir / rec.name).exists() and "going on without it" in caplog.text
    assert clips.cleanup(cfg) == 0   # its retention starts now


def test_a_wow_recording_waits_for_its_moments_while_wow_is_off(tmp_path, data_dir, monkeypatch):
    cfg = wildstar_cfg(tmp_path, data_dir)
    cfg.processed_dir.mkdir(parents=True)
    rec = cfg.processed_dir / "old.mkv"
    rec.write_bytes(b"x")
    clips.write_sidecar(rec, {"moments": clips.MOMENTS_PENDING, "processed_at": 1000.0})
    os.utime(rec, (1000, 1000))
    cfg.wow = False
    assert clips.cleanup(cfg) == 0 and rec.exists()
    cfg.wow = True                    # on again, but being played: they aren't cut yet
    monkeypatch.setattr(clips, "find_wow", lambda: ("Retail", "Wow.exe"))
    assert clips.cleanup(cfg) == 0 and rec.exists()
    monkeypatch.setattr(clips, "find_wow", lambda: None)
    assert clips.cleanup(cfg) == 1 and not rec.exists()


def test_the_report_command_can_have_them(tmp_path, monkeypatch, capsys):
    asked = []
    monkeypatch.setattr(cli.logs, "setup", lambda *a, **k: None)
    monkeypatch.setattr(logs, "write_report",
                        lambda folder, **k: asked.append(k) or tmp_path / "report.txt")
    monkeypatch.setattr("sys.argv", ["linux-wow-recorder", "report", "--wildstar"])
    with pytest.raises(SystemExit) as done:
        cli.main()
    assert not done.value.code
    assert asked[0]["wildstar"] is True and "github.com" in capsys.readouterr().out


def test_the_addon_under_its_old_name(tmp_path):
    data_dir = tmp_path / "WildStar"
    old = data_dir / "Addons" / "FightNotes"
    old.mkdir(parents=True)
    (old / "toc.xml").write_text('<Addon Name="FightNotes" Version="0.3.0" Author="Visner-org"/>')
    saved = wildstar.notes_dir(data_dir) / "acct" / "FightNotes_0_Acct.xml"
    saved.parent.mkdir(parents=True)
    saved.write_text('<Document><N V="1798422800;zone;5 Here"/></Document>')
    assert wildstar.addon_status(data_dir) == addon.OLD
    wildstar.refresh_addon(data_dir)
    assert not old.exists() and wildstar.addon_status(data_dir) == addon.INSTALLED
    assert wildstar.read_notes(data_dir)[0]
