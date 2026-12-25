"""Covers the chat (or anything else) while recording: gpu-screen-recorder loads a small plugin
(cover.c) that draws black boxes, or a picture, over the video before it's encoded. The packages
ship it built (build_library, tools/build-cover.sh); run from source, it's built on first use
when there's a C compiler. The Flatpak recorder can't load it."""

import logging
import os
import platform
import re
import shutil
import struct
import subprocess
from pathlib import Path

from ..config import STATE_DIR, Config
from ..hidechat import Box, box_text, clamp

log = logging.getLogger(__name__)

SOURCE = Path(__file__).parent / "cover.c"
MAX_BOXES = 8            # cover.c's
PICTURE_SIZE = 1024      # px: the longest side the picture is kept at
_PAM = re.compile(rb"P7\nWIDTH (\d+)\nHEIGHT (\d+)\nDEPTH 4\n.*?ENDHDR\n", re.S)


def library_name() -> str:
    return f"cover-{platform.machine()}.so"


def boxes(texts: list[str]) -> list[Box]:
    """The config's cover_boxes ("x,y,w,h" as fractions of the picture); wrong ones are left
    out."""
    found = []
    for text in texts:
        try:
            values = [float(v) for v in str(text).split(",")]
        except ValueError:
            continue
        if len(values) == 4 and all(abs(v) <= 10 for v in values):   # not nan or inf either
            found.append(clamp(tuple(values)))
    return found[:MAX_BOXES]


def box_texts(found: list[Box]) -> list[str]:
    return [box_text(b) for b in found[:MAX_BOXES]]


def build_library(out: Path) -> bool:
    """Compiles cover.c into out. False without a C compiler, or if it fails."""
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if not cc:
        return False
    out.parent.mkdir(parents=True, exist_ok=True)
    part = out.with_name(out.name + ".part")
    try:
        result = subprocess.run([cc, "-std=c11", "-O2", "-shared", "-fPIC", "-Wall", "-s",
                                 str(SOURCE), "-o", str(part), "-ldl"],
                                capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning(f"Couldn't build the chat cover: {e}")
        return False
    if result.returncode:
        log.warning(f"Couldn't build the chat cover:\n{result.stderr.strip()}")
        part.unlink(missing_ok=True)
        return False
    part.replace(out)
    return True


def library() -> Path | None:
    """The built plugin: the package's, or one built here (again when cover.c is newer)."""
    shipped = SOURCE.with_name(library_name())
    if shipped.exists():
        return shipped
    own = STATE_DIR / library_name()
    try:
        if own.stat().st_mtime >= SOURCE.stat().st_mtime:
            return own
    except OSError:
        pass
    return own if build_library(own) else None


def unavailable(command: list[str]) -> str | None:
    """Why this recorder command can't cover the chat, in a few words; None if it can."""
    if any(Path(part).name == "flatpak" for part in command):
        return "Not with the recorder's Flatpak"
    if library() is None:
        return "Needs a C compiler (gcc)"
    return None


def picture_data(picture: Path) -> bytes | None:
    """The picture as cover.c reads it, or None if ffmpeg can't open it."""
    side = PICTURE_SIZE
    scale = (f"scale=w='min({side},iw)':h='min({side},ih)':force_original_aspect_ratio=decrease,"
             "format=gbrap,premultiply=inplace=1,format=rgb24")   # see-through parts go black
    try:
        out = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(picture),
                              "-frames:v", "1", "-vf", scale, "-pix_fmt", "rgba", "-c:v", "pam",
                              "-f", "image2pipe", "-"], capture_output=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = _PAM.match(out)
    if not m:
        return None
    w, h = int(m[1]), int(m[2])
    pixels = out[m.end():]
    return b"LWRI" + struct.pack("<II", w, h) + pixels if len(pixels) == w * h * 4 else None


def prepare(cfg: Config) -> tuple[list[str], dict[str, str]] | None:
    """What the recorder needs to cover the config's boxes: arguments and environment. None if
    it can't here."""
    found = boxes(cfg.cover_boxes)
    why = unavailable(cfg.recorder_command)
    if why or not found:
        log.warning(f"The chat can't be covered: {why or 'no boxes are set'}")
        return None
    image = ""
    if cfg.cover_picture:
        data = picture_data(Path(cfg.cover_picture).expanduser())
        if data is None:
            log.warning("The cover's picture can't be opened; covering with black.")
        else:
            (STATE_DIR / "cover.raw").write_bytes(data)
            image = f" {STATE_DIR / 'cover.raw'}"
    listing = STATE_DIR / "cover.txt"
    listing.write_text("".join(" ".join(str(round(v * 10000)) for v in b) + image + "\n" for b in found))
    return ["-p", str(library())], {"LWR_COVER": str(listing)}


def nvidia() -> bool:
    return os.path.exists("/proc/driver/nvidia/version")
