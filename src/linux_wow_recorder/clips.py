"""Cuts session recordings into one clip per dungeon run, and deletes old files."""

import datetime
import fcntl
import json
import logging
import math
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import addon, handoff, wildstar
from .combatlog import (RAIDS_ALL, RARE_KINDS, Cast, Dispel, EnemyCast, Hit, Run, add_death_hits,
                        combat_logs_between, count_special_mobs, drop_despawns, elite_kills,
                        find_moments, find_runs, hits_before, log_dirs, log_notes, read_casts,
                        read_hits, read_log_events)
from .config import STATE_DIR, Config
from .detect import find_wow

log = logging.getLogger(__name__)

# Smaller recordings are failed starts with nothing in them.
MIN_RECORDING_BYTES = 1_000_000
# Bumped when the sidecar's fields change in a way readers must know about.
SIDECAR_VERSION = 1
# Held while recordings are cut, so the service and `process` (the tray's "Cut now") never cut
# the same recording at once.
CUT_LOCK = STATE_DIR / "cutting.lock"
_NAME_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})[_ ](\d{2}-\d{2}-\d{2})")


@dataclass
class SessionResult:
    recording: Path
    clips: list[tuple[Run, Path]] = field(default_factory=list)
    problem: str | None = None   # a NOTIFY_EVENTS key: "no_combat_log" or "clip_failed"
    detail: str = ""
    game: str = "WoW"


def new_recording_path(cfg: Config) -> Path:
    """Named after the time to the second. A recording stopped and started again within the
    same second waits for the next one, so the new file doesn't overwrite the old."""
    while True:
        path = cfg.sessions_dir / f"{datetime.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.mkv"
        if not path.exists():
            return path
        time.sleep(0.1)


def pending_recordings(cfg: Config) -> list[Path]:
    """Session recordings not cut into clips yet, oldest first."""
    if not cfg.sessions_dir.is_dir():
        return []
    found = [f for f in cfg.sessions_dir.iterdir()
             if f.is_file() and f.suffix in (".mkv", ".mp4")]
    return sorted(found, key=lambda f: f.stat().st_mtime)


# A combat log written to this recently may be the one WoW has open.
LOG_IN_USE = 600


def combat_logs(log_dir: Path | None) -> list[Path]:
    """WoW's own combat logs, right in its Logs folder and the other clients' beside it (not
    other addons' archives in them)."""
    if not log_dir or not log_dir.is_dir():
        return []
    return sorted(f for d in log_dirs(log_dir) for f in d.glob("WoWCombatLog*.txt") if f.is_file())


def clearable_logs(log_dir: Path | None, pending: list[Path]) -> tuple[list[Path], int]:
    """The combat logs nothing needs any more: not one a recording waiting to be cut (or being
    made) needs, nor one written in the last LOG_IN_USE seconds. Returns them, and how many
    are kept."""
    logs = combat_logs(log_dir)
    needed: set[Path] = set()
    for rec in pending:
        try:
            written = rec.stat().st_mtime
        except OSError:
            continue   # cut and moved meanwhile
        try:
            start, end = recording_span(rec) or (0.0, written)
        except (OSError, subprocess.SubprocessError):
            # It can't be read (no ffprobe, a drive that stopped answering): like one ffprobe
            # can't make sense of, it keeps every log up to its last write.
            start, end = 0.0, written
        needed.update(combat_logs_between(log_dir, start, end))
    now = time.time()

    def in_use(f: Path) -> bool:
        try:
            return now - f.stat().st_mtime < LOG_IN_USE
        except OSError:
            return True   # gone meanwhile: nothing to clear
    keep = {f for f in logs if f in needed or in_use(f)}
    return [f for f in logs if f not in keep], len(keep)


def recording_span(path: Path) -> tuple[float, float] | None:
    """(start, end) of a recording as Unix times: it ends at its last write, and starts its
    duration earlier. Falls back on the time in the file name if ffprobe can't read it."""
    end = path.stat().st_mtime
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, timeout=120,
    )
    try:
        duration = float(result.stdout.strip())
        if math.isfinite(duration) and duration > 0:
            return end - duration, end
    except ValueError:
        pass
    m = _NAME_TIME.search(path.name)
    try:
        if m:
            start = datetime.datetime.strptime(" ".join(m.groups()),
                                               "%Y-%m-%d %H-%M-%S").timestamp()
            return start, end
    except ValueError:
        pass
    return None


def media_length(path: Path) -> float | None:
    """A video's length in seconds, as ffprobe reads it, or None."""
    try:
        result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                 "-of", "csv=p=0", str(path)],
                                capture_output=True, text=True, timeout=120)
        return float(result.stdout.strip())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


# A cut this much shorter than asked for stopped early. ffmpeg takes a read error for the end of
# the recording and still succeeds (seen with a failing disk: 18 of 28 minutes).
SHORT_CUT_SECONDS = 5


def key_wanted(cfg: Config, run: Run) -> bool:
    """Whether a key passes the settings' rules: its level, and for a completed key whose time
    limit is known, the time left on its timer (minutes; negative is over time). Runs without a
    key always pass."""
    if run.level is None:
        return True
    if run.level < cfg.key_min_level:
        return False
    if run.result != "completed" or not (run.timer and run.time_limit):
        return True
    left = (run.time_limit - run.timer) / 60
    return not ((cfg.key_min_time_left is not None and left < cfg.key_min_time_left)
                or (cfg.key_max_time_left is not None and left > cfg.key_max_time_left))


# A file name holds 255 bytes: the names in it are cut to these, which leaves room for the
# time, the length and what copies add (" (chat hidden)", " highlight 0m45s-1m15s", ".part").
NAME_BYTES, ZONE_BYTES = 120, 50


def _name_part(text: str, limit: int) -> str:
    """text as part of a file name: no characters a file name can't have, at most limit bytes."""
    text = re.sub(r"[^\w '+()-]", "", text).strip()
    return text.encode()[:limit].decode(errors="ignore").strip()


def clip_name(run: Run, rec_start: float, rec_end: float) -> str:
    stamp = datetime.datetime.fromtimestamp(run.start).strftime("%Y-%m-%d %H-%M")
    name = _name_part(run.name, NAME_BYTES)
    if run.is_moment:   # seconds too: two can be a minute apart
        stamp = datetime.datetime.fromtimestamp(run.start).strftime("%Y-%m-%d %H-%M-%S")
        zone = _name_part(run.label, ZONE_BYTES)
        clip = f"{stamp} {name}{f' - {zone}' if zone else ''}"
    elif run.is_raid:   # the same boss is pulled again and again
        clip = f"{stamp} {name} {run.label} pull {run.pull} ({run.length})"
    else:
        clip = f"{stamp} {name} {run.label} ({run.length})"
    # A run split over two recordings (the recorder restarted mid-run) gives one clip from
    # each; the recording's start time keeps their names apart. Names are otherwise the same
    # every time, so a retry overwrites a clip instead of making a copy. A moment's first part has
    # the plain name.
    if run.start < rec_start or (run.end > rec_end and not run.is_moment):
        part = datetime.datetime.fromtimestamp(rec_start).strftime("%H-%M-%S")
        clip += f" (part from {part})"
    return clip + ".mp4"


def clip_window(cfg: Config, rec_start: float, rec_end: float, run: Run) -> tuple[float, float] | None:
    """Where run's clip starts and stops in the recording, in seconds from its start, or None
    if less than a minute of the run is in it. A moment gets moment_seconds either side, and
    needs only to be in the recording."""
    if run.is_moment:
        if run.end < rec_start or run.start > rec_end:
            return None
        pad = cfg.moment_seconds if run.pad is None else run.pad
        offset = max(0.0, run.start - rec_start - pad)
        stop = min(rec_end - rec_start, run.end - rec_start + pad)
        return (offset, stop) if stop - offset >= 5 else None
    offset = max(0.0, run.start - rec_start - cfg.pad_before)
    stop = min(rec_end - rec_start, run.end - rec_start + cfg.pad_after)
    return (offset, stop) if stop - offset >= 60 else None


def sidecar_path(clip: Path) -> Path:
    """The clip's details file: "<clip>.mp4" -> "<clip>.json"."""
    return clip.with_suffix(".json")


def thumbnail_path(clip: Path) -> Path:
    """The clip's picture for the clip browser: "<clip>.mp4" -> "<clip>.jpg"."""
    return clip.with_suffix(".jpg")


def drawings(clip: Path) -> list[Path]:
    """The pictures drawn on the clip, beside it: "<clip> 12m34s.png", "<clip> 12m34s (2).png"
    (the clips window's save_drawing)."""
    name = re.compile(re.escape(clip.stem) + r" \d+m\d{2}s(?: \(\d+\))?\.png")
    try:
        return [f for f in clip.parent.iterdir() if name.fullmatch(f.name)]
    except OSError:
        return []


def thumbnail_time(details: dict) -> float:
    """Where in the clip its picture is taken: 20 s into the first boss pull, or a minute into
    the run, within the clip."""
    encounters = details.get("encounters") or []
    at = ((details.get("run_offset") or 0) if details.get("kind") == "moment" else
          encounters[0]["start"] + 20 if encounters
          else (details.get("run_offset") or 0) + 60)
    length = details.get("clip_length") or 0
    return max(0.0, min(at, length - 1)) if length else at


def thumbnail_command(clip: Path, at: float) -> list[str]:
    """ffmpeg grabbing one frame at `at` s into a .part file (renamed when done)."""
    part = thumbnail_path(clip).with_name(thumbnail_path(clip).name + ".part")
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{at:.1f}",
            "-i", str(clip), "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "5", "-f", "mjpeg",
            str(part)]


def make_thumbnail(clip: Path, details: dict) -> Path | None:
    """The clip's picture, or None if ffmpeg couldn't make one (the browser shows a blank)."""
    out = thumbnail_path(clip)
    part = out.with_name(out.name + ".part")
    try:
        result = subprocess.run(thumbnail_command(clip, thumbnail_time(details)),
                                capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        part.unlink(missing_ok=True)
        log.warning(f"No thumbnail for {clip.name}: {e}")
        return None
    if result.returncode != 0 or not part.exists():
        part.unlink(missing_ok=True)
        log.warning(f"No thumbnail for {clip.name}: {result.stderr.strip()}")
        return None
    part.replace(out)
    return out


def read_sidecar(clip: Path) -> dict:
    """The clip's details, or {} if it has none (cut by an older version) or it's unreadable."""
    try:
        data = json.loads(sidecar_path(clip).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# Thousands of them: each on one line, not a line per number.
ONE_LINE = ("casts", "enemy_casts", "dispels")


def write_sidecar(clip: Path, data: dict):
    path = sidecar_path(clip)
    tmp = path.with_name(path.name + ".part")
    long = [k for k in ONE_LINE if k in data]
    text = json.dumps({**data, **dict.fromkeys(long)}, indent=2, ensure_ascii=False)
    for k in long:
        text = text.replace(f'\n  "{k}": null', f'\n  "{k}": '
                            + json.dumps(data[k], separators=(",", ":"), ensure_ascii=False), 1)
    tmp.write_text(text + "\n")
    tmp.replace(path)


def set_keep(clip: Path, keep: bool):
    """Marks a clip to be kept forever (or not), whatever clip_retention_days says."""
    data = read_sidecar(clip)
    data["keep"] = keep
    write_sidecar(clip, data)


def cast_details(casts: list[Cast | EnemyCast | Dispel], clip_start: float, length: float) -> dict:
    """The group's and the enemies' casts inside a clip, for its details: "casters", the
    players, the one recording first ("player"; the one with the most casts if that changed) and
    then the others by how much they cast; "casts" as [at, spell ID, caster's index] (and the
    cast time of a hard cast; one begun at `at` and never finished: 0, "stopped"); "enemies",
    the mobs' names by how much they cast; "enemy_casts", enemy_cast_row's; "dispels" as [at,
    who, the spell ID taken off, whom it was on]; "spells" naming the IDs."""
    inside = [c for c in casts if 0 <= c.time - clip_start <= length]
    group = [c for c in inside if isinstance(c, Cast)]
    foes = [c for c in inside if isinstance(c, EnemyCast)]
    dispels = [c for c in inside if isinstance(c, Dispel)]
    counts: dict[str, int] = {}
    for c in group:
        counts[c.player] = counts.get(c.player, 0) + 1
    mine = [c.player for c in group if c.mine]
    player = max(set(mine), key=mine.count) if mine else None
    casters = sorted(counts, key=lambda name: (name != player, -counts[name]))
    index = {name: i for i, name in enumerate(casters)}
    return {
        "player": player,
        "casters": casters,
        "casts": [[round(c.time - clip_start, 1), c.spell, index[c.player],
                   *([0, c.result] if c.result else [c.cast] if c.cast else [])] for c in group],
        **enemy_details(foes, clip_start),
        "dispels": [[round(c.time - clip_start, 1), c.player, c.spell, c.target] for c in dispels],
        "spells": {str(c.spell): c.name for c in inside},
    }


def enemy_details(foes: list[EnemyCast], clip_start: float) -> dict:
    """"enemies" and "enemy_casts" for a clip's details (cast_details), from its enemies' casts.
    Each cast is [at, spell ID, mob's index], at being when it began; then its cast time if it's
    known (0 if not), and for one that didn't go off, "kicked" and who kicked it, or "stopped"."""
    counts: dict[str, int] = {}
    for c in foes:
        counts[c.mob] = counts.get(c.mob, 0) + 1
    mobs = sorted(counts, key=lambda name: -counts[name])
    index = {name: i for i, name in enumerate(mobs)}

    def row(c: EnemyCast) -> list:
        tail = ([c.cast or 0, c.result, *([c.kicker] if c.kicker else [])] if c.result
                else [c.cast] if c.cast else [])
        return [round(c.time - clip_start, 1), c.spell, index[c.mob], *tail]
    return {"enemies": mobs, "enemy_casts": [row(c) for c in foes]}


def hit_details(hits: list[Hit], death: float) -> list[dict]:
    """A death's last hits for a clip's details, oldest first: seconds before the death ("at",
    0 or below), who did it ("by"; "" for falling and the like), the spell, the amount, and
    "killing" on the one that killed."""
    return [{"at": round(min(0.0, h.time - death), 1), "by": h.source, "spell": h.spell,
             "amount": h.amount, **({"killing": True} if h.killing else {})} for h in hits]


def sidecar_for(run: Run, clip_start: float, length: float, recording: Path,
                casts: list[Cast | EnemyCast | Dispel] | None = None) -> dict:
    """The clip's details. Times inside the clip are seconds from its start; anything outside
    the clip (a run split over two recordings) is left out."""
    def at(t: float) -> float | None:
        offset = t - clip_start
        return round(offset, 1) if 0 <= offset <= length else None

    encounters = [{"name": e.name, "start": at(e.start),
                   "end": at(e.end) if e.end is not None else None, "killed": e.killed,
                   "forces": e.forces}
                  for e in run.encounters if at(e.start) is not None]
    deaths = [{"name": d.name, "at": at(d.time),
               **({"hits": hit_details(d.hits, d.time)} if d.hits else {})}
              for d in run.deaths if at(d.time) is not None]
    lusts = [{"name": l.name, "caster": l.caster, "at": at(l.time)}
             for l in run.lusts if at(l.time) is not None]
    return {
        "version": SIDECAR_VERSION,
        "dungeon": run.name,   # a raid pull's boss
        "label": run.label,
        "level": run.level,
        "result": run.result,
        "run_start": run.start,
        "run_end": run.end,
        "run_length": run.length,
        "timer": run.timer,
        "time_limit": run.time_limit,
        "clip_start": clip_start,
        "clip_length": round(length, 1),
        "run_offset": round(max(0.0, run.start - clip_start), 1),
        "bosses_killed": sum(e.killed for e in run.encounters),
        "deaths_total": 0 if run.is_moment else len(run.deaths),
        "encounters": encounters,
        "deaths": deaths,
        "lusts": lusts,
        "recording": recording.name,
        "keep": False,
        **({"kind": "raid", "raid": run.raid, "difficulty": run.difficulty, "pull": run.pull}
           if run.is_raid else {}),
        **({"kind": "moment", "zone": run.label,
            "run_length": f"{int(length) // 60}m{int(length) % 60:02d}s",   # the clip's
            "moments": [{"kind": m.kind, "what": m.what, "at": at(m.time)}
                        for m in run.moments if at(m.time) is not None]}
           if run.is_moment else {}),
        **({"kind": run.kind} if run.kind else {}),
        **({"log_late": run.log_late} if run.log_late else {}),
        **(cast_details(casts, clip_start, length) if casts is not None else {}),
    }


# Room kept at the front of a clip for its index (moov): about 1 KB per second is used at 30 fps
# with Opus audio, so this leaves plenty for 60 fps or more audio packets.
MOOV_BYTES_PER_SECOND = 4096
MOOV_BYTES_EXTRA = 1_000_000


def cut_command(src: Path, offset: float, length: float, part: Path, faststart: bool) -> list[str]:
    """ffmpeg copying length s from offset s into part, no re-encode. -ss before -i starts on
    the keyframe before the run. The index goes at the front, so players and web galleries can
    start the clip before it's fully loaded: written once into space kept for it (moov_size),
    or with faststart, a second pass that rewrites the whole clip (twice the disk work)."""
    index = (["-movflags", "+faststart"] if faststart
             else ["-moov_size", str(int(MOOV_BYTES_EXTRA + MOOV_BYTES_PER_SECOND * length))])
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{offset:.3f}", "-i", str(src), "-t", f"{length:.3f}",
            "-map", "0:v", "-map", "0:a?", "-c", "copy", *index, "-f", "mp4", str(part)]


def cut_clip(cfg: Config, src: Path, rec_start: float, rec_end: float, run: Run,
             casts: list[Cast | EnemyCast | Dispel] | None = None, notes: dict | None = None
             ) -> Path | None:
    """Cuts run's clip out of src and writes its sidecar (with the player's casts during it, and
    notes: combatlog.log_notes'). None if ffmpeg failed."""
    offset, stop = clip_window(cfg, rec_start, rec_end, run)
    cfg.clips_dir.mkdir(parents=True, exist_ok=True)
    out = cfg.clips_dir / clip_name(run, rec_start, rec_end)
    part = out.with_name(out.name + ".part")
    log.info(f"Cutting {out.name}")
    try:
        result = subprocess.run(cut_command(src, offset, stop - offset, part, faststart=False),
                                capture_output=True, text=True, timeout=1800)
        if result.returncode != 0:
            # The index didn't fit the space kept for it (shouldn't happen): the slow way.
            log.warning(f"Cutting {out.name} again with faststart:\n{result.stderr.strip()}")
            result = subprocess.run(cut_command(src, offset, stop - offset, part, faststart=True),
                                    capture_output=True, text=True, timeout=1800)
    except BaseException:   # a timeout, or ffmpeg missing: no half-written clip left behind
        part.unlink(missing_ok=True)
        raise
    if result.returncode != 0:
        part.unlink(missing_ok=True)
        log.error(f"ffmpeg failed on {out.name}:\n{result.stderr}")
        return None
    length = media_length(part)
    if length is None or length < stop - offset - SHORT_CUT_SECONDS:
        part.unlink(missing_ok=True)
        got = f"{length:.0f} s" if length is not None else "an unreadable clip"
        log.error(f"{out.name} came out short ({got} of {stop - offset:.0f} s): the recording "
                  f"couldn't be read to the end (a disk read error?). ffmpeg said:\n"
                  f"{result.stderr.strip() or '(nothing)'}")
        return None
    part.replace(out)
    details = {**sidecar_for(run, rec_start + offset, stop - offset, src, casts), **(notes or {})}
    details["keep"] = read_sidecar(out).get("keep", False)   # a retry keeps the user's choice
    thumbnail = make_thumbnail(out, details)
    details["thumbnail"] = thumbnail.name if thumbnail else None
    write_sidecar(out, details)
    return out


def _move_done(cfg: Config, src: Path, details: dict | None = None):
    """Moves a cut recording to processed/, with its details file when there are details. They
    say when: cleanup() counts from then."""
    cfg.processed_dir.mkdir(parents=True, exist_ok=True)
    done = cfg.processed_dir / src.name
    if details is not None:   # first: if it can't be written, the recording stays in sessions/
        write_sidecar(done, {**details, "processed_at": round(time.time(), 1)})
    src.replace(done)
    sidecar_path(src).unlink(missing_ok=True)   # _note_cut's


def session_details(rec_start: float, rec_end: float, runs: list[Run], recording: Path,
                    casts: list[Cast | EnemyCast | Dispel] | None = None, moments: bool = False) -> dict:
    """A full recording's details, for the clip browser's Full sessions: its start and length,
    each dungeon run in it shaped like a clip's details, and the player's casts, with times
    from the recording's start."""
    length = rec_end - rec_start
    return {
        "version": SIDECAR_VERSION,
        "recording_start": rec_start,
        "length": round(length, 1),
        "runs": [sidecar_for(run, rec_start, length, recording) for run in runs],
        "keep": False,
        **({"moments": MOMENTS_PENDING} if moments else {}),
        **(cast_details(casts, rec_start, length) if casts is not None else {}),
    }


def _try_cut(cfg: Config, src: Path, rec_start: float, rec_end: float, run: Run, casts, notes
             ) -> Path | None:
    """cut_clip, with an error in it (a timeout, a full disk) as just one more clip that
    couldn't be cut."""
    try:
        return cut_clip(cfg, src, rec_start, rec_end, run, casts, notes)
    except Exception:
        log.exception(f"Cutting {clip_name(run, rec_start, rec_end)} failed")
        return None


def _note_cut(src: Path, result: SessionResult):
    """Writes the clips a recording gave into its details, for the next try: only what's
    missing is cut then."""
    if result.clips:
        details = read_sidecar(src)
        details["cut"] = [*details.get("cut", []), *(clip.name for _, clip in result.clips)]
        write_sidecar(src, details)


def _kept_for(cfg: Config) -> str:
    keep = (f"for {cfg.session_retention_days} days" if cfg.session_retention_days
            else "until you delete it")
    return f"The full recording is kept in processed/ {keep}."


def process_recording(cfg: Config, src: Path, stop: threading.Event | None = None,
                      on_cut: Callable[[list[Path]], None] = lambda clips: None
                      ) -> SessionResult:
    """Cuts one clip per dungeon run out of a recording, then moves it to processed/. If a
    clip fails, or stop is set between clips, the recording stays in sessions/ and is tried
    again next time, for the clips it hasn't given yet. on_cut gets the clips before the
    recording is marked as done with them."""
    if src.stat().st_size < MIN_RECORDING_BYTES:
        log.info(f"{src.name} is nearly empty (a failed start); moved to processed/.")
        _move_done(cfg, src)
        return SessionResult(src)

    span = recording_span(src)
    if not span:
        return SessionResult(src, problem="clip_failed",
                             detail=f"Couldn't read the length of `{src.name}`.")
    rec_start, rec_end = span
    if is_wildstar(src):
        return _process_wildstar(cfg, src, rec_start, rec_end, stop, on_cut)

    logs = combat_logs_between(cfg.combat_log_dir, rec_start, rec_end)
    if not logs:
        # Nothing to cut by; processed anyway, so it isn't retried after every session. Its
        # level-ups and the addon's notes can still be cut (cut_moments).
        _move_done(cfg, src, session_details(rec_start, rec_end, [], src, moments=True))
        return SessionResult(src, problem="no_combat_log", detail=(
            f"No combat log covers `{src.name}`. Is combat logging on? {_kept_for(cfg)}"))

    runs = [r for r in find_runs(read_log_events(logs), cfg.min_run_minutes, cfg.raids)
            if r.end > rec_start and r.start < rec_end]
    skipped = [r for r in runs if not key_wanted(cfg, r)]
    for r in skipped:
        log.info(f"{r.name} {r.label} ({r.length}) doesn't pass the key rules in Settings; "
                 "not clipped.")
    runs = [r for r in runs if r not in skipped]
    drop_despawns(runs, logs)
    count_special_mobs(runs, logs)
    add_death_hits(runs, logs)
    casts = read_casts(logs)
    notes = log_notes(logs)
    if notes.get("log_basic"):
        log.warning(f"{src.name}: Advanced Combat Logging was off (WoW: Options > Network); "
                    "enemy forces may be off.")
    if notes.get("log_version"):
        log.warning(f"{src.name}: its combat log is version {notes['log_version']}, newer than "
                    "this app knows; clips may miss details until the app is updated.")
    pulls = sum(r.is_raid for r in runs)
    log.info(f"{src.name}: {len(runs) - pulls} dungeon run(s) and {pulls} raid pull(s) in the "
             "combat log.")

    result = SessionResult(src)
    earlier = read_sidecar(src).get("cut", [])
    failed, stopped = 0, False
    for run in runs:
        if stop is not None and stop.is_set():
            log.info(f"Stopping; the rest of {src.name} is cut next time.")
            stopped = True
            break
        if not clip_window(cfg, rec_start, rec_end, run):
            log.info(f"{run.name} {run.label} is barely in this recording; skipped.")
            continue
        if clip_name(run, rec_start, rec_end) in earlier:
            continue
        clip = _try_cut(cfg, src, rec_start, rec_end, run, casts, notes)
        if clip:
            result.clips.append((run, clip))
        else:
            failed += 1
    if result.clips:
        on_cut([clip for _, clip in result.clips])
    if failed or stopped:
        _note_cut(src, result)
    if failed:
        result.problem = "clip_failed"
        result.detail = (f"{failed} clip(s) from `{src.name}` couldn't be cut; "
                         "trying again after the next session.")
    if failed or stopped:
        return result

    # Moments always wait: one saved with the addon's key is cut whatever the settings say.
    _move_done(cfg, src, session_details(rec_start, rec_end, runs, src, casts, moments=True))
    return result


def mark_wildstar(recording: Path):
    """Notes in a new recording's details that it's of WildStar, for when it's cut."""
    write_sidecar(recording, {**read_sidecar(recording), "game": wildstar.NAME})


def is_wildstar(recording: Path) -> bool:
    return read_sidecar(recording).get("game") == wildstar.NAME


def game_off(cfg: Config, recording: Path) -> bool:
    """Whether a recording's game is turned off: it waits in sessions/, uncut, until it's on."""
    return not (cfg.wildstar if is_wildstar(recording) else cfg.wow)


def off_waiting(cfg: Config) -> dict[str, int]:
    """How many recordings wait in sessions/ because their game is turned off, by game."""
    games = [wildstar.NAME if is_wildstar(f) else "WoW" for f in pending_recordings(cfg)
             if game_off(cfg, f)]
    return {game: games.count(game) for game in dict.fromkeys(games)}


# A WildStar dungeon's clip that fails this often is left out: its fights have clips of their own.
DUNGEON_TRIES = 3


def _process_wildstar(cfg: Config, src: Path, rec_start: float, rec_end: float,
                      stop: threading.Event | None,
                      on_cut: Callable[[list[Path]], None]) -> SessionResult:
    """process_recording for a WildStar recording: a clip per fight in the add-on's notes, and one
    per dungeon. With every fight wanted, those in a dungeon get their own too, as which stretch was
    one is a guess. With both games, the after_clips command (on_cut) gets these clips only if
    that's turned on."""
    result = SessionResult(src, game=wildstar.NAME)
    if not wildstar.is_data_dir(cfg.wildstar_dir):   # kept, for when it's set or mounted again
        result.problem = "clip_failed"
        result.detail = (f"`{src.name}` can't be cut: WildStar's folder in Settings isn't there. "
                         "The recording is kept.")
        return result
    notes, all_read = wildstar.read_notes(cfg.wildstar_dir)
    covered = any(rec_start <= t <= rec_end for t, _, _ in notes)
    if not covered and not all_read:   # half-written, or its drive has trouble
        result.problem = "clip_failed"
        result.detail = (f"`{src.name}` can't be cut yet: WildStar's Journey notes couldn't be read. "
                         "Trying again later.")
        return result
    if not covered:
        # As without a combat log: nothing to cut by, now or later.
        _move_done(cfg, src, {**session_details(rec_start, rec_end, [], src), "game": wildstar.NAME})
        result.problem = "no_combat_log"
        result.detail = (f"No Journey notes cover `{src.name}`. Is the add-on on in WildStar? "
                         f"{_kept_for(cfg)}")
        return result
    try:
        dungeons = [r for r in wildstar.find_dungeons(notes, rec_start, rec_end)
                    if clip_window(cfg, rec_start, rec_end, r)]
    except Exception:   # the fights are cut whatever is odd about the dungeons
        log.exception("Couldn't look for WildStar dungeons")
        dungeons = []
    fights = [r for r in wildstar.find_runs(notes, rec_start, rec_end, cfg.wildstar_fights, dungeons)
              if clip_window(cfg, rec_start, rec_end, r)]
    runs = fights + dungeons
    log.info(f"{src.name}: {len(fights)} WildStar fight clip(s) and {len(dungeons)} dungeon(s).")
    before = read_sidecar(src)
    earlier, tries = before.get("cut", []), before.get("dungeon_tries", 0)
    failed = stopped = dungeon_failed = False
    for run in runs:
        if stop is not None and stop.is_set():
            stopped = True
            break
        if clip_name(run, rec_start, rec_end) in earlier or run.kind and tries >= DUNGEON_TRIES:
            continue
        clip = _try_cut(cfg, src, rec_start, rec_end, run, None, {"game": wildstar.NAME})
        if clip:
            result.clips.append((run, clip))
        elif run.kind:
            dungeon_failed = True
        else:
            failed = True
    if dungeon_failed and not (stop is not None and stop.is_set()):
        tries += 1
        if tries >= DUNGEON_TRIES:
            log.warning(f"{src.name}: a dungeon's clip couldn't be cut in {tries} tries; going on "
                        "without it.")
    failed = failed or dungeon_failed and tries < DUNGEON_TRIES
    if result.clips and (cfg.wildstar_after_clips or not cfg.wow):
        on_cut([clip for _, clip in result.clips])
    if failed or stopped:
        _note_cut(src, result)
        if tries:
            write_sidecar(src, {**read_sidecar(src), "dungeon_tries": tries})
        if failed:
            result.problem = "clip_failed"
            result.detail = f"A clip from `{src.name}` couldn't be cut; trying again later."
        return result
    marks = [{"kind": m.kind, "what": m.what, "at": round(m.time - rec_start, 1)}
             for run in wildstar.find_runs(notes, rec_start, rec_end)   # those without a clip too
             for m in run.moments if rec_start <= m.time <= rec_end]
    _move_done(cfg, src, {**session_details(rec_start, rec_end, dungeons, src),
                          "game": wildstar.NAME, "marks": marks})
    return result


# A full recording's details say this until its moments are cut (cut_moments).
MOMENTS_PENDING = "pending"


def cut_moments(cfg: Config, on_cut: Callable[[list[Path]], None] = lambda clips: None
                ) -> list[SessionResult]:
    """Cuts the moment clips (deaths, level-ups, elite kills, the addon's notes) of the cut
    recordings that still wait for them. Only once WoW is closed: the addon's level-ups and elites are saved then."""
    results = []
    if not cfg.processed_dir.is_dir():
        return results
    waiting = []
    for f in sorted(cfg.processed_dir.glob("*.json")):
        details = read_sidecar(f)
        if details.get("moments") == MOMENTS_PENDING:
            rec = next((v for v in (f.with_suffix(".mkv"), f.with_suffix(".mp4")) if v.exists()),
                       None)
            waiting.append((f, details, rec))
    if not waiting:
        return results
    levels, elites, addon_notes = addon.read_saved(cfg.combat_log_dir)
    for f, details, rec in waiting:
        if rec is None:   # deleted meanwhile
            details.pop("moments", None)
            write_sidecar(f, details)
            continue
        try:
            result = _cut_moments_of(cfg, rec, details, levels, elites, addon_notes)
        except Exception:
            log.exception(f"Cutting the moments of {rec.name} failed")
            result = SessionResult(rec, problem="clip_failed",
                                   detail=f"Cutting moments from `{rec.name}` failed; see the log.")
        if result.clips:
            on_cut([clip for _, clip in result.clips])
        if not result.problem:
            details.pop("moments", None)
            details.pop("cut", None)
            write_sidecar(f, details)
        else:
            _note_cut(rec, result)
        if result.clips or result.problem:
            results.append(result)
    return results


def _cut_moments_of(cfg: Config, rec: Path, details: dict, levels: list[tuple[float, int]],
                    elites: dict[int, str], addon_notes: list[addon.Note]) -> SessionResult:
    rec_start = details["recording_start"]
    rec_end = rec_start + details["length"]
    noted = [n for n in addon_notes if rec_start <= n.time <= rec_end
             and (n.kind == addon.MARK or n.kind in cfg.moments)]
    if not noted and not cfg.moments:
        return SessionResult(rec)
    logs = combat_logs_between(cfg.combat_log_dir, rec_start, rec_end)
    events = list(read_log_events(logs)) if logs else []
    # Not inside any run or pull, clipped or not (a key the rules skipped, a short run)
    spans = [(r.start, r.end) for r in find_runs(events, 0, RAIDS_ALL)]
    if noted:
        _mark_clips(cfg, rec, noted)
        details["marks"] = _marks(noted, rec_start, details["length"])   # Full sessions
    wanted_elites = {n: k for n, k in elites.items()
                     if (k in RARE_KINDS and "rare" in cfg.moments)
                     or (k not in RARE_KINDS and "normal_elite" in cfg.moments)}
    moments = find_moments(
        events, cfg.moments, [lv for lv in levels if rec_start <= lv[0] <= rec_end],
        elite_kills(logs, wanted_elites) if wanted_elites else [], spans, cfg.moment_seconds,
        noted)
    earlier = details.get("cut", [])   # by a try that couldn't cut them all
    moments = [m for m in moments if clip_window(cfg, rec_start, rec_end, m)
               and clip_name(m, rec_start, rec_end) not in earlier]
    result = SessionResult(rec)
    if not moments:
        return result
    log.info(f"{rec.name}: {len(moments)} moment clip(s).")
    casts = read_casts(logs) if logs else None
    add_death_hits(moments, logs)
    for m in moments:
        clip = _try_cut(cfg, rec, rec_start, rec_end, m, casts, log_notes(logs))
        if clip:
            result.clips.append((m, clip))
        else:
            result.problem = "clip_failed"
            result.detail = f"A moment from `{rec.name}` couldn't be cut; trying again later."
    return result


def _marks(notes: list[addon.Note], start: float, length: float) -> list[dict]:
    """The addon's notes as a clip's "marks", with times from its start."""
    return [{"kind": n.kind, "what": n.what, "at": round(n.time - start, 1)}
            for n in notes if start <= n.time <= start + length]


def _mark_clips(cfg: Config, rec: Path, notes: list[addon.Note]):
    """Puts the addon's notes on the timelines of the run and pull clips cut from rec, which
    were cut before WoW saved the notes."""
    for f in cfg.clips_dir.glob("*.json"):
        details = read_sidecar(f)
        if details.get("recording") != rec.name or details.get("kind") == "moment" \
                or not details.get("clip_start") or details.get("highlight"):
            continue
        marks = _marks(notes, details["clip_start"], details.get("clip_length") or 0)
        if marks:
            write_sidecar(f, {**details, "marks": marks})


def process_pending(cfg: Config, stop: threading.Event | None = None,
                    in_use: Callable[[], Path | None] = lambda: None,
                    wait: bool = True, on_cut: Callable[[list[Path]], None] = lambda clips: None
                    ) -> list[SessionResult] | None:
    """Cuts every waiting recording, oldest first. stop is checked between recordings (the
    rest wait for next time); in_use() names the recording being written now, which is
    skipped. One program cuts at a time: if another is cutting, this waits for it (or for
    stop), or with wait False returns None. on_cut gets each recording's new clips."""
    CUT_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(CUT_LOCK, "a") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if not wait:
                    return None
                if stop is not None and stop.wait(1):
                    return []
                if stop is None:
                    time.sleep(1)
        remove_stale_parts(cfg.clips_dir)
        return _process_all(cfg, stop, in_use, on_cut)


# A .part file nothing has written to for this long was left by a cut that was killed.
STALE_PART_SECONDS = 3600


def remove_stale_parts(folder: Path):
    """Deletes the half-written clips and pictures a killed cut left in folder. The clip
    browser writes its copies there as .part files too, so only old ones go."""
    for f in folder.glob("*.part"):
        try:
            if time.time() - f.stat().st_mtime > STALE_PART_SECONDS:
                f.unlink()
                log.info(f"Removed {f.name}, left by a cut that didn't finish.")
        except OSError:
            continue


def _process_all(cfg: Config, stop: threading.Event | None,
                 in_use: Callable[[], Path | None],
                 on_cut: Callable[[list[Path]], None]) -> list[SessionResult]:
    results = []
    # WildStar saves the add-on's notes when it closes: its recordings wait for that.
    playing = cfg.wildstar and wildstar.find_game() is not None
    for src in pending_recordings(cfg):
        if stop is not None and stop.is_set():
            log.info("Stopping; the other recordings are cut next time.")
            break
        if src == in_use() or game_off(cfg, src) or (playing and is_wildstar(src)):
            continue
        try:
            results.append(process_recording(cfg, src, stop, on_cut))
        except Exception:
            log.exception(f"Processing {src.name} failed")
            results.append(SessionResult(src, problem="clip_failed",
                                         detail=f"Processing `{src.name}` failed; see the log."))
    if cfg.wow and in_use() is None and not (stop is not None and stop.is_set()) \
            and find_wow() is None:
        results += cut_moments(cfg, on_cut)
    return results


def _add_hits(details: dict, start: float, hits: list[Hit]) -> bool:
    """Gives the deaths in a clip's details (or in a full recording's runs) the hits before them,
    where they have none yet. Whether any got them."""
    added = False
    for part in (details, *(details.get("runs") or [])):
        for d in part.get("deaths") or []:
            if "hits" in d or d.get("at") is None or not d.get("name"):
                continue
            found = hits_before(hits, start + d["at"], d["name"])
            if found:
                d["hits"] = hit_details(found, start + d["at"])
                added = True
    return added


def add_casts(cfg: Config) -> tuple[int, int] | None:
    """Adds to the details of the clips and full recordings cut by older versions what this one
    reads, from the combat logs still there: the casts, the enemies' casts, the dispels, and what
    killed each player. Returns (how many got something, how many have no combat log left to get
    the group's casts from), or None while clips are being cut."""
    CUT_LOCK.parent.mkdir(parents=True, exist_ok=True)
    with open(CUT_LOCK, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        added = missing = 0
        # a big log is read once for all its clips
        read: dict[tuple[Path, ...], tuple[list[Cast | EnemyCast | Dispel], list[Hit]]] = {}
        for folder in (cfg.clips_dir, cfg.processed_dir):
            if not folder.is_dir():
                continue
            for f in sorted(folder.glob("*.json")):
                details = read_sidecar(f)
                start = details.get("clip_start", details.get("recording_start"))
                length = details.get("clip_length", details.get("length"))
                # "dispels": read by this version (1.3.5, with what killed each player);
                # "enemies" by 1.3.4; "casters" by 1.2.0 (the first kept only the player's own
                # casts)
                if "dispels" in details or start is None or not length \
                        or details.get("game") == wildstar.NAME:   # it has no combat log
                    continue
                logs = tuple(combat_logs_between(cfg.combat_log_dir, start, start + length)
                             if cfg.combat_log_dir else ())
                if not logs:
                    if "casters" not in details:
                        missing += 1
                    continue
                if logs not in read:
                    read[logs] = (read_casts(list(logs)), read_hits(list(logs)))
                casts, hits = read[logs]
                new = cast_details(casts, start, length)
                if "casters" in details:   # the group's casts are there: only what's new since
                    keys = ("dispels",) if "enemies" in details else ("enemies", "enemy_casts", "dispels")
                    ids = {str(c[1]) for c in new["enemy_casts"]} | {str(c[2]) for c in new["dispels"]}
                    new = {**{k: new[k] for k in keys},
                           "spells": {**(details.get("spells") or {}),
                                      **{k: v for k, v in new["spells"].items() if k in ids}}}
                details.update(new)
                _add_hits(details, start, hits)
                write_sidecar(f, details)
                added += 1
        return added, missing


def stale_recordings(cfg: Config) -> list[Path]:
    """Recordings still waiting in sessions/ (their clips couldn't be cut) though they're older
    than session_retention_days. cleanup() leaves them alone: they'd be lost un-cut. Not those of
    a game that's turned off: they wait on purpose."""
    if cfg.session_retention_days <= 0:
        return []
    cutoff = time.time() - cfg.session_retention_days * 86400
    return [f for f in pending_recordings(cfg)
            if f.stat().st_mtime < cutoff and not game_off(cfg, f)]


def _processed_at(recording: Path) -> float:
    """When a full recording was cut, or 0 if its details don't say (1.x)."""
    at = read_sidecar(recording).get("processed_at")
    return at if isinstance(at, (int, float)) else 0.0


def _moments_wait(cfg: Config, recording: Path) -> bool:
    """Whether a cut WoW recording's moments can't be cut now (cut_moments): WoW is turned off, or
    being played."""
    return read_sidecar(recording).get("moments") == MOMENTS_PENDING \
        and (not cfg.wow or find_wow() is not None)


def cleanup(cfg: Config) -> int:
    """Deletes cut recordings (processed/) and clips older than their retention, except those
    marked keep or still waiting for the after_clips command or for their moments. A recording's days count from when
    it was cut: it may have waited long for that. Recordings not cut yet (sessions/)
    are never deleted; see stale_recordings. Returns the count (a video and its details, picture
    and drawings count as one)."""
    deleted = 0
    waiting = set(handoff.waiting())
    for folders, days in (((cfg.processed_dir,), cfg.session_retention_days),
                          ((cfg.clips_dir,), cfg.clip_retention_days)):
        if days <= 0:
            continue
        cutoff = time.time() - days * 86400
        for folder in folders:
            if not folder.is_dir():
                continue
            for f in folder.iterdir():
                # Details, pictures and drawings go with their video, below; one whose video is
                # gone is left.
                if f.suffix in (".json", ".jpg", ".png"):
                    continue
                try:
                    if not f.is_file() or f.stat().st_mtime >= cutoff:
                        continue
                    if f in waiting or read_sidecar(f).get("keep"):
                        continue
                    if folder == cfg.processed_dir and (
                            _processed_at(f) >= cutoff or _moments_wait(cfg, f)):
                        continue
                    log.info(f"Deleting {f.name} (older than {days} days)")
                    f.unlink()
                    sidecar_path(f).unlink(missing_ok=True)
                    thumbnail_path(f).unlink(missing_ok=True)
                    for drawing in drawings(f):
                        drawing.unlink(missing_ok=True)
                    deleted += 1
                except OSError as e:
                    log.warning(f"Couldn't delete {f}: {e}")
    return deleted


def free_gb(cfg: Config) -> float:
    return shutil.disk_usage(cfg.output_dir).free / 1e9
