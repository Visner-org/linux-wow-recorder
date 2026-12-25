import shutil
import subprocess
from pathlib import Path

import pytest

from linux_wow_recorder import highlight, tracks
from linux_wow_recorder.clips import media_length

DETAILS = {
    "dungeon": "Ara-Kara, City of Echoes", "label": "+10 Completed", "run_length": "24m00s",
    "clip_start": 1000.0, "clip_length": 1500.0, "run_offset": 30.0, "thumbnail": "a.jpg",
    "keep": True, "deaths_total": 3, "bosses_killed": 3,
    "encounters": [{"name": "Avanoxx", "start": 100.0, "end": 200.0, "killed": True},
                   {"name": "Anub'zekt", "start": 400.0, "end": 520.0, "killed": False},
                   {"name": "Ki'katal", "start": 900.0, "end": 1000.0, "killed": True}],
    "deaths": [{"name": "A", "at": 150.0}, {"name": "B", "at": 450.0}, {"name": "C", "at": 950.0}],
    "lusts": [{"name": "Bloodlust", "caster": "S", "at": 101.0}],
    "player": "Me-Realm-US", "casters": ["Me-Realm-US"],
    "casts": [[100.0, 1, 0], [130.0, 2, 0, 1.5], [500.0, 1, 0]],
    "spells": {"1": "Judgment", "2": "Flash of Light", "3": "Web Bolt", "4": "Slam"},
    "enemies": ["Avanoxx", "Spider"],
    "enemy_casts": [[110.0, 3, 1, 1.0, "kicked", "Me-Realm-US"], [700.0, 4, 0]],
}


def test_a_highlight_keeps_only_what_happens_inside_it():
    d = highlight.details(DETAILS, Path("a.mp4"), 120.0, 460.0)
    assert d["clip_start"] == 1120.0 and d["clip_length"] == 340.0
    # Avanoxx was pulled before the highlight starts: clamped to its start. Anub'zekt is still
    # going at its end: no end, like a pull still going when a clip ends.
    assert d["encounters"] == [{"name": "Avanoxx", "start": 0.0, "end": 80.0, "killed": True},
                               {"name": "Anub'zekt", "start": 280.0, "end": None, "killed": False}]
    assert d["deaths"] == [{"name": "A", "at": 30.0}, {"name": "B", "at": 330.0}]
    assert d["lusts"] == [] and d["deaths_total"] == 2 and d["bosses_killed"] == 1
    assert "run_offset" not in d and "thumbnail" not in d and d["keep"] is False
    assert d["highlight"] == {"of": "a.mp4", "start": 120.0, "end": 460.0, "length": "5m40s"}
    assert d["label"] == "+10 Completed" and d["run_length"] == "24m00s"   # still the run's
    assert d["casts"] == [[10.0, 2, 0, 1.5]]
    assert d["enemy_casts"] == []   # the kicked cast began before the highlight
    assert d["spells"] == {"2": "Flash of Light"} and d["enemies"] == ["Avanoxx", "Spider"]
    d = highlight.details(DETAILS, Path("a.mp4"), 100.0, 460.0)
    assert d["enemy_casts"] == [[10.0, 3, 1, 1.0, "kicked", "Me-Realm-US"]]
    assert d["spells"] == {"1": "Judgment", "2": "Flash of Light", "3": "Web Bolt"}
    assert d["casters"] == ["Me-Realm-US"]


def test_a_highlight_of_a_full_session_says_so():
    assert highlight.details(DETAILS, Path("a.mkv"), 20.0, 60.0, session=True)["highlight"]["session"]


def test_the_run_start_stays_when_its_inside():
    assert highlight.details(DETAILS, Path("a.mp4"), 20.0, 60.0)["run_offset"] == 10.0


def test_highlights_go_in_the_clips_folder(tmp_path):
    clip = tmp_path / "elsewhere" / "2026-10-21 21-07 Ruby Life Pools +13 Timed (26m45s).mp4"
    clips = tmp_path / "clips"
    assert highlight.output_path(clip, clips, 723.4, 768.9) == \
        clips / "2026-10-21 21-07 Ruby Life Pools +13 Timed (26m45s) highlight 12m03s-12m49s.mp4"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_the_command_copies_the_stretch(tmp_path):
    clip, part = tmp_path / "a.mp4", tmp_path / "b.mp4.part"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=160x90:rate=10",
                    "-t", "10", "-g", "10", "-pix_fmt", "yuv420p", "-f", "mp4", str(clip)], check=True)
    subprocess.run(highlight.command(clip, 3.0, 7.0, part), check=True)
    assert 3.5 <= media_length(part) <= 5.5   # from the keyframe at or before 3 s


def test_a_highlight_keeps_its_dispels_and_a_deaths_hits():
    base = {**DETAILS, "dispels": [[125.0, "H", 2, "A"], [600.0, "H", 4, "B"]],
            "deaths": [{"name": "A", "at": 150.0, "hits": [{"at": -0.5, "spell": "Slam", "amount": 9}]}]}
    d = highlight.details(base, Path("a.mp4"), 120.0, 460.0)
    assert d["dispels"] == [[5.0, "H", 2, "A"]] and "2" in d["spells"]
    assert d["deaths"] == [{"name": "A", "at": 30.0, "hits": [{"at": -0.5, "spell": "Slam", "amount": 9}]}]
    assert "dispels" not in highlight.details(DETAILS, Path("a.mp4"), 120.0, 460.0)   # add-casts can


def test_marks_go_along():
    d = highlight.details({**DETAILS, "marks": [{"kind": "mark", "what": "x", "at": 130.0},
                                                {"kind": "mark", "what": "y", "at": 900.0}]},
                          Path("a.mp4"), 120.0, 460.0)
    assert d["marks"] == [{"kind": "mark", "what": "x", "at": 10.0}]


def test_what_fits_a_size():
    media = tracks.Media(1440, 60.0, 20_000_000, ["WoW"])
    short, minute = (highlight.shape(s, 10, False, media) for s in (10, 60))
    assert short.lines > minute.lines and minute.fps == 30
    for how, seconds in ((short, 10), (minute, 60)):
        assert (how.video + how.audio) * seconds / 8 < 10_000_000
    assert highlight.shape(600, 10, False, media) is None      # mush
    assert highlight.shape(600, 100, False, media)
    assert highlight.shape(60, 0, True, media).lines == 1080   # tall alone: no size
    small = tracks.Media(180, 30.0, 4000, [])
    assert highlight.shape(5, 10, False, small).lines == 0     # never made bigger
    assert highlight.smaller(short, 11_000_000, 10).video < short.video * 10 / 11
    assert highlight.output_path(Path("a.mp4"), Path("c"), 1, 5, 10, True).name == \
        "a highlight 0m01s-0m05s (tall, 10 MB).mp4"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_for_sharing_its_small_tall_and_has_one_sound_track(tmp_path):
    clip, part = tmp_path / "a.mp4", tmp_path / "b.part"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=640x360:rate=30",
                    "-f", "lavfi", "-i", "sine", "-f", "lavfi", "-i", "sine=880", "-map", "0",
                    "-map", "1", "-map", "2", "-t", "6", "-pix_fmt", "yuv420p", str(clip)], check=True)
    media = tracks.probe(clip)
    assert media.height == 360 and len(media.tracks) == 2
    how = highlight.Shape(500_000, 64_000, 360)
    done = [cmd for cmd in highlight.share_commands(clip, 1, 5, part, how, True, media, [1.0, 0.2])
            if subprocess.run(cmd, capture_output=True).returncode == 0][:1]
    if not done:
        pytest.skip("no H.264 encoder here")
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
                          "-of", "csv=p=0", str(part)], capture_output=True, text=True).stdout.split()
    assert out == ["video,360,640", "audio"] and 3.8 <= media_length(part) <= 4.3
    subprocess.run(highlight.mixed_command(clip, 1, 5, part, [0.5, 1.0]), check=True,
                   capture_output=True)
    assert len(tracks.probe(part).tracks) == 1
