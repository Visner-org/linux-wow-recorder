"""A highlight: a stretch of a clip saved as a clip of its own, made when the user asks. The
video is stream-copied like the clips themselves, so it takes seconds and loses nothing; it
starts on the keyframe at or before the chosen start (a second or two early at most).

For sharing it can also be made to fit a size (a chat's upload limit) or tall for phones; that
means encoding the video again."""

from dataclasses import dataclass
from pathlib import Path

from . import tracks
from .clips import cut_command
from .hidechat import FFMPEG, encoders

MIN_SECONDS = 2.0   # shorter isn't worth a clip
SIZES = (0, 10, 25, 50, 100)   # MB to fit in; 0: a copy, as good as the clip
MIN_BITRATE = 300_000          # below this it's mush: too long for the size
TALL_BITRATE = 12_000_000      # a tall one without a size


def length_text(seconds: float) -> str:
    """"0m45s", the way clips' lengths are written."""
    m, s = divmod(int(round(seconds)), 60)
    return f"{m}m{s:02d}s"


@dataclass
class Shape:
    """How a highlight for sharing is encoded."""
    video: int            # bits/s
    audio: int
    lines: int            # its short side, px (1080 for 1920x1080 and for 1080x1920); 0: as it is
    fps: int = 0          # 0: as it is


def shape(seconds: float, megabytes: int, tall: bool, media: tracks.Media) -> Shape | None:
    """What fits: a smaller picture and fewer frames rather than a blurry big one. None if it's
    too long for the size."""
    source = media.bitrate or 20_000_000
    if not megabytes:
        return Shape(min(TALL_BITRATE, source), 160_000, 1080)
    total = megabytes * 8_000_000 * 0.94 / seconds   # room for the file's own index
    audio = (160_000 if total > 4e6 else 96_000 if total > 1e6 else 64_000) if media.tracks else 0
    if total - audio < MIN_BITRATE:
        return None
    video = int(min(total - audio, source))
    lines = 1440 if video >= 9e6 else 1080 if video >= 4e6 else 720 if video >= 1.1e6 else 480
    if tall:
        lines = min(lines, 1080)
    elif media.height and lines >= media.height:
        lines = 0
    return Shape(video, audio, lines, 30 if video < 3e6 and media.fps > 31 else 0)


def output_path(clip: Path, clips_dir: Path, start: float, end: float, megabytes: int = 0,
                tall: bool = False) -> Path:
    """Where the highlight goes: the clips folder, also for a clip in another folder (the app
    writes only in its own). The times keep two highlights of one clip apart."""
    kind = ", ".join([*(["tall"] if tall else []), *([f"{megabytes} MB"] if megabytes else [])])
    return clips_dir / (f"{clip.stem} highlight {length_text(start)}-{length_text(end)}"
                        + (f" ({kind})" if kind else "") + ".mp4")


def command(clip: Path, start: float, end: float, part: Path) -> list[str]:
    """ffmpeg copying start..end of clip into part. Highlights are short, so the index goes at
    the front with faststart (a second pass over a few MB)."""
    return cut_command(clip, start, end - start, part, faststart=True)


def mixed_command(clip: Path, start: float, end: float, part: Path, volumes: list[float]
                  ) -> list[str]:
    """command, with the sound tracks mixed into one at these volumes."""
    return [*FFMPEG, "-ss", f"{start:.3f}", "-i", str(clip), "-t", f"{end - start:.3f}",
            "-map", "0:v:0", "-c:v", "copy", *tracks.mix_args(len(volumes), volumes),
            "-movflags", "+faststart", "-f", "mp4", str(part)]


def share_commands(clip: Path, start: float, end: float, part: Path, how: Shape, tall: bool,
                   media: tracks.Media, volumes: list[float] | None = None) -> list[list[str]]:
    """ffmpeg commands making a highlight for sharing, to try in order until one works. The sound
    is one track: chats and phones play only the first."""
    filters = ["crop=trunc(ih*9/32)*2:ih"] if tall else []   # the middle: where your character is
    if how.lines:
        filters.append(f"scale={how.lines}:{round(how.lines * 8 / 9) * 2},setsar=1" if tall
                       else f"scale=-2:{how.lines}")
    if how.fps:
        filters.append(f"fps={how.fps}")
    filters.append("format=yuv420p")
    rate = ["-b:v", str(how.video), "-maxrate", str(int(how.video * 1.3)),
            "-bufsize", str(how.video * 2)]
    return [[*FFMPEG, *before, "-ss", f"{start:.3f}", "-i", str(clip), "-t", f"{end - start:.3f}",
             "-map", "0:v:0", *after,
             *tracks.mix_args(len(media.tracks), volumes, how.audio or 160_000),
             "-movflags", "+faststart", "-f", "mp4", str(part)]
            for before, after in encoders(",".join(filters), rate, "p5")]


def smaller(how: Shape, size: int, megabytes: int) -> Shape:
    """how, for another try after it came out `size` bytes, over the limit."""
    return Shape(max(MIN_BITRATE // 2, int(how.video * megabytes * 1e6 / size * 0.93)), how.audio,
                 how.lines, how.fps)


def details(clip_details: dict, source: Path, start: float, end: float,
            session: bool = False) -> dict:
    """The highlight's details: the clip's run, with only the bosses, deaths, lusts and casts
    inside start..end, their times counted from the highlight's start. A boss pull cut off at
    either end is kept, clamped to the highlight (still going at its end: no end, as in a
    clip). session: made from a full session, so it's listed there."""
    length = end - start

    def at(t: float | None) -> float | None:
        return round(t - start, 1) if t is not None and start <= t <= end else None

    encounters = []
    for e in clip_details.get("encounters") or []:
        e_end = e.get("end")
        if e["start"] > end or (e_end is not None and e_end < start):
            continue
        encounters.append({**e, "start": round(max(0.0, e["start"] - start), 1),
                           "end": at(e_end)})
    deaths = [{**d, "at": at(d["at"])} for d in clip_details.get("deaths") or []
              if at(d["at"]) is not None]
    lusts = [{**l, "at": at(l["at"])} for l in clip_details.get("lusts") or []
             if at(l["at"]) is not None]
    casts = [[at(c[0]), *c[1:]] for c in clip_details.get("casts") or []
             if at(c[0]) is not None]
    enemy_casts = [[at(c[0]), *c[1:]] for c in clip_details.get("enemy_casts") or []
                   if at(c[0]) is not None]
    dispels = [[at(c[0]), *c[1:]] for c in clip_details.get("dispels") or []
               if at(c[0]) is not None]
    marks = [{**m, "at": at(m["at"])} for m in clip_details.get("marks") or []
             if at(m["at"]) is not None]
    used = {c[1] for c in casts + enemy_casts} | {c[2] for c in dispels}
    copy = {k: v for k, v in clip_details.items() if k not in ("thumbnail", "run_offset")}
    copy.update({
        "clip_start": (clip_details.get("clip_start") or 0) + start,
        "clip_length": round(length, 1),
        "encounters": encounters,
        "deaths": deaths,
        "lusts": lusts,
        **({"marks": marks} if "marks" in clip_details else {}),
        **({"casts": casts} if "casts" in clip_details else {}),
        **({"enemy_casts": enemy_casts} if "enemy_casts" in clip_details else {}),
        **({"dispels": dispels} if "dispels" in clip_details else {}),
        **({"spells": {k: v for k, v in (clip_details.get("spells") or {}).items()
                       if int(k) in used}}
           if "casts" in clip_details or "enemy_casts" in clip_details else {}),
        "deaths_total": len(deaths),
        "bosses_killed": sum(1 for e in encounters if e.get("killed") and e.get("end") is not None),
        "keep": False,
        "highlight": {"of": source.name, "start": round(start, 1), "end": round(end, 1),
                      "length": length_text(length), **({"session": True} if session else {})},
    })
    offset = at(clip_details.get("run_offset"))
    if offset is not None:
        copy["run_offset"] = offset   # the run starts inside the highlight
    return copy
