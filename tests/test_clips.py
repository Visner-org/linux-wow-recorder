import datetime
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import fcntl

from linux_wow_recorder import clips, config
from linux_wow_recorder.clips import (cleanup, clip_name, process_pending, read_sidecar, set_keep,
                                      stale_recordings)
from linux_wow_recorder.combatlog import Cast, Death, Dispel, EnemyCast, Hit, Run


def make_cfg(tmp_path, **storage):
    data = config.load_raw(tmp_path / "missing.toml")
    (tmp_path / "logs").mkdir()
    (tmp_path / "out").mkdir()
    data["paths"] = {"combat_log_dir": str(tmp_path / "logs"), "output_dir": str(tmp_path / "out")}
    data["storage"].update(storage)
    return config.from_dict(data)


def stamp(t: float) -> str:
    """A combat log timestamp in local time, like WoW writes without an offset."""
    dt = datetime.datetime.fromtimestamp(t)
    return f"{dt.month}/{dt.day}/{dt.year} {dt:%H:%M:%S}.000"


def test_clip_name_marks_partial_runs():
    t = datetime.datetime(2026, 10, 8, 19, 3).timestamp()
    run = Run("Kings' Rest", t, t + 1492, "+12 Completed", 1492.0)
    assert clip_name(run, t - 60, t + 3000) == "2026-10-08 19-03 Kings' Rest +12 Completed (24m52s).mp4"
    assert clip_name(run, t + 600, t + 3000).endswith("(24m52s) (part from 19-13-00).mp4")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_cuts_a_session_into_clips(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg.sessions_dir.mkdir()
    rec = cfg.sessions_dir / "2026-10-08_19-00-00.mkv"
    # A 5-minute recording, tiny and fast to make, big enough not to count as a failed start.
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10",
                    "-f", "lavfi", "-i", "sine", "-t", "300", "-c:v", "libx264", "-preset",
                    "ultrafast", "-g", "10", "-b:v", "500k", "-c:a", "aac", str(rec)], check=True)
    end = 1_800_000_000.0
    os.utime(rec, (end, end))
    start = end - 300

    # A +7 from 1 to 3 minutes into the recording.
    log = cfg.combat_log_dir / f"WoWCombatLog-{datetime.datetime.fromtimestamp(start - 600):%m%d%y_%H%M%S}.txt"
    log.write_text(
        f'{stamp(start + 50)}  ZONE_CHANGE,2290,"Mists of Tirna Scithe",8\n'
        f'{stamp(start + 60)}  CHALLENGE_MODE_START,"Mists of Tirna Scithe",2290,375,7,[10]\n'
        f'{stamp(start + 90)}  ENCOUNTER_START,2397,"Ingra Maloch",8,5,2290\n'
        f'{stamp(start + 100)}  UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,Player-1-A,"Tank-Realm-US",0x511,0x0,0\n'
        f'{stamp(start + 150)}  ENCOUNTER_END,2397,"Ingra Maloch",8,5,1,60000\n'
        f'{stamp(start + 180)}  CHALLENGE_MODE_END,2290,1,7,115000\n'
        f'{stamp(start + 95)}  SPELL_CAST_SUCCESS,Player-1-A,"Tank-Realm-US",0x511,0x0,'
        f'Creature-0-1,"Ingra Maloch",0xa48,0x0,53600,"Shield of the Righteous",0x2\n'
        f'{stamp(start + 96)}  SPELL_CAST_SUCCESS,Player-1-B,"Healer-Realm-US",0x512,0x0,'
        f'Player-1-A,"Tank-Realm-US",0x511,0x0,8936,"Regrowth",0x8\n'
        f'{stamp(start + 97)}  SPELL_CAST_START,Creature-0-1-2-3-164567-A,"Ingra Maloch",0x10a48,'
        f'0x0,0000000000000000,nil,0x80000000,0x80000000,328177,"Fungal Fortitude",0x8\n'
        f'{stamp(start + 98)}  SPELL_INTERRUPT,Player-1-A,"Tank-Realm-US",0x511,0x0,'
        f'Creature-0-1-2-3-164567-A,"Ingra Maloch",0x10a48,0x0,96231,"Rebuke",0x1,328177,'
        f'"Fungal Fortitude",8\n'
    )
    os.utime(log, (end, end))

    [result] = process_pending(cfg)
    assert result.problem is None
    [(run, clip)] = result.clips
    assert run.label == "+7 Completed"
    assert clip.name.endswith("Mists of Tirna Scithe +7 Completed (1m55s).mp4")
    duration = float(subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(clip)],
        capture_output=True, text=True).stdout)
    assert 140 <= duration <= 150   # 120 s run, 10 s before, 15 s after, keyframe slack
    head = clip.read_bytes()[:64]
    assert head[4:8] == b"ftyp" and head[36:40] == b"moov"   # index first, for web players
    details = read_sidecar(clip)
    assert details["dungeon"] == "Mists of Tirna Scithe" and details["level"] == 7
    assert details["result"] == "completed" and details["keep"] is False
    assert details["run_offset"] == 10   # the clip starts pad_before seconds before the run
    [boss] = details["encounters"]
    assert (boss["name"], boss["start"], boss["end"], boss["killed"]) == ("Ingra Maloch", 40, 100, True)
    assert details["deaths"] == [{"name": "Tank-Realm-US", "at": 50}]
    # The group's casts, the recording player (flagged as theirs) first.
    assert details["player"] == "Tank-Realm-US"
    assert details["casters"] == ["Tank-Realm-US", "Healer-Realm-US"]
    assert details["casts"] == [[45, 53600, 0], [46, 8936, 1]]
    # The enemies' casts, from when they began: this one kicked a second in.
    assert details["enemies"] == ["Ingra Maloch"]
    assert details["enemy_casts"] == [[47, 328177, 0, 1, "kicked", "Tank-Realm-US"]]
    assert details["spells"] == {"53600": "Shield of the Righteous", "8936": "Regrowth",
                                 "328177": "Fungal Fortitude"}
    # A picture for the clip browser, 20 s into the first pull.
    assert details["thumbnail"] == clip.with_suffix(".jpg").name
    assert clip.with_suffix(".jpg").read_bytes()[:2] == b"\xff\xd8"   # a JPEG
    assert not rec.exists() and (cfg.processed_dir / rec.name).exists()
    # The full recording's own details, for the clip browser's Full sessions.
    session = read_sidecar(cfg.processed_dir / rec.name)
    assert abs(session["recording_start"] - start) < 2 and 299 <= session["length"] <= 301
    [whole] = session["runs"]
    assert whole["dungeon"] == "Mists of Tirna Scithe" and abs(whole["run_offset"] - 60) < 2
    assert abs(whole["encounters"][0]["start"] - 90) < 2
    assert "casts" not in whole and [[round(c[0]), c[1]] for c in session["casts"]] == [[95, 53600], [96, 8936]]


def test_clip_name_of_a_raid_pull():
    t = datetime.datetime(2026, 10, 14, 20, 15).timestamp()
    run = Run("Vexie and the Geargrinders", t, t + 151, "LFR Wipe", result="wipe",
              raid="Liberation of Undermine", difficulty="LFR", pull=3)
    assert clip_name(run, t - 60, t + 3000) == (
        "2026-10-14 20-15 Vexie and the Geargrinders LFR Wipe pull 3 (2m31s).mp4")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_cuts_raid_pulls_into_clips(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg.sessions_dir.mkdir()
    rec = cfg.sessions_dir / "2026-10-14_20-00-00.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10",
                    "-t", "300", "-c:v", "libx264", "-preset", "ultrafast", "-g", "10", "-b:v",
                    "500k", str(rec)], check=True)
    end = 1_800_000_000.0
    os.utime(rec, (end, end))
    start = end - 300
    log = cfg.combat_log_dir / f"WoWCombatLog-{datetime.datetime.fromtimestamp(start - 600):%m%d%y_%H%M%S}.txt"
    log.write_text(
        f'{stamp(start + 10)}  ZONE_CHANGE,2769,"Liberation of Undermine",17\n'
        f'{stamp(start + 30)}  ENCOUNTER_START,3009,"Vexie and the Geargrinders",17,25,2769\n'
        f'{stamp(start + 60)}  UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,Player-1-A,"Tank-Realm-US",0x511,0x0,0\n'
        f'{stamp(start + 90)}  ENCOUNTER_END,3009,"Vexie and the Geargrinders",17,25,0,60000\n'
        f'{stamp(start + 150)}  ENCOUNTER_START,3009,"Vexie and the Geargrinders",17,25,2769\n'
        f'{stamp(start + 250)}  ENCOUNTER_END,3009,"Vexie and the Geargrinders",17,25,1,100000\n'
    )
    os.utime(log, (end, end))

    [result] = process_pending(cfg)
    assert result.problem is None
    assert [(run.label, run.pull) for run, _ in result.clips] == [("LFR Wipe", 1), ("LFR Kill", 2)]
    wipe, kill = (read_sidecar(clip) for _, clip in result.clips)
    assert wipe["dungeon"] == "Vexie and the Geargrinders" and wipe["kind"] == "raid"
    assert (wipe["raid"], wipe["difficulty"], wipe["pull"]) == ("Liberation of Undermine", "LFR", 1)
    assert wipe["result"] == "wipe" and wipe["deaths"] == [{"name": "Tank-Realm-US", "at": 40}]
    assert kill["result"] == "kill" and kill["encounters"][0]["killed"]
    assert result.clips[1][1].name.endswith("LFR Kill pull 2 (1m40s).mp4")


@pytest.mark.skipif(not shutil.which("ffprobe"), reason="needs ffprobe")
def test_no_combat_log(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg.sessions_dir.mkdir()
    rec = cfg.sessions_dir / "2026-10-08_19-00-00.mkv"
    rec.write_bytes(b"\0" * 2_000_000)   # unreadable, so its start comes from the name
    [result] = process_pending(cfg)
    assert result.problem == "no_combat_log"
    assert (cfg.processed_dir / rec.name).exists()
    assert read_sidecar(cfg.processed_dir / rec.name)["runs"] == []


def test_cleanup_keeps_clips_by_default(tmp_path):
    cfg = make_cfg(tmp_path, session_retention_days=3, clip_retention_days=0)
    old = 1_000_000_000
    for folder in (cfg.processed_dir, cfg.clips_dir):
        folder.mkdir()
        f = folder / "old.mp4"
        f.write_bytes(b"x")
        os.utime(f, (old, old))
    (cfg.output_dir / "users-own-file.txt").write_text("x")
    os.utime(cfg.output_dir / "users-own-file.txt", (old, old))

    assert cleanup(cfg) == 1
    assert not (cfg.processed_dir / "old.mp4").exists()
    assert (cfg.clips_dir / "old.mp4").exists()
    assert (cfg.output_dir / "users-own-file.txt").exists()


def test_cleanup_skips_kept_clips_and_takes_sidecars(tmp_path):
    cfg = make_cfg(tmp_path, clip_retention_days=7)
    cfg.clips_dir.mkdir()
    old = 1_000_000_000
    kept, expired = cfg.clips_dir / "kept.mp4", cfg.clips_dir / "expired.mp4"
    for clip in (kept, expired):
        clip.write_bytes(b"x")
        set_keep(clip, clip is kept)
        for f in (clip, clip.with_suffix(".json")):
            os.utime(f, (old, old))

    for clip in (kept, expired):
        clip.with_suffix(".jpg").write_bytes(b"x")
        os.utime(clip.with_suffix(".jpg"), (old, old))
    # Drawings go with their clip, made whenever; a highlight's are its own.
    drawings = ["kept 12m34s.png", "expired 0m05s.png", "expired 0m05s (2).png",
                "expired highlight 1m00s-2m00s 0m10s.png"]
    for name in drawings:
        (cfg.clips_dir / name).write_bytes(b"x")
    assert cleanup(cfg) == 1
    assert kept.exists() and kept.with_suffix(".json").exists() and kept.with_suffix(".jpg").exists()
    assert not expired.exists() and not expired.with_suffix(".json").exists()
    assert not expired.with_suffix(".jpg").exists()
    assert sorted(f.name for f in cfg.clips_dir.glob("*.png")) == [
        "expired highlight 1m00s-2m00s 0m10s.png", "kept 12m34s.png"]


def test_a_recordings_days_count_from_when_it_was_cut(tmp_path):
    cfg = make_cfg(tmp_path, session_retention_days=3)
    cfg.sessions_dir.mkdir()
    waited = cfg.sessions_dir / "waited.mkv"
    waited.write_bytes(b"x")
    os.utime(waited, (1_000_000_000, 1_000_000_000))
    clips._move_done(cfg, waited, {"length": 60.0})
    done = cfg.processed_dir / "waited.mkv"
    assert cleanup(cfg) == 0 and done.stat().st_mtime == 1_000_000_000
    clips.write_sidecar(done, {"processed_at": 1_000_000_100})
    assert cleanup(cfg) == 1 and not done.exists()


def test_cleanup_never_deletes_recordings_not_cut_yet(tmp_path):
    cfg = make_cfg(tmp_path, session_retention_days=3)
    cfg.sessions_dir.mkdir()
    old, new = cfg.sessions_dir / "old.mkv", cfg.sessions_dir / "new.mkv"
    for f in (old, new):
        f.write_bytes(b"x")
    os.utime(old, (1_000_000_000, 1_000_000_000))

    assert cleanup(cfg) == 0
    assert old.exists() and new.exists()
    assert stale_recordings(cfg) == [old]
    (tmp_path / "forever").mkdir()
    assert stale_recordings(make_cfg(tmp_path / "forever", session_retention_days=0)) == []


def test_thumbnail_time():
    from linux_wow_recorder.clips import thumbnail_time
    assert thumbnail_time({"encounters": [{"start": 40.0}], "clip_length": 500}) == 60.0
    assert thumbnail_time({"run_offset": 10.0, "clip_length": 500}) == 70.0
    assert thumbnail_time({"run_offset": 10.0, "clip_length": 30}) == 29.0   # within the clip


def test_a_cut_that_comes_out_short_fails_and_is_retried(tmp_path, monkeypatch, caplog):
    """ffmpeg takes a disk read error for the end of the recording and still exits 0."""
    from linux_wow_recorder import clips
    cfg = make_cfg(tmp_path)
    cfg.sessions_dir.mkdir()
    rec = cfg.sessions_dir / "2026-10-12_14-07-45.mkv"
    rec.write_bytes(b"\0" * 2_000_000)
    end = 1_800_000_000.0
    os.utime(rec, (end, end))
    start = end - 2557
    monkeypatch.setattr(clips, "recording_span", lambda path: (start, end))
    run = Run("Temple of Sethraliss", start + 415, start + 2081, "+10 Completed", 1666.7,
              level=10, result="completed")
    monkeypatch.setattr(clips, "combat_logs_between", lambda *a: [tmp_path / "log.txt"])
    monkeypatch.setattr(clips, "read_log_events", lambda logs: [])
    monkeypatch.setattr(clips, "read_casts", lambda logs: [])
    monkeypatch.setattr(clips, "find_runs", lambda events, minutes, raids: [run])

    def ffmpeg(cmd, **kw):
        Path(cmd[-1]).write_bytes(b"short")   # the .part file
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(clips.subprocess, "run", ffmpeg)
    monkeypatch.setattr(clips, "media_length", lambda path: 1133.1)   # of 1690 asked for

    [result] = process_pending(cfg)
    assert result.problem == "clip_failed" and result.clips == []
    assert list(cfg.clips_dir.iterdir()) == []         # no short clip, no .part left
    assert rec.exists()                                # stays in sessions/ for next time
    assert "came out short (1133 s of 1691 s)" in caplog.text


def test_a_cut_whose_index_doesnt_fit_is_cut_again_with_faststart(tmp_path, monkeypatch, caplog):
    from linux_wow_recorder import clips
    cfg = make_cfg(tmp_path)
    cfg.sessions_dir.mkdir()
    rec = cfg.sessions_dir / "2026-10-12_14-07-45.mkv"
    rec.write_bytes(b"\0" * 2_000_000)
    end = 1_800_000_000.0
    start = end - 2557
    monkeypatch.setattr(clips, "recording_span", lambda path: (start, end))
    run = Run("Temple of Sethraliss", start + 415, start + 2081, "+10 Completed", 1666.7,
              level=10, result="completed")
    monkeypatch.setattr(clips, "combat_logs_between", lambda *a: [tmp_path / "log.txt"])
    monkeypatch.setattr(clips, "read_log_events", lambda logs: [])
    monkeypatch.setattr(clips, "read_casts", lambda logs: [])
    monkeypatch.setattr(clips, "find_runs", lambda events, minutes, raids: [run])
    calls = []

    def ffmpeg(cmd, **kw):
        calls.append(cmd)
        if "-moov_size" in cmd:
            return subprocess.CompletedProcess(cmd, 234, "", "reserved_moov_size is too small")
        Path(cmd[-1]).write_bytes(b"clip")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(clips.subprocess, "run", ffmpeg)
    monkeypatch.setattr(clips, "media_length", lambda path: 1691.0)
    monkeypatch.setattr(clips, "make_thumbnail", lambda clip, details: None)

    [result] = process_pending(cfg)
    assert result.problem is None and len(result.clips) == 1
    assert ["-moov_size" in c for c in calls] == [True, False]
    assert "+faststart" in calls[1]
    assert "again with faststart" in caplog.text


def test_cleanup_takes_a_full_recordings_details_and_picture_and_skips_kept_ones(tmp_path):
    cfg = make_cfg(tmp_path, session_retention_days=3)
    cfg.processed_dir.mkdir()
    old = 1_000_000_000
    kept, expired = cfg.processed_dir / "kept.mkv", cfg.processed_dir / "expired.mkv"
    for rec in (kept, expired):
        rec.write_bytes(b"x")
        set_keep(rec, rec is kept)
        rec.with_suffix(".jpg").write_bytes(b"x")
        for f in (rec, rec.with_suffix(".json"), rec.with_suffix(".jpg")):
            os.utime(f, (old, old))
    assert cleanup(cfg) == 1
    assert kept.exists() and kept.with_suffix(".json").exists() and kept.with_suffix(".jpg").exists()
    assert not any(f.exists() for f in (expired, expired.with_suffix(".json"), expired.with_suffix(".jpg")))


def test_only_one_program_cuts_at_a_time(tmp_path):
    cfg = make_cfg(tmp_path)
    clips.CUT_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(clips.CUT_LOCK, "a") as other:
        fcntl.flock(other, fcntl.LOCK_EX)       # the service is cutting
        assert process_pending(cfg, wait=False) is None
    assert process_pending(cfg, wait=False) == []


def test_enemy_casts_in_a_clips_details(tmp_path):
    t = 1_800_000_000.0
    casts = [EnemyCast(t + 1, 1, "Earth Bolt", "Tender", 2.0),
             EnemyCast(t + 2, 2, "Shoot", "Striker"),
             EnemyCast(t + 3, 1, "Earth Bolt", "Tender", 1.5, "kicked", "Me-Realm-US"),
             EnemyCast(t + 4, 3, "Lightning Bolt", "Tender", result="kicked", kicker="Felhunter"),
             EnemyCast(t + 5, 1, "Earth Bolt", "Tender", result="stopped"),
             EnemyCast(t + 99, 2, "Shoot", "Striker")]   # after the clip
    d = clips.cast_details(casts, t, 30)
    assert d["enemies"] == ["Tender", "Striker"]   # by how much they cast
    assert d["enemy_casts"] == [[1.0, 1, 0, 2.0], [2.0, 2, 1], [3.0, 1, 0, 1.5, "kicked", "Me-Realm-US"],
                                [4.0, 3, 0, 0, "kicked", "Felhunter"], [5.0, 1, 0, 0, "stopped"]]
    assert d["spells"] == {"1": "Earth Bolt", "2": "Shoot", "3": "Lightning Bolt"}
    assert d["casters"] == [] and d["casts"] == []
    clips.write_sidecar(tmp_path / "c.mp4", d)
    text = (tmp_path / "c.json").read_text()
    assert '"enemy_casts": [[1.0,1,0,2.0],[2.0,2,1],' in text   # on one line
    assert read_sidecar(tmp_path / "c.mp4") == d


def test_add_casts_fills_in_older_clips(tmp_path):
    cfg = make_cfg(tmp_path)
    start = 1_800_000_000.0
    log = cfg.combat_log_dir / f"WoWCombatLog-{datetime.datetime.fromtimestamp(start - 600):%m%d%y_%H%M%S}.txt"
    log.write_text(
        f'{stamp(start + 5)}  SPELL_CAST_SUCCESS,Player-1-A,"Me-Realm-US",0x511,0x0,'
        f'0000000000000000,nil,0x80000000,0x80000000,1,"Judgment",0x2\n'
        f'{stamp(start + 50)}  SPELL_CAST_SUCCESS,Player-1-A,"Me-Realm-US",0x511,0x0,'
        f'0000000000000000,nil,0x80000000,0x80000000,2,"Consecration",0x2\n'
        f'{stamp(start + 8)}  SPELL_CAST_SUCCESS,Creature-0-1-2-3-4-5,"Mob",0xa48,0x0,'
        f'0000000000000000,nil,0x80000000,0x80000000,3,"Smash",0x1\n'
    )
    os.utime(log, (start + 100, start + 100))
    cfg.clips_dir.mkdir()
    cfg.processed_dir.mkdir()
    clips.write_sidecar(cfg.clips_dir / "old.mp4", {"clip_start": start, "clip_length": 30.0})
    clips.write_sidecar(cfg.clips_dir / "done.mp4", {"clip_start": start, "clip_length": 30.0,
                                                     "casts": [], "casters": []})
    clips.write_sidecar(cfg.clips_dir / "gone.mp4", {"clip_start": start - 90000,
                                                     "clip_length": 30.0})
    clips.write_sidecar(cfg.processed_dir / "rec.mkv", {"recording_start": start - 10,
                                                        "length": 100.0})
    # Cut by 1.2.0 to 1.3.3: the group's casts, no enemies' (gets them; its own casts stay)
    clips.write_sidecar(cfg.clips_dir / "group.mp4", {"clip_start": start, "clip_length": 30.0,
                                                      "casts": [[9.0, 7, 0]], "casters": ["X-R-US"],
                                                      "spells": {"7": "Kept"}})
    # and with its log gone: not counted as missing, it has the group's casts
    clips.write_sidecar(cfg.clips_dir / "group-gone.mp4", {"clip_start": start - 90000,
                                                           "clip_length": 30.0, "casters": []})
    assert clips.add_casts(cfg) == (4, 1)   # old, done (the enemies' only), rec, group
    group = read_sidecar(cfg.clips_dir / "group.mp4")
    assert group["casts"] == [[9.0, 7, 0]] and group["casters"] == ["X-R-US"]
    assert group["enemies"] == ["Mob"] and group["enemy_casts"] == [[8.0, 3, 0]]
    assert group["spells"] == {"7": "Kept", "3": "Smash"}
    assert "enemies" not in read_sidecar(cfg.clips_dir / "group-gone.mp4")
    assert clips.add_casts(cfg) == (0, 1)   # done once
    assert read_sidecar(cfg.clips_dir / "old.mp4")["casts"] == [[5.0, 1, 0]]
    assert '"casts": [[5.0,1,0]],' in (cfg.clips_dir / "old.json").read_text()   # one line
    assert read_sidecar(cfg.clips_dir / "done.mp4")["casts"] == []   # already read: kept
    assert "casts" not in read_sidecar(cfg.clips_dir / "gone.mp4")   # its log is gone
    session = read_sidecar(cfg.processed_dir / "rec.mkv")
    assert session["casts"] == [[15.0, 1, 0], [60.0, 2, 0]] and session["player"] == "Me-Realm-US"


def test_clearable_logs_keep_what_a_recording_or_wow_still_needs(tmp_path, monkeypatch):
    logs = tmp_path / "Logs"
    (logs / "archive").mkdir(parents=True)
    now = datetime.datetime(2026, 10, 26, 18, 0).timestamp()
    monkeypatch.setattr(clips.time, "time", lambda: now)

    def log(opened: datetime.datetime, last_write: float) -> Path:
        f = logs / f"WoWCombatLog-{opened:%m%d%y_%H%M%S}.txt"
        f.write_text("x")
        os.utime(f, (last_write, last_write))
        return f

    old = log(datetime.datetime(2026, 10, 25, 20, 0), now - 86400)
    waited_for = log(datetime.datetime(2026, 10, 26, 12, 0), now - 3 * 3600)
    open_now = log(datetime.datetime(2026, 10, 26, 16, 0), now - 60)   # WoW is writing it
    (logs / "archive" / "WoWCombatLog-102026_100000.txt").write_text("x")   # another addon's
    rec = tmp_path / "2026-10-26_12-30-00.mkv"   # waiting to be cut, 12:30 to 13:30
    rec.write_text("")
    os.utime(rec, (now - 4.5 * 3600, now - 4.5 * 3600))
    monkeypatch.setattr(clips, "recording_span", lambda p: (now - 5.5 * 3600, now - 4.5 * 3600))
    assert clips.combat_logs(logs) == [old, waited_for, open_now]
    assert clips.clearable_logs(logs, [rec]) == ([old], 2)
    assert clips.clearable_logs(logs, []) == ([old, waited_for], 1)
    assert clips.clearable_logs(None, []) == ([], 0)

    # A recording that can't be read (no ffprobe, a drive that hangs) keeps every log before it.
    def no_ffprobe(p):
        raise FileNotFoundError("ffprobe")

    def hangs(p):
        raise subprocess.TimeoutExpired("ffprobe", 120)
    for unreadable in (no_ffprobe, hangs):
        monkeypatch.setattr(clips, "recording_span", unreadable)
        assert clips.clearable_logs(logs, [rec]) == ([], 3)
    assert clips.clearable_logs(logs, [tmp_path / "moved.mkv"]) == ([old, waited_for], 1)

    # Sibling WoW clients' Logs folders (_forever_ beside _retail_) are included too.
    retail = tmp_path / "wow" / "_retail_" / "Logs"
    forever = tmp_path / "wow" / "_forever_" / "Logs"
    retail.mkdir(parents=True)
    forever.mkdir(parents=True)
    f_old = forever / "WoWCombatLog-102526_200000.txt"
    f_old.write_text("x")
    os.utime(f_old, (now - 86400, now - 86400))
    assert clips.clearable_logs(retail, []) == ([f_old], 0)


def test_key_rules_pick_which_keys_are_clipped(tmp_path):
    cfg = make_cfg(tmp_path)
    t = 1_800_000_000.0
    timed = Run("Ara-Kara", t, t + 1500, "+12 Timed", 1500.0, 12, result="completed",
                time_limit=1800)   # 5 minutes left
    over = Run("Ara-Kara", t, t + 2000, "+12 Over time", 2000.0, 12, result="completed",
               time_limit=1800)    # 3m20s over
    low = Run("Ara-Kara", t, t + 1500, "+4 Timed", 1500.0, 4, result="completed", time_limit=1800)
    gone = Run("Ara-Kara", t, t + 600, "+12 Abandoned", None, 12, result="abandoned")
    visit = Run("Ara-Kara", t, t + 600, "Heroic", result="heroic")
    assert all(clips.key_wanted(cfg, r) for r in (timed, over, low, gone, visit))
    cfg.key_min_level = 10
    assert not clips.key_wanted(cfg, low) and clips.key_wanted(cfg, timed)
    cfg.key_min_time_left = 0   # timed only
    assert clips.key_wanted(cfg, timed) and not clips.key_wanted(cfg, over)
    cfg.key_min_time_left, cfg.key_max_time_left = -5, 2   # close calls
    assert not clips.key_wanted(cfg, timed) and clips.key_wanted(cfg, over)
    assert clips.key_wanted(cfg, gone) and clips.key_wanted(cfg, visit)


def test_a_moment_clip_is_named_by_its_second_and_zone(tmp_path):
    cfg = make_cfg(tmp_path)
    t = datetime.datetime(2026, 11, 6, 16, 31, 29).timestamp()
    run = Run("Elite: Bristleback Chief", t, t, "Mulgore", result="moment",
              moments=[object()])
    assert clip_name(run, t - 600, t + 600) == "2026-11-06 16-31-29 Elite Bristleback Chief - Mulgore.mp4"
    assert clips.clip_window(cfg, t - 600, t + 600, run) == (570, 630)
    assert clips.clip_window(cfg, t - 10, t + 600, run) == (0, 40)   # the recording began late
    assert clips.clip_window(cfg, t + 1, t + 600, run) is None      # not in this recording
    # a string of kills: the name stays well inside a file name's 255 bytes
    run.name = " + ".join(f"Élite: Some Long Elite Mob Name {i}" for i in range(9))
    run.label = "A Very Long Zone Name " * 5
    name = clip_name(run, t - 600, t + 600)
    assert len(name.encode()) <= 200 and name.endswith(".mp4")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_moments_are_cut_once_wow_is_closed(tmp_path, monkeypatch):
    game = tmp_path / "wow" / "_retail_"
    (game / "Logs").mkdir(parents=True)
    saved = game / "WTF" / "Account" / "ACCOUNT" / "SavedVariables"
    saved.mkdir(parents=True)
    cfg = make_cfg(tmp_path)
    cfg.combat_log_dir = game / "Logs"
    cfg.sessions_dir.mkdir()
    rec = cfg.sessions_dir / "2026-11-06_16-00-00.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10",
                    "-f", "lavfi", "-i", "sine", "-t", "300", "-c:v", "libx264", "-preset",
                    "ultrafast", "-g", "10", "-b:v", "500k", "-c:a", "aac", str(rec)], check=True)
    end = 1_800_000_000.0
    os.utime(rec, (end, end))
    start = end - 300
    log = cfg.combat_log_dir / f"WoWCombatLog-{datetime.datetime.fromtimestamp(start - 600):%m%d%y_%H%M%S}.txt"
    chief = "Creature-0-1-1-1-3068-0000000001"
    log.write_text(
        f'{stamp(start + 10)}  ZONE_CHANGE,1,"Mulgore",0\n'
        f'{stamp(start + 60)}  UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,Player-1-A,'
        f'"Me-Realm-US",0x511,0x0,0\n'
        f'{stamp(start + 200)}  SWING_DAMAGE,Player-1-A,"Me-Realm-US",0x511,0x0,{chief},'
        f'"Bristleback Chief",0x10a48,0x0,10,0,-1\n'
        f'{stamp(start + 210)}  UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,{chief},'
        f'"Bristleback Chief",0x10a48,0x0,0\n')
    os.utime(log, (end, end))
    (saved / "LinuxWoWRecorder.lua").write_text(
        f'LinuxWoWRecorderDB = {{\n["elites"] = {{\n[3068] = "elite",\n}},\n'
        f'["levels"] = {{\n"{int(start + 230)}:12", -- [1]\n}},\n'
        f'["notes"] = {{\n"{int(start + 130)};mark;{int(start + 130)};Saved moment", -- [1]\n}},\n}}\n')

    monkeypatch.setattr(clips, "find_wow", lambda: "Retail")   # still playing: moments wait
    [result] = process_pending(cfg)
    assert result.clips == []
    assert read_sidecar(cfg.processed_dir / rec.name)["moments"] == "pending"

    monkeypatch.setattr(clips, "find_wow", lambda: None)
    [result] = process_pending(cfg)
    names = sorted(c.name for _, c in result.clips)
    assert len(names) == 3
    assert names.pop(1).endswith("Saved moment - Mulgore.mp4")   # though it isn't a setting
    assert names[0].endswith("Death - Mulgore.mp4")
    assert names[1].endswith("Elite Bristleback Chief + Level 12 - Mulgore.mp4")
    details = read_sidecar(cfg.clips_dir / names[1])
    assert details["kind"] == "moment" and details["zone"] == "Mulgore"
    assert [m["kind"] for m in details["moments"]] == ["elite", "level"]
    assert details["moments"][0]["at"] == 40   # the fight began 10 s earlier, moment_seconds into the clip
    assert "moments" not in read_sidecar(cfg.processed_dir / rec.name)
    session = read_sidecar(cfg.processed_dir / rec.name)
    assert [(m["kind"], round(m["at"])) for m in session["marks"]] == [("mark", 130)]
    assert process_pending(cfg) == []   # done: not cut again


def test_a_clips_details_say_what_killed_and_who_dispelled(tmp_path):
    start = 1_800_000_000.0
    killing = Hit(start + 49.9, "Tank-Realm-US", "Venom Leech", "Septic Spatter", 531886, 49103, killing=True)
    run = Run("Dungeon", start, start + 600, "+10 Completed", level=10, result="completed", deaths=[
        Death("Tank-Realm-US", start + 50, [Hit(start + 48, "Tank-Realm-US", "", "Falling", 900), killing]),
        Death("Healer-Realm-US", start + 60)])
    casts = [Cast(start + 5, 1, "Fireball", "Me-Realm-US", mine=True, result="stopped"),
             Cast(start + 9, 1, "Fireball", "Me-Realm-US", 2.5, mine=True),
             Dispel(start + 20, "Healer-Realm-US", 7, "Paralyzing Shots", "Tank-Realm-US")]
    details = clips.sidecar_for(run, start, 600, Path("rec.mkv"), casts)
    assert details["deaths"] == [
        {"name": "Tank-Realm-US", "at": 50.0, "hits": [
            {"at": -2.0, "by": "", "spell": "Falling", "amount": 900},
            {"at": -0.1, "by": "Venom Leech", "spell": "Septic Spatter", "amount": 531886,
             "killing": True}]},
        {"name": "Healer-Realm-US", "at": 60.0}]   # nothing hit them in the log: no hits
    assert details["casts"] == [[5.0, 1, 0, 0, "stopped"], [9.0, 1, 0, 2.5]]
    assert details["dispels"] == [[20.0, "Healer-Realm-US", 7, "Tank-Realm-US"]]
    assert details["spells"] == {"1": "Fireball", "7": "Paralyzing Shots"}
    clips.write_sidecar(tmp_path / "a.mp4", details)
    assert '"dispels": [[20.0,"Healer-Realm-US",7,"Tank-Realm-US"]],' in (tmp_path / "a.json").read_text()


def test_add_casts_adds_what_killed_and_the_dispels(tmp_path):
    cfg = make_cfg(tmp_path)
    start = 1_800_000_000.0
    log = cfg.combat_log_dir / f"WoWCombatLog-{datetime.datetime.fromtimestamp(start - 600):%m%d%y_%H%M%S}.txt"
    info = "Player-1-T,0000000000000000,100,200,1,2,3,4,0,5,6,7,1.0,2.0,2588,3.1,700"
    log.write_text(
        f'{stamp(start + 19)}  SPELL_DAMAGE,Creature-0-1-2-3-100-A,"Venom Leech",0xa48,0x0,Player-1-T,'
        f'"Tank-Realm-US",0x512,0x0,9,"Septic Spatter",0x8,{info},5000,5005,1200,8,0,0,0,nil,nil,nil,AOE\n'
        f'{stamp(start + 25)}  SPELL_DISPEL,Player-1-H,"Healer-Realm-US",0x512,0x0,Player-1-T,'
        f'"Tank-Realm-US",0x512,0x0,77130,"Purify Spirit",0x8,7,"Paralyzing Shots",8,DEBUFF\n')
    os.utime(log, (start + 100, start + 100))
    cfg.clips_dir.mkdir()
    cfg.processed_dir.mkdir()
    # Cut by 1.3.4: the casts and the enemies' are there and stay as they are
    clips.write_sidecar(cfg.clips_dir / "clip.mp4", {
        "clip_start": start, "clip_length": 30.0, "casters": ["X-R-US"], "casts": [[9.0, 5, 0]],
        "enemies": ["Old"], "enemy_casts": [[1.0, 6, 0]], "spells": {"5": "Kept", "6": "Theirs"},
        "deaths": [{"name": "Tank-Realm-US", "at": 20.0}, {"name": "Healer-Realm-US", "at": 21.0}]})
    clips.write_sidecar(cfg.processed_dir / "rec.mkv", {
        "recording_start": start - 10, "length": 100.0, "casters": [], "casts": [], "enemies": [],
        "enemy_casts": [], "runs": [{"deaths": [{"name": "Tank-Realm-US", "at": 30.0}]}]})
    assert clips.add_casts(cfg) == (2, 0)
    clip = read_sidecar(cfg.clips_dir / "clip.mp4")
    assert clip["deaths"] == [
        {"name": "Tank-Realm-US", "at": 20.0, "hits": [
            {"at": -1.0, "by": "Venom Leech", "spell": "Septic Spatter", "amount": 5000, "killing": True}]},
        {"name": "Healer-Realm-US", "at": 21.0}]
    assert clip["dispels"] == [[25.0, "Healer-Realm-US", 7, "Tank-Realm-US"]]
    assert clip["casts"] == [[9.0, 5, 0]] and clip["enemy_casts"] == [[1.0, 6, 0]]
    assert clip["spells"] == {"5": "Kept", "6": "Theirs", "7": "Paralyzing Shots"}
    session = read_sidecar(cfg.processed_dir / "rec.mkv")
    assert session["runs"][0]["deaths"][0]["hits"][0]["spell"] == "Septic Spatter"
    assert session["dispels"] == [[35.0, "Healer-Realm-US", 7, "Tank-Realm-US"]]
    assert clips.add_casts(cfg) == (0, 0)   # done once


def _one_run_recording(tmp_path, monkeypatch, runs=1):
    from linux_wow_recorder import clips
    cfg = make_cfg(tmp_path)
    cfg.sessions_dir.mkdir()
    rec = cfg.sessions_dir / "2026-10-12_14-07-45.mkv"
    rec.write_bytes(b"\0" * 2_000_000)
    end = 1_800_000_000.0
    start = end - 2557
    monkeypatch.setattr(clips, "recording_span", lambda path: (start, end))
    found = [Run("Temple of Sethraliss", start + 415 + i, start + 2081, "+10 Completed", 1666.7,
                 level=10, result="completed") for i in range(runs)]
    monkeypatch.setattr(clips, "combat_logs_between", lambda *a: [tmp_path / "log.txt"])
    monkeypatch.setattr(clips, "read_log_events", lambda logs: [])
    monkeypatch.setattr(clips, "read_casts", lambda logs: [])
    monkeypatch.setattr(clips, "find_runs", lambda events, minutes, raids: found)
    return cfg, rec


def test_a_cut_that_times_out_leaves_no_part_file(tmp_path, monkeypatch):
    from linux_wow_recorder import clips
    cfg, rec = _one_run_recording(tmp_path, monkeypatch)

    def ffmpeg(cmd, **kw):
        Path(cmd[-1]).write_bytes(b"half")
        raise subprocess.TimeoutExpired(cmd, 1800)
    monkeypatch.setattr(clips.subprocess, "run", ffmpeg)
    [result] = process_pending(cfg)
    assert result.problem == "clip_failed"
    assert list(cfg.clips_dir.iterdir()) == [] and rec.exists()


def test_stop_between_clips_leaves_the_recording_for_next_time(tmp_path, monkeypatch):
    import threading
    from linux_wow_recorder import clips
    cfg, rec = _one_run_recording(tmp_path, monkeypatch, runs=2)
    stop = threading.Event()
    cut = []

    def one_then_stop(*a, **k):
        cut.append(1)
        stop.set()
        return cfg.clips_dir / "a.mp4"
    monkeypatch.setattr(clips, "cut_clip", one_then_stop)
    [result] = process_pending(cfg, stop)
    assert len(cut) == 1 and rec.exists()


def test_old_part_files_go_when_a_cut_starts_new_ones_stay(tmp_path):
    cfg = make_cfg(tmp_path)
    cfg.clips_dir.mkdir(parents=True)
    old, new = cfg.clips_dir / "old.mp4.part", cfg.clips_dir / "copy.mp4.part"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    os.utime(old, (1_000_000_000, 1_000_000_000))
    process_pending(cfg)
    assert not old.exists() and new.exists()


def test_recording_span_ignores_a_duration_that_isnt_one(tmp_path, monkeypatch):
    from linux_wow_recorder import clips
    rec = tmp_path / "x.mkv"
    rec.write_bytes(b"")
    for out in ("nan", "inf", "-3", "0"):
        monkeypatch.setattr(clips.subprocess, "run",
                            lambda cmd, out=out, **kw: subprocess.CompletedProcess(cmd, 0, out, ""))
        assert clips.recording_span(rec) is None


def _two_keys(tmp_path, monkeypatch, fails):
    """A recording with a key called Good and one called Bad; cutting one in fails doesn't
    work. Returns the config, the recording and the names cut_clip was asked for."""
    cfg, rec = _one_run_recording(tmp_path, monkeypatch)
    start = 1_800_000_000.0 - 2557
    monkeypatch.setattr(clips, "find_runs", lambda *a: [
        Run(name, start + at, start + at + 300, "+10 Completed", 300, level=10, result="completed")
        for name, at in (("Good", 100), ("Bad", 900))])
    asked = []

    def cut(cfg, src, rec_start, rec_end, run, *rest):
        asked.append(run.name)
        if run.name in fails:
            raise subprocess.TimeoutExpired("ffmpeg", 1800)
        return cfg.clips_dir / clip_name(run, rec_start, rec_end)
    monkeypatch.setattr(clips, "cut_clip", cut)
    return cfg, rec, asked


def test_a_retry_cuts_only_the_clips_that_failed(tmp_path, monkeypatch):
    fails = {"Bad"}
    cfg, rec, asked = _two_keys(tmp_path, monkeypatch, fails)
    given = []

    def names(results):
        return [run.name for r in results for run, _ in r.clips]
    [first] = process_pending(cfg, on_cut=given.extend)
    assert names([first]) == ["Good"] and first.problem == "clip_failed" and rec.exists()
    [again] = process_pending(cfg, on_cut=given.extend)
    assert names([again]) == [] and again.problem == "clip_failed"
    fails.clear()
    [last] = process_pending(cfg, on_cut=given.extend)
    assert names([last]) == ["Bad"] and last.problem is None
    assert asked == ["Good", "Bad", "Bad", "Bad"] and len(given) == 2
    assert not rec.exists() and list(cfg.sessions_dir.iterdir()) == []
    details = read_sidecar(cfg.processed_dir / rec.name)
    assert [r["dungeon"] for r in details["runs"]] == ["Good", "Bad"]   # both in Full sessions


def test_clips_cut_before_a_stop_arent_cut_again(tmp_path, monkeypatch):
    import threading
    cfg, rec, asked = _two_keys(tmp_path, monkeypatch, set())
    stop = threading.Event()
    cut = clips.cut_clip

    def one_then_stop(*a):
        stop.set()
        return cut(*a)
    monkeypatch.setattr(clips, "cut_clip", one_then_stop)
    process_pending(cfg, stop)
    assert asked == ["Good"] and rec.exists()
    process_pending(cfg)
    assert asked == ["Good", "Bad"] and not rec.exists()


def test_a_moment_that_fails_doesnt_repeat_the_others(tmp_path, monkeypatch):
    from linux_wow_recorder.combatlog import Moment
    cfg = make_cfg(tmp_path)
    cfg.processed_dir.mkdir()
    rec = cfg.processed_dir / "2026-10-12_14-07-45.mkv"
    rec.write_bytes(b"x")
    start = 1_800_000_000.0
    clips.write_sidecar(rec, {"recording_start": start, "length": 600.0, "moments": "pending"})
    found = [Run(n, start + at, start + at + 20, "Mulgore",
                 moments=[Moment(start + at, "death", n)]) for n, at in
             (("Good", 100), ("Bad", 300))]
    monkeypatch.setattr(clips, "find_moments", lambda *a: found)
    monkeypatch.setattr(clips, "add_death_hits", lambda *a: None)
    fails, asked = {"Bad"}, []

    def cut(cfg, src, rec_start, rec_end, run, *rest):
        asked.append(run.name)
        return None if run.name in fails else cfg.clips_dir / clip_name(run, rec_start, rec_end)
    monkeypatch.setattr(clips, "cut_clip", cut)
    process_pending(cfg)
    fails.clear()
    process_pending(cfg)
    assert asked == ["Good", "Bad", "Bad"]
    assert not {"moments", "cut"} & set(read_sidecar(rec))


def test_cleanup_leaves_clips_after_clips_still_has_to_take(tmp_path, monkeypatch):
    from linux_wow_recorder import handoff
    monkeypatch.setattr(handoff, "WAITING_FILE", tmp_path / "after_clips.json")
    cfg = make_cfg(tmp_path, clip_retention_days=7)
    cfg.clips_dir.mkdir()
    waiting, taken = cfg.clips_dir / "waiting.mp4", cfg.clips_dir / "taken.mp4"
    for clip in (waiting, taken):
        clip.write_bytes(b"x")
        os.utime(clip, (1_000_000_000, 1_000_000_000))
    handoff.add([waiting])
    assert cleanup(cfg) == 1
    assert waiting.exists() and not taken.exists()
    handoff.done([waiting])
    assert cleanup(cfg) == 1 and not waiting.exists()


def test_notes_in_a_run_go_on_its_clips_timeline(tmp_path):
    from linux_wow_recorder.addon import Note
    cfg = make_cfg(tmp_path)
    cfg.clips_dir.mkdir(parents=True, exist_ok=True)
    rec = cfg.processed_dir / "2026-11-06_16-00-00.mkv"
    clip = {"recording": rec.name, "clip_start": 1000.0, "clip_length": 600.0}
    for name, details in (("a.mp4", clip), ("other.mp4", {**clip, "recording": "b.mkv"}),
                          ("moment.mp4", {**clip, "kind": "moment"}),
                          ("later.mp4", {**clip, "clip_start": 5000.0})):
        clips.write_sidecar(cfg.clips_dir / name, details)
    clips._mark_clips(cfg, rec, [Note(1100.0, "mark", 1100.0, "Saved moment")])
    assert read_sidecar(cfg.clips_dir / "a.mp4")["marks"] == [
        {"kind": "mark", "what": "Saved moment", "at": 100.0}]
    assert not any("marks" in read_sidecar(cfg.clips_dir / n)
                   for n in ("other.mp4", "moment.mp4", "later.mp4"))


def test_a_recording_stays_until_its_details_are_written(tmp_path, monkeypatch):
    """Moved without them, an old one would look overdue to cleanup() and be deleted."""
    cfg = make_cfg(tmp_path, session_retention_days=3)
    cfg.sessions_dir.mkdir(parents=True, exist_ok=True)
    rec = cfg.sessions_dir / "2026-01-01_10-00-00.mkv"
    rec.write_bytes(b"x")
    os.utime(rec, (1_000_000_000, 1_000_000_000))

    def full(*_):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(clips, "write_sidecar", full)
        with pytest.raises(OSError):
            clips._move_done(cfg, rec, {"runs": []})
    clips.cleanup(cfg)
    assert rec.exists()
    clips._move_done(cfg, rec, {"runs": []})
    clips.cleanup(cfg)
    assert (cfg.processed_dir / rec.name).exists() and not rec.exists()
