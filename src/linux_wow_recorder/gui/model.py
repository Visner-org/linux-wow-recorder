"""What the tray shows for a given status, kept apart from Qt so it can be tested without one."""

import os
import re
import shlex
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import addon, combatlog, cooldowns, keytimers, state, wildstar

# Icon names; tray.py draws one for each.
IDLE, RECORDING, PROCESSING, ATTENTION, OFF = "idle", "recording", "processing", "attention", "off"


@dataclass
class View:
    icon: str
    title: str                   # first menu line, and the tooltip's
    details: list[str] = field(default_factory=list)   # more read-only lines under it
    service_running: bool = False
    recording: bool = False
    paused: bool = False         # WoW is running and the user paused recording
    # "Record monitor instead" makes sense: a window's picked (or awaited), or it was switched
    can_switch: bool = False
    monitor_switch: bool = False  # switched to the monitor this session
    can_repick: bool = False      # recording a window picked in the dialog: pick another


def menu_text(text: str, limit: int = 80) -> str:
    """A Discord-style message as a plain menu line: no backticks, not too long."""
    text = text.replace("`", "").replace("**", "")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def elapsed(seconds: float) -> str:
    h, rest = divmod(int(max(0, seconds)), 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}"


def clock(t: float) -> str:
    return time.strftime("%H:%M", time.localtime(t))


def describe(status: dict | None, service_state: str, now: float | None = None) -> View:
    """status: state.read()'s result (None when the service isn't running).
    service_state: service.state() ("active", "inactive", "not installed", ...)."""
    now = time.time() if now is None else now
    if status is None:
        if service_state == "not installed":
            return View(OFF, "Recorder service not installed",
                        ["Open Settings to set it up"])
        if service_state == "failed":
            return View(ATTENTION, "Recorder service failed", ["See Show log for why"])
        if service_state in ("activating", "active"):
            return View(IDLE, "Recorder service starting...", service_running=True)
        return View(OFF, "Recorder service stopped", ["Nothing is being recorded"])

    s = status.get("state")
    since = status.get("session_start")
    games = state.games(status)
    flavor = status.get("flavor") or games[0]
    game = flavor if flavor == wildstar.NAME else f"WoW {flavor}"
    details = []
    if s == state.RECORDING:
        view = View(RECORDING, f"Recording  {elapsed(now - since) if since else ''}".rstrip(),
                    service_running=True, recording=True)
        if since:
            details.append(f"{game} since {clock(since)}")
    elif s == state.PAUSED:
        view = View(IDLE, "Paused for this session", service_running=True, paused=True)
        details.append(f"{game} running since {clock(since)}; the next session records"
                       if since else "The next session records")
    elif s == state.NOT_RECORDING:
        view = View(ATTENTION, f"{game} running, NOT recording", service_running=True)
    elif s == state.PROCESSING:
        view = View(PROCESSING, "Cutting clips...", service_running=True)
    else:
        view = View(IDLE, f"Waiting for {' or '.join(games)}", service_running=True)

    view.monitor_switch = bool(status.get("monitor_switch"))
    view.can_switch = bool(since) and s in (state.RECORDING, state.NOT_RECORDING) and (
        status.get("capture") == "portal" or view.monitor_switch)
    view.can_repick = bool(since) and s == state.RECORDING and status.get("capture") == "portal"
    if status.get("problem"):
        view.icon = ATTENTION
        details.append(menu_text(status["problem"]))
    if status.get("free_gb") is not None:
        details.append(f"{status['free_gb']:.0f} GB free")
    view.details = details
    return view


# Opens the screen-share dialog again (tray menu, clips window).
REPICK_TEXT = "Pick another window"


def switch_text(monitor_switch: bool) -> str:
    """The "Record monitor instead" button's text (tray menu, clips window)."""
    return "Record the window again" if monitor_switch else "Record monitor instead"


def last_session_lines(status: dict | None) -> list[str]:
    last = (status or {}).get("last_session")
    if not last:
        return []
    n = len(last.get("clips", []))
    lines = [f"Last session {clock(last['end'])}: {n} clip{'s' if n != 1 else ''}"]
    lines += [menu_text(f"⚠ {p}") for p in last.get("problems", [])]
    return lines


# ── Settings window ──

QUALITIES = {"": "Recorder default", "medium": "Medium", "high": "High",
             "very_high": "Very high", "ultra": "Ultra"}


# gpu-screen-recorder's "screen" is the first monitor it finds, in its own order (DRM connectors),
# not the desktop's numbering or its main monitor.
SCREEN_LABEL = "Whole screen: the first monitor gpu-screen-recorder finds (may not be your main one)"


def parse_capture_options(output: str) -> list[tuple[str, str]]:
    """(value, label) pairs from `gpu-screen-recorder --list-capture-options`. Its lines are
    monitors ("DP-1|2560x1440"), "portal", "region", "focused", "window" and webcams
    ("/dev/video0|1280x720@30hz|mjpeg", one line per mode). 6.x doesn't list "screen" (the
    first monitor) though -w still takes it, so it's always offered. "portal" (the default)
    comes first when it's listed. "screen" is the first monitor in this list, which needn't be
    the desktop's main monitor or its "monitor 1", so its label names it."""
    found = [("screen", SCREEN_LABEL)]
    monitors = []
    for line in output.splitlines():
        name, _, rest = line.strip().partition("|")
        if name == "portal":
            found.insert(0, (name, "A window or screen you pick (e.g. only the game)"))
        elif name and not name.startswith("/") and name not in ("screen", "focused", "window", "region"):
            size = rest.partition("|")[0]
            monitors.append(name)
            found.append((name, f"Monitor {name}" + (f" ({size.replace('x', '×')})" if size else "")))
    if monitors:
        i = found.index(("screen", SCREEN_LABEL))
        found[i] = ("screen", f"Whole screen: always {monitors[0]}, the first one gpu-screen-recorder lists")
    return found if len(found) > 1 else []


def capture_monitor(capture: str, options: list[str]) -> str | None:
    """The monitor a capture setting records, from the settings window's option values:
    a monitor name itself, "screen" the first monitor listed, anything else (portal) none."""
    monitors = [o for o in options if o not in ("portal", "screen")]
    if capture == "screen":
        return monitors[0] if monitors else None
    return capture if capture in monitors else None


# How far combat_log_hint looks: the Logs folder and a few levels of subfolders (Raider.IO's
# archive), not a whole home folder typed by mistake.
HINT_MAX_DEPTH = 3
HINT_MAX_FOLDERS = 300


def newest_combat_log(folder: Path, max_depth: int = HINT_MAX_DEPTH,
                      max_folders: int = HINT_MAX_FOLDERS) -> tuple[tuple[float, str] | None, bool]:
    """((mtime, name) of the newest combat log under folder, or None), and whether the search
    stopped early because the folder has too many subfolders."""
    newest, stopped = _newest_log(folder, max_depth, max_folders)
    return (newest[:2] if newest else None), stopped


def _newest_log(folder: Path, max_depth: int = HINT_MAX_DEPTH, max_folders: int = HINT_MAX_FOLDERS
                ) -> tuple[tuple[float, str, str] | None, bool]:
    """newest_combat_log, with the log's path after its name."""
    newest, seen = None, 0
    todo = [(d, 0) for d in reversed(combatlog.log_dirs(folder))]
    while todo:
        if seen >= max_folders:
            return newest, True
        path, depth = todo.pop()
        seen += 1
        try:
            entries = list(os.scandir(path))
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    if depth < max_depth:
                        todo.append((e.path, depth + 1))
                elif e.name.startswith("WoWCombatLog-") and e.name.endswith(".txt"):
                    mtime = e.stat().st_mtime
                    if newest is None or mtime > newest[0]:
                        newest = (mtime, e.name, e.path)
            except OSError:
                continue
    return newest, False


def combat_log_hint(folder: str, now: float | None = None) -> str:
    """A line under the combat log folder: the newest log in it and how old it is."""
    now = time.time() if now is None else now
    path = Path(folder).expanduser() if folder else None
    if not path or not path.is_dir():
        return "Folder not found"
    newest, stopped = newest_combat_log(path)
    if not newest:
        if stopped:
            return "No combat logs near the top of this folder: is it WoW's Logs folder?"
        return "No combat logs in it yet (fine if combat logging has never been on)"
    age = now - newest[0]
    when = (f"{int(age)} s ago" if age < 120 else f"{int(age / 60)} min ago" if age < 7200
            else f"{int(age / 3600)} h ago" if age < 172800 else f"{int(age / 86400)} days ago")
    return f"Newest: {newest[1]}, written {when}"


# ── Clip browser ──

# "2026-10-08 19-03 Kings' Rest +12 Completed (24m52s).mp4", for clips without a sidecar
_CLIP_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2}) (\d{2})-(\d{2}) (.+?) (\+\d+ \w+|\w+) \((\d+m\d+s)\)")
# The same name with its spaces made hyphens, as some programs rename what they're given
# ("2026-10-08-19-03-Kings'-Rest-+12-Completed-(24m52s).mp4").
_HYPHENATED_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})-(\d{2})-(\d{2})-(.+?)-(\+\d+-\w+|\w+)-\((\d+m\d+s)\)")
FILTERS = {"all": "All", "completed": "Completed", "abandoned": "Abandoned"}
RAID_FILTERS = {"all": "All", "kill": "Kills", "wipe": "Wipes"}   # as many buttons as FILTERS
GAME_FILTERS = {"all": "All", "wow": "WoW", "wildstar": "WildStar"}   # moments, full sessions
# What the clip browser lists: a clip per dungeon run, a clip per raid boss pull, or the full
# recordings they were cut from.
KEYS, RAIDS, SESSIONS, MOMENTS, TALES = "keys", "raids", "sessions", "moments", "tales"
# WildStar's own: every fight, those with a death in them, and whole dungeons.
FIGHTS, DEATHS, DUNGEONS = "fights", "deaths", "dungeons"
# The views of each game, in order.
WOW_MODES = (KEYS, RAIDS, TALES, MOMENTS, SESSIONS)
WILDSTAR_MODES = (FIGHTS, DEATHS, DUNGEONS, SESSIONS)


@dataclass
class ClipInfo:
    path: Path
    started: float                # when the run started (Unix time)
    dungeon: str
    level: int | None
    label: str                    # "+12 Completed", "Heroic", ...
    result: str                   # "completed", "abandoned", "heroic", ...
    length: str                   # "24m52s"
    deaths: int | None = None     # None: no sidecar, so not known
    bosses_killed: int | None = None
    keep: bool = False
    details: dict = field(default_factory=dict)   # the sidecar
    chip: str = ""                # the result chip's text, when it isn't the result ("3 runs")
    details_file: Path | None = None   # where details came from, when it isn't beside the video
    elsewhere: bool = False       # in one of the other folders (Settings: other_folders)

    @property
    def filter_key(self) -> str:
        return self.result if self.result in ("completed", "abandoned", "kill", "wipe") else "nokey"

    @property
    def game(self) -> str:
        """"WoW" or "WildStar"."""
        return wildstar.NAME if self.details.get("game") == wildstar.NAME else "WoW"

    @property
    def chat_hidden(self) -> bool:
        """A copy made with Hide chat."""
        return bool(self.details.get("chat_hidden"))

    @property
    def highlight(self) -> bool:
        """A stretch of a clip saved on its own (Make a highlight)."""
        return bool(self.details.get("highlight"))

    @property
    def from_session(self) -> bool:
        """A highlight made from a full session (listed under Full sessions). Those made before
        it was written down are told by the recording's .mkv."""
        h = self.details.get("highlight") or {}
        return bool(h) and bool(h.get("session") or str(h.get("of", "")).endswith(".mkv"))

    @property
    def is_raid(self) -> bool:
        """A raid boss pull's clip; its dungeon is the boss."""
        return self.details.get("kind") == "raid"

    @property
    def is_tale(self) -> bool:
        """A Talebound visit's clip (a tale, not a keystone or a raid)."""
        return self.result == "talebound" and not self.is_raid and not self.is_moment

    @property
    def is_moment(self) -> bool:
        """A death, level-up or elite kill's clip; its dungeon is what happened, its label the
        zone."""
        return self.details.get("kind") == "moment"

    @property
    def is_dungeon(self) -> bool:
        """A whole WildStar dungeon or match."""
        return self.details.get("kind") == "dungeon"

    @property
    def has_death(self) -> bool:
        return bool(self.details.get("deaths")) or any(
            kind == combatlog.MOMENT_DEATH for _, kind, _ in _moment_items(self.details))

    @property
    def raid(self) -> str:
        return self.details.get("raid") or ""

    @property
    def pull(self) -> int | None:
        return self.details.get("pull")

    @property
    def timer(self) -> float | None:
        """A completed key's in-game time, s: from its details, or the length in its name (a
        completed key's is the in-game time) for clips cut without one."""
        if self.result != "completed":
            return None
        if self.details.get("timer"):
            return self.details["timer"]
        if self.highlight:
            return None   # its length is the highlight's
        m = re.fullmatch(r"(\d+)m(\d{2})s", self.length or "")
        return int(m[1]) * 60 + int(m[2]) if m else None

    @property
    def time_limit(self) -> int | None:
        """A completed key's dungeon's time limit, s: from its details, or the table for clips
        cut before they had it. None if not known."""
        if not self.timer:
            return None
        return self.details.get("time_limit") or keytimers.time_limit(dungeon=self.dungeon)

    @property
    def upgrade(self) -> int | None:
        """A completed key's keystone levels gained (0: over time), or None if not known."""
        limit = self.time_limit
        return keytimers.upgrade(self.timer, limit) if limit else None

    @property
    def status(self) -> str:
        """The result, with "overtime" for a key completed over time and "highlight" for a
        highlight with no run (for its colour)."""
        if self.result_text == "Highlight":
            return "highlight"
        return "overtime" if self.upgrade == 0 else self.result

    @property
    def result_text(self) -> str:
        """The result for people: "Timed +2", "Over time", "Heroic", "LFR Kill", ..."""
        if self.highlight and not self.result and not self.chip:
            return "Highlight"   # from a full session, with no run in it
        if (self.is_raid or self.is_moment) and not self.chip:
            return self.label
        if not self.chip and self.upgrade is not None:
            return f"Timed +{self.upgrade}" if self.upgrade else "Over time"
        return self.chip or self.result.capitalize()

    @property
    def time_left(self) -> str:
        """A completed key's time to spare, "6m48s left", or "4m31s over"; "" if not known."""
        limit = self.time_limit
        if not limit:
            return ""
        spare = limit - self.timer
        m, s = divmod(int(abs(spare)), 60)
        return f"{m}m{s:02d}s {'left' if spare >= 0 else 'over'}"

    @property
    def is_session(self) -> bool:
        return self.result in ("session", "uncut")


def clip_info(path: Path, details: dict) -> ClipInfo | None:
    """A clip's details from its sidecar, or from its name when it has none."""
    if details.get("dungeon"):
        # A highlight lists its own length, not its run's.
        length = (details.get("highlight") or {}).get("length") or details.get("run_length", "")
        moment = details.get("kind") == "moment"
        return ClipInfo(path, details.get("run_start") or path.stat().st_mtime,
                        details["dungeon"], details.get("level"), details.get("label", ""),
                        details.get("result", ""), length,
                        None if moment else details.get("deaths_total"),
                        None if moment else details.get("bosses_killed"),
                        bool(details.get("keep")), details)
    m = _CLIP_NAME.match(path.name)
    hyphenated = None if m else _HYPHENATED_NAME.match(path.name)
    if not (m or hyphenated):
        return None
    # A clip cut before sidecars existed, or moved without them: its name is all there is.
    day, hh, mm, dungeon, label, length = (m or hyphenated).groups()
    if hyphenated:
        dungeon, label = dungeon.replace("-", " "), label.replace("-", " ")
    started = time.mktime(time.strptime(f"{day} {hh}:{mm}", "%Y-%m-%d %H:%M"))
    level_text, _, result = label.rpartition(" ")
    level = int(level_text[1:]) if level_text.startswith("+") else None
    return ClipInfo(path, started, dungeon, level, label, result.lower(), length,
                    keep=bool(details.get("keep")), details=details)


def folder_to_watch(clips_dir: Path) -> Path | None:
    """The folder the clip browser watches for new clips: the clips folder, or before the
    first clip, the nearest folder above it that exists (the output folder or its parent), so
    the clips folder showing up is noticed."""
    for folder in (clips_dir, *clips_dir.parents[:2]):
        if folder.is_dir():
            return folder
    return None


def clip_key(name: str) -> str:
    """A clip's name reduced to its letters and digits, so the same clip matches after it's been
    renamed with hyphens for spaces: "2026-10-08 19-03 Kings' Rest +12 Completed (24m52s)"."""
    return re.sub(r"[^0-9a-z]", "", Path(name).stem.lower())


def load_clips(clips_dir: Path, read_sidecar, other_dirs: list[Path] = ()) -> list[ClipInfo]:
    """Every clip in clips_dir, and in other_dirs (folders the user moves clips to), newest
    first. A clip moved elsewhere finds its details where it was cut: a .json left in clips_dir
    whose video is gone, matched by clip_key. The same clip in both places is listed once, from
    clips_dir. read_sidecar is clips.read_sidecar."""
    found: dict[str, ClipInfo] = {}

    def add(f: Path, details: dict, **extra):
        try:
            info = clip_info(f, details)
        except (OSError, ValueError, TypeError, KeyError):
            info = None
        if info:
            for k, v in extra.items():
                setattr(info, k, v)
            found.setdefault(clip_key(f.name), info)

    left_behind: dict[str, Path] = {}   # clip_key -> a .json in clips_dir without its video
    if clips_dir.is_dir():
        for f in clips_dir.glob("*.mp4"):
            add(f, _read(read_sidecar, f))
        for f in clips_dir.glob("*.json"):
            if not f.with_suffix(".mp4").exists():
                left_behind[clip_key(f.name)] = f
    for folder in other_dirs:
        if folder == clips_dir or not folder.is_dir():
            continue
        try:
            videos = sorted(folder.glob("*.mp4"))
        except OSError:   # a share that went away
            continue
        for f in videos:
            key = clip_key(f.name)
            if key in found:
                continue
            beside, kept = _read(read_sidecar, f), left_behind.get(key)
            if beside or not kept:
                add(f, beside, elsewhere=True)
            else:
                add(f, _read(read_sidecar, kept), elsewhere=True, details_file=kept)
    return sorted(found.values(), key=lambda c: c.started, reverse=True)


def _read(read_sidecar, path: Path) -> dict:
    try:
        return read_sidecar(path)
    except (OSError, ValueError):
        return {}


def in_mode(clip: ClipInfo, mode: str) -> bool:
    """Whether the clip browser lists the clip in mode: raid pulls under Raids, deaths,
    level-ups and elite kills under Moments (with everything of WildStar's), Talebound visits under
    Talebound, dungeon runs under Keystones, highlights of full sessions with the sessions.
    WildStar's own views list only its clips."""
    if mode == SESSIONS or clip.from_session:
        return mode == SESSIONS
    if mode in WILDSTAR_MODES:
        return clip.game == wildstar.NAME and (
            clip.is_dungeon if mode == DUNGEONS else clip.is_moment and (mode == FIGHTS or clip.has_death))
    if clip.is_moment or clip.is_dungeon:
        return mode == MOMENTS
    if clip.is_tale:
        return mode == TALES
    return mode == (RAIDS if clip.is_raid else KEYS)


def matches(clip: ClipInfo, filter_key: str, search: str) -> bool:
    """filter_key: one of FILTERS, RAID_FILTERS or GAME_FILTERS."""
    if filter_key != "all" and filter_key not in (clip.filter_key, clip.game.lower()):
        return False
    zone = clip.label if clip.is_moment else ""
    game = clip.game if clip.game == wildstar.NAME else ""
    return search.lower() in f"{clip.dungeon} {clip.raid} {zone} {game}".lower() if search else True


# How the cards are ordered: the key is what the browser remembers.
SORTS = {"newest": "Newest first", "oldest": "Oldest first", "longest": "Longest first",
         "deaths": "Most deaths first"}


def length_seconds(length: str) -> int:
    """"24m52s" or "1h02m10s" in seconds; 0 when it isn't in that form."""
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", length or "")
    if not m:
        return 0
    h, mi, sec = (int(g or 0) for g in m.groups())
    return h * 3600 + mi * 60 + sec


def sort_clips(clips: list[ClipInfo], how: str) -> list[ClipInfo]:
    """The clips in the order how says (a key of SORTS); anything else is newest first."""
    if how == "oldest":
        return sorted(clips, key=lambda c: c.started)
    if how == "longest":
        return sorted(clips, key=lambda c: (-length_seconds(c.length), -c.started))
    if how == "deaths":   # clips without a sidecar (deaths not known) last
        return sorted(clips, key=lambda c: (c.deaths is None, -(c.deaths or 0), -c.started))
    return sorted(clips, key=lambda c: -c.started)


def mmss(seconds: float) -> str:
    m, s = divmod(int(max(0, seconds)), 60)
    return f"{m}:{s:02d}"


@dataclass
class Marker:
    at: float                     # seconds into the clip
    kind: str                     # "kill", "wipe", "pull", "death", "lust", "start"
    text: str


def short_name(name: str) -> str:
    """"Tank-Realm-US" -> "Tank"."""
    return name.split("-")[0] if name else "?"


def _moment_items(details: dict) -> list[tuple[float, str, str]]:
    """(at, kind, what) of a moment clip's non-death moments (deaths come from details["deaths"]
    with their hit recaps, unless that list is empty)."""
    has_deaths = bool(details.get("deaths"))
    items = []
    for m in details.get("moments") or []:
        if not isinstance(m, dict) or m.get("at") is None:
            continue
        kind = str(m.get("kind") or "elite")
        if kind == "death" and has_deaths:
            continue
        items.append((float(m["at"]), kind, str(m.get("what") or "Moment")))
    return items


def _mark_items(details: dict) -> list[tuple[float, str, str]]:
    """(at, kind, what) of what the WoW addon noted during a run or a full session: moments
    saved with its key, achievements, loot, ..."""
    return [(float(m["at"]), str(m.get("kind") or "mark"), str(m.get("what") or "Moment"))
            for m in details.get("marks") or [] if isinstance(m, dict) and m.get("at") is not None]


def _lost(details: dict) -> tuple[str, str, str]:
    """What a pull that didn't end in a kill is called: a marker's word, a row's detail, and its end.
    WildStar's notes don't say whether the group wiped or the foe was left."""
    if details.get("kind") == "dungeon" or details.get("game") == wildstar.NAME:
        return "not killed", "fought for ", "Not killed"
    return "wipe", "wipe after ", "Wipe"


def _ending(details: dict, e: dict) -> tuple[str, tuple[str, str, str]]:
    """How a boss pull ended: "kill", "wipe" or "pull" (not known), and _lost's words for it. WildStar
    now and then doesn't tell the add-on of a kill, so only a death says that a boss there won."""
    end = e.get("end")
    if end is None or e.get("killed"):
        return "pull" if end is None else "kill", _lost(details)
    lost = _lost(details)
    if lost[0] == "wipe" or any(e["start"] <= d["at"] <= end + 2 for d in details.get("deaths", [])):
        return "wipe", lost
    return "pull", ("fight over", lost[1], "Fight over")


def markers(details: dict) -> list[Marker]:
    """Everything worth jumping to in a clip, in time order."""
    found = []
    is_moment = details.get("kind") == "moment"
    moments = _moment_items(details) if is_moment else []
    offset = details.get("run_offset")
    if offset is not None:
        if not is_moment:
            found.append(Marker(offset, "start", "Run starts"))
        elif moments and any(at - offset > 1 for at, kind, _ in moments if kind != "death"):
            found.append(Marker(offset, "start", "Fight starts"))
    for at, kind, what in moments + _mark_items(details):
        found.append(Marker(at, kind, what))
    for e in details.get("encounters", []):
        if e.get("end") is not None:
            found.append(Marker(e["start"], "pull", f"{e['name']} pulled"))
            kind, lost = _ending(details, e)
            found.append(Marker(e["end"], kind, f"{e['name']} {'killed' if kind == 'kill' else lost[0]}"))
        else:
            found.append(Marker(e["start"], "pull", f"{e['name']} pulled"))
    for d in details.get("deaths", []):
        by = killed_by(d)
        found.append(Marker(d["at"], "death", f"{short_name(d['name'])} died" + (f": {by}" if by else "")))
    for l in details.get("lusts", []):
        who = f" ({short_name(l['caster'])})" if l.get("caster") else ""
        found.append(Marker(l["at"], "lust", f"{l['name']}{who}"))
    for r in details.get("runs", []):   # a full session's
        found.append(Marker(r["run_offset"], "start", f"{r['dungeon']} {r['label']} starts"))
    return sorted(found, key=lambda m: m.at)


# ── The clip's timeline and event list ──

# What the WoW addon notes: moments saved with its key, and the rest.
NOTED = ("mark", "duel", "achievement", "quest", "mount", "loot")

LEAD_IN = 3        # seconds of lead-up when jumping to an event
DEATH_LEAD_IN = 6  # and to a death: what led to it
LUST_SECONDS = 40  # how long a lust's haste lasts: drawn as a bracket that long


@dataclass
class Span:
    start: float
    end: float
    kind: str                     # "kill", "wipe", "pull" (still going at the clip's end), "lust"
    text: str


def boss_spans(details: dict, length: float) -> list[Span]:
    """Each boss pull from its start to its kill or wipe (or the clip's end)."""
    spans = []
    for e in details.get("encounters", []):
        end = e.get("end")
        kind, lost = _ending(details, e)
        spans.append(Span(e["start"], end if end is not None else length, kind,
                          f"{e['name']}: {'killed' if kind == 'kill' else 'pulled' if end is None else lost[0]}"))
    return spans


def lust_spans(details: dict, length: float) -> list[Span]:
    return [Span(l["at"], min(length, l["at"] + LUST_SECONDS), "lust", lust_text(l))
            for l in details.get("lusts", [])]


def lust_text(lust: dict) -> str:
    who = f" ({short_name(lust['caster'])})" if lust.get("caster") else ""
    return f"{lust['name']}{who}"


@dataclass
class CastMark:
    at: float                     # seconds into the clip: when the spell went off
    spell: int
    name: str
    who: str = ""                 # the caster: "Name-Realm-Region"
    cast: float | None = None     # a hard cast's cast time, s
    result: str = ""              # "" (it went off), or "stopped": begun at `at`, never finished


def casters(details: dict) -> list[str]:
    """Who cast in a clip: the player recording first, then the others by how much they cast."""
    return [str(name) for name in details.get("casters") or []]


def casts(details: dict) -> list[CastMark]:
    """The group's casts in a clip, in time order ([] for clips without them)."""
    spells = details.get("spells") or {}
    names = casters(details)
    found = []
    for c in details.get("casts") or []:
        try:
            at, spell, who = float(c[0]), int(c[1]), names[int(c[2])]
            cast = float(c[3]) if len(c) > 3 and c[3] else None
            result = str(c[4]) if len(c) > 4 else ""
        except (TypeError, ValueError, IndexError):
            continue
        found.append(CastMark(at, spell, spells.get(str(spell), f"Spell {spell}"), who, cast, result))
    return sorted(found, key=lambda c: c.at)


# Hues far apart, for the spells cast most, most first.
SPELL_HUES = (210, 30, 120, 290, 0, 175, 55, 330, 250, 90)


def spell_hues(casts: list[CastMark]) -> dict[tuple[str, int], int]:
    """A colour hue for each player's spells cast most in a clip, so they're easy to tell apart;
    the rest have none (drawn grey). Keyed by (caster, spell ID)."""
    counts: dict[tuple[str, int], int] = {}
    for c in casts:
        counts[c.who, c.spell] = counts.get((c.who, c.spell), 0) + 1
    hues = {}
    for who in {who for who, _ in counts}:
        most = sorted((k for k in counts if k[0] == who), key=lambda k: -counts[k])
        hues.update(zip(most, SPELL_HUES, strict=False))   # the rest: no hue
    return hues


# Major cooldowns only: a colour per kind instead of per spell.
KIND_HUES = {cooldowns.OFFENSIVE: 0, cooldowns.HEALING: 120, cooldowns.DEFENSIVE: 210}


def cast_text(cast: CastMark) -> str:
    """For a tooltip: "1:23  Mage: Combustion (damage cooldown)", "... (cast 3.5 s)"."""
    notes = [f"cast {cast.cast:.1f} s"] if cast.cast else []
    if cast.result:
        notes.append("didn't finish")
    if cooldowns.kind(cast.spell):
        notes.append(f"{cooldowns.kind(cast.spell)} cooldown")
    return f"{mmss(cast.at)}  {short_name(cast.who)}: {cast.name}" + (
        f" ({', '.join(notes)})" if notes else "")


@dataclass
class EnemyMark:
    at: float                     # seconds into the clip: when the mob began casting it
    spell: int
    name: str
    who: str                      # the mob's name
    cast: float | None = None     # s until it went off or was kicked; None: an instant, or not known
    result: str = ""              # "" (it went off), "kicked" or "stopped"
    kicker: str = ""              # who kicked it
    count: int = 1                # how many mobs of that name cast it together (group_enemy_casts)

    @property
    def end(self) -> float:
        return self.at + (self.cast or 0)

    @property
    def label(self) -> str:
        """What its box says: "Earth Bolt", "✕ Earth Bolt" for one that didn't go off, "Earth
        Bolt ×3"."""
        return (f"✕ {self.name}" if self.result else self.name) + (
            f" ×{self.count}" if self.count > 1 else "")


def enemies(details: dict) -> list[str]:
    """The mobs that cast in a clip, the busiest first."""
    return [str(name) for name in details.get("enemies") or []]


def enemy_casts(details: dict) -> list[EnemyMark]:
    """The enemies' casts in a clip, in time order ([] for clips without them)."""
    spells = details.get("spells") or {}
    names = enemies(details)
    found = []
    for c in details.get("enemy_casts") or []:
        try:
            at, spell, who = float(c[0]), int(c[1]), names[int(c[2])]
            cast = float(c[3]) if len(c) > 3 and c[3] else None
            result = str(c[4]) if len(c) > 4 else ""
            kicker = str(c[5]) if len(c) > 5 else ""
        except (TypeError, ValueError, IndexError):
            continue
        found.append(EnemyMark(at, spell, spells.get(str(spell), f"Spell {spell}"), who, cast,
                               result, kicker))
    return sorted(found, key=lambda c: c.at)


# A mob's spell is spam when it's cast more than this many times in one minute (by every mob of
# that name) and never kicked. In real +10s: Ravenous Descendant's two spells 345, Unleashed
# Imps' Felfire Burst 141, a Beasttamer's Shoot 51; Earth Bolt, kicked all the time, 38.
SPAM_PER_MINUTE = 40


def enemy_spam(casts: list[EnemyMark]) -> set[tuple[str, int]]:
    """The (mob, spell ID) pairs that are spam (SPAM_PER_MINUTE)."""
    times: dict[tuple[str, int], list[float]] = {}
    kicked = set()
    for c in casts:
        times.setdefault((c.who, c.spell), []).append(c.at)
        if c.result == "kicked":
            kicked.add((c.who, c.spell))
    spam = set()
    for key, ts in times.items():
        if key in kicked or len(ts) <= SPAM_PER_MINUTE:
            continue
        ts.sort()
        if any(ts[i + SPAM_PER_MINUTE] - ts[i] < 60 for i in range(len(ts) - SPAM_PER_MINUTE)):
            spam.add(key)
    return spam


# Mobs of one name that begin the same spell within this long of the first are one box ("×3").
GROUP_SECONDS = 1.0


def group_enemy_casts(casts: list[EnemyMark]) -> list[EnemyMark]:
    """The enemies' casts with those cast together made one: mobs of the same name beginning the
    same spell within GROUP_SECONDS, all of which went off. The one kept is the first, with their
    count and the longest cast time."""
    grouped: list[EnemyMark] = []
    last: dict[tuple[str, int], EnemyMark] = {}
    for c in casts:
        first = last.get((c.who, c.spell))
        if first and not c.result and c.at - first.at <= GROUP_SECONDS:
            first.count += 1
            first.cast = max(first.cast or 0, c.cast or 0) or None
            continue
        c = EnemyMark(c.at, c.spell, c.name, c.who, c.cast, c.result, c.kicker)
        grouped.append(c)
        if c.result:
            last.pop((c.who, c.spell), None)
        else:
            last[c.who, c.spell] = c
    return grouped


# Coming up: the enemies' casts that end within this long, at most this many.
UPCOMING_SECONDS = 10
UPCOMING_ROWS = 6


def upcoming(casts: list[EnemyMark], now: float) -> list[tuple[float, EnemyMark]]:
    """(seconds until it goes off, or is kicked or stopped; the cast) for the enemies' casts
    that end in the next UPCOMING_SECONDS, the soonest first: those under way and those yet to
    begin."""
    found = [(c.end - now, c) for c in casts if now < c.end <= now + UPCOMING_SECONDS]
    return sorted(found, key=lambda pair: pair[0])[:UPCOMING_ROWS]


def enemy_hues(casts: list[EnemyMark]) -> dict[tuple[str, int], int]:
    """A colour hue for the enemies' spells cast most in a clip; the rest have none (grey).
    Keyed by (mob, spell ID)."""
    counts: dict[tuple[str, int], int] = {}
    for c in casts:
        counts[c.who, c.spell] = counts.get((c.who, c.spell), 0) + 1
    most = sorted(counts, key=lambda k: -counts[k])
    return dict(zip(most, SPELL_HUES, strict=False))


def enemy_text(cast: EnemyMark) -> str:
    """For a tooltip: "1:23  Tender: Earth Bolt (cast 2.0 s, kicked by Me)"."""
    notes = [f"cast {cast.cast:.1f} s"] if cast.cast else []
    if cast.result == "kicked":
        notes.append(f"kicked by {short_name(cast.kicker)}" if cast.kicker else "kicked")
    elif cast.result:
        notes.append("didn't finish")
    if cast.count > 1:
        notes.append(f"{cast.count} at once")
    return f"{mmss(cast.at)}  {cast.who}: {cast.name}" + (f" ({', '.join(notes)})" if notes else "")


def seek_target(at: float, kind: str = "") -> float:
    """Where jumping to an event starts playing: a few seconds before it, a few more for a
    death."""
    return max(0.0, at - (DEATH_LEAD_IN if kind == "death" else LEAD_IN))


def amount_text(amount: float) -> str:
    """Damage for people: 532k, 1.2M."""
    if amount >= 1e6:
        return f"{amount / 1e6:.1f}M"
    return f"{amount / 1e3:.0f}k" if amount >= 1e3 else f"{amount:.0f}"


def hit_text(hit: dict) -> str:
    """"Septic Spatter (Venom Leech)", "Falling"."""
    return f"{hit.get('spell') or '?'}" + (f" ({hit['by']})" if hit.get("by") else "")


def killed_by(death: dict) -> str:
    """What killed the player, from the death's hits: "Septic Spatter (Venom Leech), 532k"; ""
    when the details don't say (cut by an older version, or nothing hit them)."""
    hits = [h for h in death.get("hits") or [] if isinstance(h, dict)]
    hit = next((h for h in hits if h.get("killing")), hits[-1] if hits else None)
    return f"{hit_text(hit)}, {amount_text(hit.get('amount') or 0)}" if hit else ""


def highlight_around(kind: str, at: float, end: float | None, length: float) -> tuple[float, float]:
    """A highlight's first marks for an event row: a boss pull from just before the pull to just
    after its kill or wipe, a death with the lead-up to it, a lust and what it was used for."""
    if kind in ("kill", "wipe", "pull") and end is not None:
        start, stop = at - 5, end + 5
    elif kind == "pull":
        start, stop = at - 5, length   # still going when the clip ends
    elif kind in ("kill", "wipe"):   # the moment itself
        start, stop = at - 20, at + 10
    elif kind in ("death", "level", "elite", *NOTED):
        start, stop = at - 15, at + 10
    else:   # a lust, the run's start
        start, stop = at - 5, at + 30
    return max(0.0, start), min(length, stop)


@dataclass
class EventRow:
    at: float | None              # None: a heading, nothing to jump to
    kind: str                     # as Marker.kind; "hit" under a death; "kick", "dispel"
    text: str
    detail: str = ""
    children: list["EventRow"] = field(default_factory=list)


def death_row(death: dict) -> EventRow:
    """A death's row: who, what killed them, and under it the last hits before it."""
    hits = [h for h in death.get("hits") or [] if isinstance(h, dict)]
    return EventRow(death["at"], "death", f"{short_name(death['name'])} died", killed_by(death),
                    [EventRow(max(0.0, death["at"] + (h.get("at") or 0)), "hit", hit_text(h),
                              amount_text(h.get("amount") or 0)) for h in hits])


def event_rows(details: dict, best: dict | None = None) -> list[EventRow]:
    """The clip's events for the list beside the video: each boss pull as a row holding the
    deaths and lusts during it and its kill or wipe; everything else on its own, in time order.
    best: the details of the run to compare its boss kills with (best_run's)."""
    rows: list[EventRow] = []
    is_moment = details.get("kind") == "moment"
    moments = _moment_items(details) if is_moment else []
    offset = details.get("run_offset")
    if offset is not None:
        if not is_moment:
            rows.append(EventRow(offset, "start", "Run starts"))
        elif moments and any(at - offset > 1 for at, kind, _ in moments if kind != "death"):
            rows.append(EventRow(offset, "start", "Fight starts"))
    loose = [EventRow(at, kind, what) for at, kind, what in moments + _mark_items(details)]
    loose += [death_row(d) for d in details.get("deaths", [])]
    loose += [EventRow(l["at"], "lust", lust_text(l)) for l in details.get("lusts", [])]
    mine, theirs = boss_times(details), boss_times(best or {})
    for e in details.get("encounters", []):
        end = e.get("end")
        kind, lost = _ending(details, e)
        inside = [r for r in loose if e["start"] <= r.at <= (end if end is not None else float("inf"))]
        loose = [r for r in loose if r not in inside]
        deaths = sum(r.kind == "death" for r in inside)
        detail = ("killed in " if kind == "kill" else "" if end is None else lost[1]) \
            + (mmss(end - e["start"]) if end is not None else "pulled")
        if kind == "kill" and e.get("forces") is not None:
            detail += f" · {e['forces']:.2f}% forces"
        if deaths:
            detail += f" · {deaths} death{'s' if deaths != 1 else ''}"
        if kind == "kill" and e["name"] in theirs and e["name"] in mine:
            detail += f" · at {mmss(mine[e['name']])}, {split_text(mine[e['name']] - theirs[e['name']])}"
        children = sorted(inside, key=lambda r: r.at)
        if end is not None:
            children.append(EventRow(end, kind, "Killed" if kind == "kill" else lost[2]))
        rows.append(EventRow(e["start"], kind, e["name"], detail, children))
    rows += loose
    return sorted(rows, key=lambda r: r.at)


# ── Comparing a key with your best ──

def boss_times(details: dict) -> dict[str, float]:
    """How far into the run each boss died, s, by its name."""
    start = details.get("run_offset") or 0.0
    return {e["name"]: e["end"] - start for e in details.get("encounters") or []
            if e.get("killed") and e.get("end") is not None}


def split_text(seconds: float) -> str:
    """"0:35 faster than best", "1:02 slower than best", "level with best"."""
    if abs(seconds) < 1:
        return "level with best"
    return f"{mmss(abs(seconds))} {'faster' if seconds < 0 else 'slower'} than best"


def _is_key(clip: ClipInfo) -> bool:
    return (clip.level is not None and not clip.highlight and not clip.is_raid
            and not clip.is_moment and not clip.is_session)


def best_run(clip: ClipInfo, clips: list[ClipInfo]) -> ClipInfo | None:
    """The clip to compare a key's boss kills with: the fastest completed key of the same dungeon
    at its level or higher, among the other clips; None without one, or for a clip that isn't a
    key's."""
    if not _is_key(clip):
        return None
    run = clip.details.get("run_start")
    others = [c for c in clips if _is_key(c) and c.path != clip.path and c.dungeon == clip.dungeon
              and c.result == "completed" and c.timer and c.level >= clip.level
              and c.details.get("encounters") and (run is None or c.details.get("run_start") != run)]
    return min(others, key=lambda c: c.timer, default=None)


# ── Two clips side by side ──

def comparable(clip: ClipInfo, clips: list[ClipInfo]) -> list[ClipInfo]:
    """The clips worth watching beside this one, the newest first: pulls of the same boss, or
    runs of the same dungeon. No copies or highlights."""
    def whole(c):
        return not (c.is_session or c.is_moment or c.highlight or c.chat_hidden or c.is_tale)
    if not whole(clip):
        return []
    return sorted((c for c in clips if whole(c) and c.path != clip.path
                   and c.dungeon == clip.dungeon and c.is_raid == clip.is_raid),
                  key=lambda c: c.started, reverse=True)


def compare_title(clip: ClipInfo) -> str:
    """"Avanoxx, pull 3 · LFR Kill · Tue 12-22 19:03"."""
    name = f"{clip.dungeon}, pull {clip.pull}" if clip.pull else \
        f"{clip.dungeon} +{clip.level}" if clip.level else clip.dungeon
    when = time.strftime("%a %m-%d %H:%M", time.localtime(clip.started))
    return " · ".join(t for t in (name, clip.result_text, when) if t)


def align_points(details: dict) -> dict[str, float]:
    """The points a clip can be lined up at, by name: a pull, or a run's start and each boss's
    first pull and kill."""
    pulls = details.get("encounters") or []
    if details.get("kind") == "raid" and pulls:
        return {"The pull": pulls[0]["start"]}
    points = {"The start": details.get("run_offset") or 0.0}
    for e in pulls:
        points.setdefault(f"{e['name']}: pull", e["start"])
        if e.get("killed") and e.get("end") is not None:
            points[f"{e['name']}: kill"] = e["end"]
    return points


def common_points(left: dict, right: dict) -> list[tuple[str, float, float]]:
    """(name, time in the left clip, time in the right) of the points both have; their
    beginnings when they have none."""
    a, b = align_points(left), align_points(right)
    return [(name, a[name], b[name]) for name in a if name in b] or [("The beginning", 0.0, 0.0)]


def best_text(best: ClipInfo) -> str:
    """For the clip's facts: "best +12 in 24m10s (2026-11-01)"."""
    m, sec = divmod(int(best.timer), 60)
    return f"best +{best.level} in {m}m{sec:02d}s ({time.strftime('%Y-%m-%d', time.localtime(best.started))})"


# ── Kicks and dispels ──

def dispels(details: dict) -> list[tuple[float, str, str, str]]:
    """(at, who, the spell taken off, whom it was on) of the group's dispels, in time order."""
    spells = details.get("spells") or {}
    found = []
    for d in details.get("dispels") or []:
        try:
            found.append((float(d[0]), str(d[1]), spells.get(str(int(d[2])), f"Spell {d[2]}"), str(d[3])))
        except (TypeError, ValueError, IndexError):
            continue
    return sorted(found)


def has_kicks(details: dict) -> bool:
    """Whether the clip has anything for the Kicks list."""
    return bool(details.get("dispels")) or any(len(c) > 4 and c[4] == "kicked"
                                               for c in details.get("enemy_casts") or [])


def kick_rows(details: dict) -> list[EventRow]:
    """The Kicks list: who kicked how often (everyone in the group, the most first), with each
    kick under them; the spells that were kicked at least once and still went off, with each time
    they did; who dispelled how often."""
    casts = enemy_casts(details)
    kicks = [c for c in casts if c.result == "kicked"]
    rows: list[EventRow] = []
    if kicks:
        by: dict[str, list[EnemyMark]] = {name: [] for name in casters(details)}
        for c in kicks:
            by.setdefault(c.kicker or "?", []).append(c)
        rows.append(EventRow(None, "", "Kicks", f"{len(kicks)}", [
            EventRow(None, "", short_name(who), f"{len(theirs)} kick{'s' if len(theirs) != 1 else ''}",
                     [EventRow(c.at, "kick", f"{c.name} ({c.who})") for c in theirs])
            for who, theirs in sorted(by.items(), key=lambda kv: -len(kv[1]))]))
        kickable = {(c.who, c.spell) for c in kicks}
        through: dict[tuple[str, int], list[EnemyMark]] = {}
        for c in casts:
            if not c.result and (c.who, c.spell) in kickable:
                through.setdefault((c.who, c.spell), []).append(c)
        if through:
            kicked = {key: sum((c.who, c.spell) == key for c in kicks) for key in through}
            rows.append(EventRow(None, "", "Got through", f"{sum(map(len, through.values()))}", [
                EventRow(None, "", f"{theirs[0].name} ({who})",
                         f"{len(theirs)} went off, {kicked[who, spell]} kicked",
                         [EventRow(c.at, "kick", "Went off", f"cast {c.cast:.1f} s" if c.cast else "")
                          for c in theirs])
                for (who, spell), theirs in sorted(through.items(), key=lambda kv: -len(kv[1]))]))
    found = dispels(details)
    if found:
        by_player: dict[str, list] = {}
        for d in found:
            by_player.setdefault(d[1], []).append(d)
        rows.append(EventRow(None, "", "Dispels", f"{len(found)}", [
            EventRow(None, "", short_name(who), f"{len(theirs)} dispel{'s' if len(theirs) != 1 else ''}",
                     [EventRow(at, "dispel", spell, f"off {short_name(target)}")
                      for at, _who, spell, target in theirs])
            for who, theirs in sorted(by_player.items(), key=lambda kv: -len(kv[1]))]))
    return rows


# ── YouTube ──

YOUTUBE_UPLOAD_URL = "https://www.youtube.com/upload"


def chapter_time(seconds: float) -> str:
    """A YouTube chapter time: "4:05", or "1:02:05" past an hour."""
    h, rest = divmod(int(max(0, seconds)), 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}" if h else mmss(rest)


def youtube_chapters(details: dict) -> list[tuple[float, str]]:
    """The clip's chapters: the start, the run starting and each boss pull, or [] when that's
    too few for YouTube (it wants 3 or more, starting at 0:00, each 10 s or longer)."""
    marks = [(0.0, "Start")]
    if details.get("run_offset"):
        marks.append((details["run_offset"], "Run starts"))
    pulls: dict[str, int] = {}
    for e in sorted(details.get("encounters", []), key=lambda e: e["start"]):
        pulls[e["name"]] = pulls.get(e["name"], 0) + 1
        result = "" if e.get("end") is None else " (kill)" if e.get("killed") else f" ({_ending(details, e)[1][0]})"
        again = f" pull {pulls[e['name']]}" if pulls[e["name"]] > 1 else ""
        marks.append((e["start"], f"{e['name']}{again}{result}"))
    chapters = []
    for at, text in marks:
        if not chapters or at - chapters[-1][0] >= 10:
            chapters.append((at, text))
    return chapters if len(chapters) >= 3 else []


def youtube_description(clip: ClipInfo) -> str:
    """A description to paste into YouTube's upload page (which takes the title from the file
    name): the run in a sentence, then its chapters."""
    if not clip.result and not clip.is_raid:
        return ""   # a clip of something that isn't a run
    if clip.is_session:
        about = f"{clip.dungeon}, {clip.length}"
    elif clip.is_raid:
        about = f"{clip.raid}: {clip.dungeon}, {clip.label}, pull {clip.pull}, {clip.length}"
    else:
        about = f"{clip.dungeon} {clip.label}, {clip.length}"
    facts = [about, time.strftime("%Y-%m-%d", time.localtime(clip.started))]
    if clip.deaths is not None:
        facts.append(f"{clip.deaths} death{'s' if clip.deaths != 1 else ''}")
    lines = [", ".join(facts) + "."]
    chapters = youtube_chapters(clip.details)
    if chapters:
        lines += ["", *(f"{chapter_time(at)} {text}" for at, text in chapters)]
    # YouTube refuses descriptions with angle brackets.
    return "\n".join(lines).replace("<", "").replace(">", "") + "\n"


# ── The settings window's checks ──

OK, INFO, WARNING, ERROR = "ok", "info", "warning", "error"


@dataclass
class Check:
    level: str                    # OK, INFO, WARNING or ERROR
    text: str


def size_text(size: int) -> str:
    """A file size, e.g. 3.4 GB or 870 MB."""
    return f"{size / 1e9:.1f} GB" if size >= 1e9 else f"{size / 1e6:.0f} MB"


def field_checks(data: dict, free_gb=None) -> dict[str, Check]:
    """A line under each settings field saying what's wrong with it, or what it found. data is
    shaped like config.DEFAULTS; free_gb(path) is shutil.disk_usage's free space (for tests)."""
    if free_gb is None:
        def free_gb(path):
            return shutil.disk_usage(path).free / 1e9
    checks: dict[str, Check] = {}
    p, r, s = data["paths"], data["recorder"], data["storage"]

    folder = p["combat_log_dir"].strip()
    if not data["wow"]["enabled"]:
        pass   # only WoW writes one
    elif not folder:
        checks["combat_log_dir"] = Check(ERROR, "Needed: the Logs folder next to WoW's _retail_ folder")
    else:
        hint = combat_log_hint(folder)
        checks["combat_log_dir"] = Check(ERROR if hint == "Folder not found" else
                                         OK if hint.startswith("Newest") else WARNING, hint)

    out = p["output_dir"].strip()
    if not out:
        checks["output_dir"] = Check(ERROR, "Needed: where recordings and clips go")
    else:
        path = Path(out).expanduser()
        existing = next((f for f in (path, *path.parents) if f.exists()), None)
        if existing is None or not existing.is_dir():
            checks["output_dir"] = Check(ERROR, "Not a folder")
        elif not os.access(existing, os.W_OK):
            checks["output_dir"] = Check(ERROR, f"Can't write in {existing}")
        else:
            try:
                free = f"{free_gb(existing):.0f} GB free"
            except OSError:
                free = ""
            checks["output_dir"] = (Check(OK, free) if path.is_dir() else
                                    Check(INFO, "Will be created when you save" + (f" ({free})" if free else "")))

    try:
        cmd = shlex.split(r["command"])
    except ValueError:
        cmd = None
    if not cmd:
        checks["recorder_command"] = Check(ERROR, "Needed: gpu-screen-recorder, or the Flatpak's command")
    elif not shutil.which(os.path.expanduser(cmd[0])):
        checks["recorder_command"] = Check(ERROR, f"{cmd[0]} isn't installed")
    else:
        checks["recorder_command"] = Check(OK, "Found")

    hook = data["hooks"]["after_clips"].strip()
    if hook:
        try:
            first = os.path.expanduser(shlex.split(hook)[0])
            checks["after_clips"] = (Check(OK, "Found") if shutil.which(first) else
                                     Check(WARNING, f"{first} isn't there or can't be run"))
        except (ValueError, IndexError):
            checks["after_clips"] = Check(ERROR, "Unclosed quote")

    bad = [i for i, url in enumerate(data["discord"]["webhook_urls"], 1)
           if url.strip() and not url.strip().startswith("https://")]
    if bad:
        checks["webhooks"] = Check(ERROR, "Not a webhook link (they start with https://): "
                                          + ", ".join(f"#{i}" for i in bad))

    missing = [f for f in data["clips"].get("other_folders", [])
               if f.strip() and not Path(f).expanduser().is_dir()]
    if missing:
        checks["other_folders"] = Check(WARNING, "Not found (not mounted?): " + ", ".join(missing))

    w = data["wildstar"]
    if w["enabled"]:
        folder = w["data_dir"].strip()
        if folder and wildstar.is_data_dir(Path(folder).expanduser()):
            checks["wildstar_dir"] = Check(OK, "Found")
        else:
            checks["wildstar_dir"] = Check(WARNING, (
                "Not WildStar's data folder: it ends in AppData/Roaming/NCSOFT/WildStar" if folder
                else "Needed for clips. Start WildStar once and click Find it, or pick the folder"))

    if s["stop_below_gb"] >= s["min_free_gb"] > 0:
        checks["stop_below_gb"] = Check(WARNING, "Recording stops before the warning comes: "
                                                 "set it below \"Warn below\"")
    return checks


def missing_tools() -> list[str]:
    """The programs the service runs that aren't installed."""
    return [t for t in ("ffmpeg", "ffprobe", "grep") if not shutil.which(t)]


# ── The setup checklist on the main window ──

@dataclass
class Step:
    ok: bool
    title: str
    hint: str = ""                # what to do when it isn't ok
    needed: bool = True           # False: recording works without it; worth a look


def setup_checklist(cfg, service_state: str) -> list[Step]:
    """What the app needs, each ticked or not. cfg is a config.Config (None: no config yet)."""
    if cfg is None:
        return [Step(False, "Set up", "Open Settings and choose your game.")]
    recorder = cfg.recorder_command[0] if cfg.recorder_command else ""
    missing = missing_tools()
    out = cfg.output_dir
    wild = []
    if cfg.wildstar:
        wild = [Step(wildstar.addon_status(cfg.wildstar_dir) in (addon.INSTALLED, addon.OLD),
                     "WildStar's add-on installed",
                     "WildStar gets no clips without it: Settings > Game and capture.", needed=False)]
    return [
        Step(bool(recorder and shutil.which(os.path.expanduser(recorder))),
             "gpu-screen-recorder installed",
             "Install gpu-screen-recorder from your distribution or Flathub, then check the "
             "command in Settings > Advanced."),
        Step(not missing, "ffmpeg, ffprobe and grep installed",
             f"Install {', '.join(missing)}: clips can't be cut without "
             f"{'them' if len(missing) > 1 else 'it'}." if missing else ""),
        *(_wow_steps(cfg) if cfg.wow else []),
        Step(bool(out and out.is_dir() and os.access(out, os.W_OK)), "Output folder ready",
             "Settings > Game and capture: a folder you can write to (is the drive mounted?)."),
        Step(service_state in ("active", "activating"), "Recorder service running",
             "Start it from the tray menu, or Save in Settings."),
        *wild,
    ]


def _wow_steps(cfg) -> list[Step]:
    hint = combat_log_hint(str(cfg.combat_log_dir)) if cfg.combat_log_dir else "Folder not found"
    version, advanced = newest_log_header(cfg.combat_log_dir)
    return [
        Step(hint != "Folder not found", "Combat log folder found",
             "Settings > Game and capture: the Logs folder next to WoW's _retail_ folder."),
        Step(hint.startswith("Newest"), "Combat logging on",
             "No combat log in that folder yet. In WoW: Options > Network > Advanced Combat "
             "Logging, then type /combatlog (each time you log in), or let an addon such as "
             "SimpleCombatLogger or AutoCombatLogger do it."),
        Step(advanced is not False, "Advanced Combat Logging on",
             "The newest combat log was written without it, so enemy forces can be off. In WoW: "
             "Options > Network > Advanced Combat Logging.", needed=False),
        Step(version is None or version <= combatlog.LOG_VERSION, "Combat log version known",
             f"WoW now writes combat log version {version}, newer than this app knows: clips may "
             "miss details until the app is updated.", needed=False),
    ]


def newest_log_header(folder: Path | None) -> tuple[int | None, bool | None]:
    """combatlog.log_header of the newest combat log under folder; (None, None) without one."""
    if not folder or not folder.is_dir():
        return None, None
    newest, _ = _newest_log(folder)
    return combatlog.log_header(Path(newest[2])) if newest else (None, None)


# ── The settings window's About page ──

def license_text() -> str | None:
    """The GPL's full text as installed with the app (the wheel's dist-info, which every package
    installs too), or a source checkout's LICENSE; None if neither is there."""
    from importlib import metadata

    from .. import APP_NAME
    try:
        text = metadata.distribution(APP_NAME).read_text("licenses/LICENSE")
    except metadata.PackageNotFoundError:
        text = None
    if not text:
        checkout = Path(__file__).resolve().parents[3] / "LICENSE"
        try:
            text = checkout.read_text()
        except OSError:
            return None
    return text


# ── Full sessions ──

# "2026-10-12_16-39-07.mkv": when the recording started
_RECORDING_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})-(\d{2})")


def hours_minutes(seconds: float) -> str:
    """2h14m, or 34m05s under an hour."""
    h, rest = divmod(int(max(0, seconds)), 3600)
    return f"{h}h{rest // 60:02d}m" if h else f"{rest // 60}m{rest % 60:02d}s"


def shift_run(run: dict, by: float) -> dict:
    """A clip's details with every time moved by `by` seconds: from the clip's start to the
    recording's."""
    def moved(t):
        return None if t is None else round(t + by, 1)
    out = dict(run)
    out["run_offset"] = moved(run.get("run_offset") or 0.0)
    out["encounters"] = [{**e, "start": moved(e["start"]), "end": moved(e.get("end"))}
                         for e in run.get("encounters", [])]
    out["deaths"] = [{**d, "at": moved(d["at"])} for d in run.get("deaths", [])]
    out["lusts"] = [{**lust, "at": moved(lust["at"])} for lust in run.get("lusts", [])]
    out.pop("marks", None)   # the recording has its own
    return out


def session_info(path: Path, details: dict, clips: list[dict], cut: bool = True) -> ClipInfo | None:
    """A full recording as a ClipInfo, so the browser lists it like a clip. details: its own
    details file (session_details); recordings made before those existed have none, and their
    runs come from the clips cut from them (clips: those clips' details). None for a file that
    isn't a recording of this app's."""
    runs = details.get("runs")
    start = details.get("recording_start")
    if start is None:
        m = _RECORDING_NAME.match(path.name)
        if not m:
            return None
        day, hh, mm, ss = m.groups()
        start = time.mktime(time.strptime(f"{day} {hh}:{mm}:{ss}", "%Y-%m-%d %H:%M:%S"))
    if runs is None:
        runs = [shift_run(c, c["clip_start"] - start) for c in clips if c.get("clip_start")]
    runs = sorted(runs, key=lambda r: r.get("run_offset") or 0)
    length = details.get("length")
    names = list(dict.fromkeys(r.get("raid") or r["dungeon"] for r in runs))
    wild = details.get("game") == wildstar.NAME
    title = (", ".join(names) if names else "Not cut into clips yet" if not cut
             else wildstar.NAME if wild else "No runs")
    merged = {
        "clip_length": length,
        "runs": runs,
        "encounters": [e for r in runs for e in r.get("encounters", [])],
        "deaths": [d for r in runs for d in r.get("deaths", [])],
        "lusts": [lust for r in runs for lust in r.get("lusts", [])],
        "marks": details.get("marks") or [],
        "keep": bool(details.get("keep")),
        "player": details.get("player"),
        "casters": details.get("casters") or [],
        "casts": details.get("casts") or [],
        "spells": details.get("spells") or {},
        "enemies": details.get("enemies") or [],
        "enemy_casts": details.get("enemy_casts") or [],
        **({"dispels": details["dispels"]} if isinstance(details.get("dispels"), list) else {}),
    }
    if wild:
        merged["game"] = wildstar.NAME
    n = len(runs)
    # Before it's cut, how many deaths and bosses it has isn't known yet.
    known = cut or bool(runs)
    pulls = sum(r.get("kind") == "raid" for r in runs)
    counts = [f"{k} {word}{'s' if k != 1 else ''}"
              for k, word in ((n - pulls, "run"), (pulls, "pull")) if k]
    chip = (", ".join(counts) or "Session") if cut else "Not cut yet"
    deaths = (sum(kind == "death" for _, kind, _ in _mark_items(merged)) if wild
              else sum(r.get("deaths_total", 0) for r in runs))
    return ClipInfo(path, start, title, None, "", "session" if cut else "uncut",
                    hours_minutes(length) if length else "", deaths if known else None,
                    sum(r.get("bosses_killed", 0) for r in runs) if known and not wild else None,
                    bool(details.get("keep")), merged, chip=chip)


def session_highlight_base(details: dict, start: float, end: float, started: float) -> dict:
    """The details a highlight of a full session is made from: those of the run most inside
    start..end, with the session's casts. With no run in it, a plain "Highlight" (started:
    the recording's start)."""
    def overlap(r):
        r_start = r.get("run_offset") or 0.0
        r_end = r_start + (r.get("run_end") or 0.0) - (r.get("run_start") or 0.0)
        return min(end, r_end) - max(start, r_start)
    best = max(details.get("runs") or [], key=overlap, default=None)
    if best is None or overlap(best) <= 0:
        best = {"dungeon": "Highlight", "label": "", "result": "", "run_start": started + start}
    return {**best, "marks": details.get("marks") or [], "casts": details.get("casts") or [], "spells": details.get("spells") or {},
            "player": details.get("player"), "casters": details.get("casters") or [],
            **_game_key(details), **_enemy_keys(details)}


def _game_key(details: dict) -> dict:
    return {"game": details["game"]} if details.get("game") else {}


def _enemy_keys(details: dict) -> dict:
    """A recording's enemies' casts, for details made from it; nothing for one cut before 1.3.4,
    so add-casts still sees those as without them."""
    if not isinstance(details.get("enemies"), list):
        return {}
    return {"enemies": details["enemies"], "enemy_casts": details.get("enemy_casts") or [],
            **({"dispels": details["dispels"]} if isinstance(details.get("dispels"), list) else {})}


def session_copy_details(clip: ClipInfo) -> dict:
    """The details of a copy of a full session (chat hidden), shaped like a session's."""
    d = clip.details
    return {"recording_start": clip.started, "length": d.get("clip_length"), "runs": d.get("runs", []),
            "marks": d.get("marks") or [], "keep": False, "chat_hidden": True, "player": d.get("player"),
            "casters": d.get("casters"), "casts": d.get("casts"), "spells": d.get("spells"),
            **_game_key(d), **_enemy_keys(d)}


def load_sessions(processed_dir: Path, sessions_dir: Path, clips_dir: Path, read_sidecar,
                  recording_now: str | None = None, min_bytes: int = 1_000_000) -> list[ClipInfo]:
    """Every full recording, newest first: the cut ones in processed/ and those still waiting in
    sessions/, but not the one being recorded or failed starts (under min_bytes)."""
    by_recording: dict[str, list[dict]] | None = None

    def clips_of(name: str) -> list[dict]:
        """The details of the clips cut from a recording. All clips' are read for the first one
        asked about: there can be hundreds, and most recordings list their own runs."""
        nonlocal by_recording
        if by_recording is None:
            by_recording = {}
            # The .json files, not the videos: a clip moved elsewhere leaves its details here.
            for f in clips_dir.glob("*.json") if clips_dir.is_dir() else ():
                try:
                    details = read_sidecar(f)
                except (OSError, ValueError):
                    continue
                if details.get("recording"):
                    by_recording.setdefault(details["recording"], []).append(details)
        return by_recording.get(name, [])
    found = []
    for folder, cut in ((processed_dir, True), (sessions_dir, False)):
        if not folder.is_dir():
            continue
        for f in folder.iterdir():
            if f.suffix not in (".mkv", ".mp4") or str(f) == recording_now:
                continue
            try:
                if not f.is_file() or f.stat().st_size < min_bytes:
                    continue
                details = read_sidecar(f)
                if not cut:   # what it has so far is only for cutting it, but for the game
                    details = _game_key(details)
                info = session_info(f, details, clips_of(f.name) if details.get("runs") is None
                                    else [], cut)
            except (OSError, ValueError, TypeError, KeyError):
                info = None
            if info:
                found.append(info)
    return sorted(found, key=lambda c: c.started, reverse=True)


def session_event_rows(details: dict) -> list[EventRow]:
    """A full session's events: a row per dungeon run holding its boss pulls (each holding its
    deaths and lusts, as event_rows makes them)."""
    rows = []
    for r in details.get("runs", []):
        inner = [row for row in event_rows(r) if row.kind != "start"]
        deaths = r.get("deaths_total") or 0
        detail = r.get("run_length", "") + (f" · {deaths} death{'s' if deaths != 1 else ''}"
                                             if deaths else "")
        rows.append(EventRow(r.get("run_offset") or 0.0, "start",
                             f"{r['dungeon']} {r.get('label', '')}".strip()
                             + (f" pull {r['pull']}" if r.get("pull") else ""), detail, inner))
    rows += [EventRow(at, kind, what) for at, kind, what in _mark_items(details)]
    return sorted(rows, key=lambda r: r.at)
