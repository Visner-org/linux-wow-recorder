"""A clip's sound tracks (WoW, microphone, Discord, ...): what they're called, and mixing them
into one, each at its own volume."""

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Media:
    """What ffprobe says about a clip."""
    height: int = 0
    fps: float = 0.0
    bitrate: int = 0                                    # the video's, bits/s; 0 if not known
    tracks: list[str] = field(default_factory=list)     # each sound track's name (label)


def label(name: str, number: int) -> str:
    """gpu-screen-recorder's name for a track ("Applications: Wow.exe, World of Warcraft",
    "Devices: Default input") as people know it; "Track 2" for one without a name."""
    sources = [s.strip() for s in re.sub(r"^\w+:", "", name).split(",") if s.strip()]
    known = {"default output": "Desktop", "default input": "Microphone",
             "default_output": "Desktop", "default_input": "Microphone"}
    found = []
    for s in sources:
        text = ("WoW" if s.lower() == "world of warcraft" or re.fullmatch(r"wow\w*\.exe", s, re.I)
                else known.get(s.lower(), s[:1].upper() + s[1:]))
        if text not in found:
            found.append(text)
    return " + ".join(found) or f"Track {number}"


def probe_command(clip: Path) -> list[str]:
    return ["ffprobe", "-v", "error", "-show_entries",
            "stream=codec_type,height,bit_rate,avg_frame_rate:stream_tags=title,name:"
            "format=bit_rate", "-of", "json", str(clip)]


def parse_probe(text: str) -> Media:
    media = Media()
    try:
        data = json.loads(text)
        streams = data.get("streams") or []
    except (ValueError, AttributeError):
        return media
    for s in streams:
        if s.get("codec_type") == "audio":
            tags = s.get("tags") or {}
            media.tracks.append(label(tags.get("title") or tags.get("name") or "",
                                      len(media.tracks) + 1))
        elif s.get("codec_type") == "video" and not media.height:
            media.height = int(s.get("height") or 0)
            try:
                num, den = map(int, str(s.get("avg_frame_rate")).split("/"))
                media.fps = num / den if den else 0.0
            except ValueError:
                pass
            media.bitrate = int(s.get("bit_rate") or (data.get("format") or {}).get("bit_rate") or 0)
    return media


def probe(clip: Path) -> Media:
    try:
        return parse_probe(subprocess.run(probe_command(clip), capture_output=True, text=True,
                                          timeout=60).stdout)
    except (OSError, subprocess.TimeoutExpired):
        return Media()


def mix_args(count: int, volumes: list[float] | None = None, bitrate: int = 160_000) -> list[str]:
    """ffmpeg's arguments for one sound track made of the clip's `count`, each at its volume
    (0 to 1; None: all as they are). No tracks: none."""
    if not count:
        return []
    levels = [*(volumes or []), *[1.0] * count][:count]
    parts = [f"[0:a:{i}]volume={v:.3f}[a{i}]" for i, v in enumerate(levels)]
    if count == 1:
        graph = f"[0:a:0]volume={levels[0]:.3f}[a]"
    else:   # normalize=0: as loud as they were, not each turned down
        graph = ";".join(parts) + ";" + "".join(f"[a{i}]" for i in range(count)) \
            + f"amix=inputs={count}:normalize=0[a]"
    return ["-filter_complex", graph, "-map", "[a]", "-c:a", "aac", "-b:a", str(bitrate)]
