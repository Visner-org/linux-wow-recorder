"""WildStar (when [wildstar] is enabled): finds the running game and its data folder, installs the
Journey add-on (addon/Journey), and turns what that wrote down into clips. WildStar writes
no combat log; it saves an add-on's notes at logout or /reloadui, so its recordings are cut once
the game is closed."""

import json
import logging
import os
import re
import shutil
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .addon import INSTALLED, MISSING, OLD
from .combatlog import MOMENT_DEATH, Death, Encounter, Moment, Run, group_moments
from .config import FIGHTS_ALL, STATE_DIR
from .detect import _args

log = logging.getLogger(__name__)

NAME = "WildStar"          # the game's name, its window's title and its sound's
ADDON = "Journey"
OLD_ADDON = "FightNotes"   # its name up to 2.0.4: taken out, its saved notes still read
ADDON_SOURCE = Path(__file__).parent / "addon" / ADDON
NOTES_FILE = f"{ADDON}_0_Acct.xml"
# addon_status, besides addon.py's: the data folder isn't set, or isn't WildStar's.
NO_GAME = "no wildstar"
# ... or another author's add-on has the same name. It's never replaced or removed.
CLASH = "another add-on"
CLASH_TEXT = f"another add-on named {ADDON} is in its Addons folder, and was left alone."
AUTHORS = ("Visner-org", "Visner")   # ours; the second is on copies from before it came with the app
# The data folders the app put the add-on in, for uninstalling.
INSTALLED_IN = STATE_DIR / "wildstar-addon.json"
# What another player is called in the notes, and in clips.
A_PLAYER = "a player"
# ... and what's killed without having been in combat: eggs, crates and the like.
SOMETHING = "something"
# Video kept either side of a fight, in seconds. Fights whose clips would overlap share one.
PAD = 5
# A foe can enter combat a moment before the player does.
FOE_LEAD = 3
# What the app knows by name: a stay in one of these is a clip of its own (find_dungeons).
KNOWN = {
    "Dungeon": ("Stormtalon's Lair", "Ruins of Kel Voreth", "Skullcano", "Sanctuary of the Swordmaiden",
                "Protogames Academy", "Ultimate Protogames", "Coldblood Citadel"),
    "Adventure": ("The Hycrest Insurrection", "War of the Wilds", "The Siege of Tempest Refuge",
                  "The Malgrave Trail", "Riot in the Void", "Crimelords of Whitevale"),
    "Expedition": ("Infestation", "Outpost M-13", "Rage Logic", "Deep Space Exploration",
                   "Space Madness", "Fragment Zero", "Evil from the Ether"),
    "Raid": ("Genetic Archives", "Datascape", "Redmoon Terror"),
    "Battleground": ("Walatiki Temple", "Halls of the Bloodsworn", "Daggerstone Pass"),
}
GUESS = "Best guess"               # the label of a match whose name the app doesn't know
UNNAMED = "Dungeon or match"       # ... and its name, when the notes have none
# A loading screen this long before "match entered" (or a known zone's name) belongs to it.
ENTER = 60
# The add-on loading again this soon is a /reloadui, not another time playing.
RELOAD = 300
SHORTEST = 60                      # a shorter stay is no dungeon
# A foe marked in a dungeon's clip: this many times the health usual there, or this rank.
TOUGH_HEALTH, TOUGH_RANK = 3, 4
# Outside dungeons, a foe of this rank counts as a boss (the game's ranks: 4 Superior, 5 Prime).
BOSS_RANK = 4
MULTI_KILL = 3   # this many kills in one fight are one

Note = tuple[float, str, str]   # time, kind, text


def find_game(proc: Path = Path("/proc")) -> tuple[str, str, int] | None:
    """(NAME, its sound's name, process ID) of the running game, or None. The game's own
    process has its options as its whole command line: "/auth <server> ... /SettingsKey
    WildStar"."""
    pids = []
    for pid_dir in proc.iterdir():
        if pid_dir.name.isdigit():
            args = _args(pid_dir)
            if args and args[0] == "/auth" and NAME in args:
                pids.append(int(pid_dir.name))
    return (NAME, NAME, max(pids)) if pids else None


def alive(pid: int, proc: Path = Path("/proc")) -> bool:
    """True if pid is still a running WildStar."""
    args = _args(proc / str(pid))
    return bool(args) and args[0] == "/auth" and NAME in args


# ── Its data folder, and the add-on in it ──

# In a Wine prefix, where WildStar keeps its settings, add-ons and what those saved.
DATA_DIR = "drive_c/users/*/AppData/Roaming/NCSOFT/WildStar"
# The usual places for Wine prefixes, from the home folder (Lutris, Heroic, Bottles, Faugus, Steam,
# umu, plain Wine, and private servers' launchers).
PREFIXES = (".wine", "Games", "Games/*", "Games/*/pfx", "Games/Heroic/Prefixes/*",
            "Games/Heroic/Prefixes/default/*", "Games/Heroic/Prefixes/default/*/pfx", "Games/umu/*",
            "Faugus/*", ".local/share/wineprefixes/*", ".local/share/*/prefix", ".local/share/*/pfx",
            ".local/share/bottles/bottles/*",
            ".var/app/com.usebottles.bottles/data/bottles/bottles/*",
            ".local/share/Steam/steamapps/compatdata/*/pfx",
            ".steam/steam/steamapps/compatdata/*/pfx",
            ".var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/compatdata/*/pfx")


def is_data_dir(folder: Path | None) -> bool:
    """Whether folder is where WildStar keeps its settings (not where it's installed, which has
    the same name). False too while it can't be read (a drive that stopped answering)."""
    try:
        return folder is not None and any(
            (folder / name).exists() for name in ("AddonSaveData", "Addons.xml", "User.ini", "Addons"))
    except OSError:
        return False


def _running_prefix(proc: Path) -> Path | None:
    """The running game's Wine prefix, from its environment."""
    found = find_game(proc)
    if not found:
        return None
    try:
        raw = (proc / str(found[2]) / "environ").read_bytes()
    except OSError:
        return None
    values = dict(v.split(b"=", 1) for v in raw.split(b"\0") if b"=" in v)
    for name, under in ((b"WINEPREFIX", ""), (b"STEAM_COMPAT_DATA_PATH", "pfx")):
        if values.get(name):
            return Path(os.fsdecode(values[name])) / under
    return None


def find_data_dir(proc: Path = Path("/proc"), home: Path | None = None) -> Path | None:
    """WildStar's data folder: the running game's, or else the one used last in the usual places
    for Wine prefixes. Only those are looked in, not the whole disk."""
    home = home or Path.home()
    running = _running_prefix(proc)
    for places in ([running] if running else [],
                   [p for pattern in PREFIXES for p in home.glob(pattern)]):
        found = {}
        for prefix in places:
            try:
                for d in prefix.glob(DATA_DIR):
                    if is_data_dir(d):   # one folder can have several names (Proton's steamuser)
                        found[d.resolve()] = d.stat().st_mtime
            except OSError:
                continue
        if found:
            return max(found, key=found.get)
    return None


def notes_dir(data_dir: Path) -> Path:
    """Where WildStar saves what add-ons noted, in a folder per account."""
    return data_dir / "AddonSaveData"


def _toc(folder: Path, attribute: str) -> str | None:
    """An attribute in an add-on's toc.xml ("" if it isn't in it), or None without a toc.xml."""
    try:
        text = (folder / "toc.xml").read_text(errors="replace")
    except OSError:
        return None
    m = re.search(rf'\b{attribute}="([^"]*)"', text)
    return m.group(1) if m else ""


def addon_version(folder: Path) -> tuple[int, ...] | None:
    """(0, 2, 3) from an add-on's toc.xml, or None if it isn't there."""
    version = _toc(folder, "Version")
    return None if version is None else tuple(int(n) for n in re.findall(r"\d+", version))


def addon_status(data_dir: Path | None) -> str:
    """INSTALLED (this version or a newer one), OLD, MISSING, CLASH or NO_GAME."""
    if not is_data_dir(data_dir):
        return NO_GAME
    folder = data_dir / "Addons" / ADDON
    installed = addon_version(folder)
    if installed is None:
        return OLD if _old_addon(data_dir) else MISSING
    if _toc(folder, "Author") not in AUTHORS:
        return CLASH
    return OLD if installed < (addon_version(ADDON_SOURCE) or ()) else INSTALLED


def _old_addon(data_dir: Path) -> Path | None:
    """Our add-on under its old name, if it's still there."""
    folder = data_dir / "Addons" / OLD_ADDON
    return folder if _toc(folder, "Author") in AUTHORS else None


def _delete(folder: Path):
    if folder.is_symlink():
        folder.unlink()
    else:
        shutil.rmtree(folder)


def installed_in() -> list[Path]:
    """The data folders the app has put the add-on in."""
    try:
        return [Path(p) for p in json.loads(INSTALLED_IN.read_text())]
    except (OSError, ValueError, TypeError):
        return []


def install_addon(data_dir: Path | None) -> str | None:
    """Copies the add-on into WildStar's Addons folder, unless it's there already, this version or
    a newer one. Returns what went wrong, or None."""
    now = addon_status(data_dir)
    if now == NO_GAME:
        return "That isn't WildStar's data folder (…/AppData/Roaming/NCSOFT/WildStar)."
    if now == CLASH:
        return f"The add-on wasn't installed: {CLASH_TEXT}"
    target = data_dir / "Addons" / ADDON
    try:
        INSTALLED_IN.parent.mkdir(parents=True, exist_ok=True)
        INSTALLED_IN.write_text(json.dumps(
            [str(p) for p in dict.fromkeys([*installed_in(), data_dir])]))
        if now != INSTALLED:
            target.parent.mkdir(exist_ok=True)
            shutil.copytree(ADDON_SOURCE, target, dirs_exist_ok=True)
            log.info(f"WildStar add-on installed in {target}; /reloadui in WildStar loads it.")
        if old := _old_addon(data_dir):   # both together would note everything twice
            _delete(old)
    except OSError as e:
        return f"Couldn't copy the add-on into {target.parent}: {e}"
    return None


def refresh_addon(data_dir: Path | None):
    """Updates the installed add-on if this version of the app has a newer one."""
    status = addon_status(data_dir)
    if (status == OLD or status == INSTALLED and _old_addon(data_dir)) and (why := install_addon(data_dir)):
        log.warning(why)


def remove_addon(data_dir: Path | None) -> Path | None:
    """Removes the add-on (not what it saved), if it's ours. Returns the folder it was in."""
    if data_dir is None:
        return None
    removed = None
    for name in (OLD_ADDON, ADDON):
        target = data_dir / "Addons" / name
        if _toc(target, "Author") in AUTHORS:
            _delete(target)
            removed = target
    return removed


# ── Its notes ──

def read_notes(data_dir: Path) -> tuple[list[Note], bool]:
    """Every account's notes, oldest first, and whether all of them could be read. Lines written
    within the same second keep their order."""
    notes: dict[Note, None] = {}
    all_read = True
    for f in sorted(f for name in (ADDON, OLD_ADDON)
                    for f in notes_dir(data_dir).glob(f"*/{name}_0_Acct.xml")):
        try:
            values = [n.get("V", "") for n in ET.parse(f).iter("N")]
        except (OSError, ET.ParseError, ValueError, LookupError) as e:   # the last: its encoding
            # Without the path: its folder is named for the account.
            why = e.strerror if isinstance(e, OSError) else e
            log.warning(f"Couldn't read a Journey notes file: {why}")
            all_read = False
            continue
        for value in values:
            m = re.fullmatch(r"(\d{9,11});([\w-]+);(.*)", value, re.DOTALL)
            if m:
                notes[(float(m.group(1)), m.group(2), " ".join(m.group(3).split()))] = None
    return sorted(notes, key=lambda n: n[0]), all_read


@dataclass
class Fight:
    start: float
    end: float = 0.0
    zone: str = ""
    foes: list[str] = field(default_factory=list)
    kills: list[tuple[float, str]] = field(default_factory=list)
    deaths: list[tuple[float, str]] = field(default_factory=list)   # the player's own
    boss: bool = False              # a foe of BOSS_RANK or more was killed

    @property
    def stands_out(self) -> bool:
        return (self.boss or bool(self.deaths)
                or sum(name != SOMETHING for _, name in self.kills) >= MULTI_KILL)


_FOE = re.compile(r"(.*) id \S+ type (.*?) rank ")
_RANK = re.compile(r"(.*) id \S+ type .*? rank (\d+)")


def _units(notes: Iterable[Note]) -> tuple[set[str], set[str], set[str]]:
    """The names of the mobs seen, of other players (and pets), and of the player's own
    characters. Only a mob's may get into a clip's name, a message or the log."""
    mobs, players, own = set(), {A_PLAYER}, set()
    for _, kind, text in notes:
        if kind == "foe" and (m := _FOE.match(text)):
            (players if m[2] in ("Player", "Pet", "?") else mobs).add(m[1])
        elif kind == "who":
            own.add(text.partition(" | ")[0])
        elif kind == "death" and text.endswith(" (me)"):
            own.add(text.removesuffix(" (me)"))
    return mobs - players - own, players, own


def find_fights(notes: Iterable[Note]) -> list[Fight]:
    """The player's fights, from combat starting to it ending. One with no end (the game
    crashed) ends at the last thing noted in it. Only mobs are named: a player killed is "a
    player", and one killed by someone else is left out."""
    notes = list(notes)
    mobs, players, own = _units(notes)
    fights: list[Fight] = []
    now: Fight | None = None
    zone, last = "", 0.0
    foes: list[tuple[float, str]] = []   # seen before the player was in combat
    ranks: dict[str, int] = {}           # by name, as last seen: a kill's note has no rank

    def close(end: float):
        nonlocal now
        now.end = max(end, now.start)
        fights.append(now)
        now = None

    for t, kind, text in notes:
        if kind == "foe" and (m := _RANK.match(text)):
            ranks[m[1]] = int(m[2])
        if kind in ("start", "load") and now:
            close(last)
        if kind == "start":
            now = Fight(t, zone=zone, foes=[n for at, n in foes if t - at <= FOE_LEAD])
            foes = []
        elif kind == "end" and now:
            close(t)
        elif kind == "foe" and (name := text.partition(" id ")[0]) in mobs:
            if now is None:
                foes.append((t, name))
            else:
                now.foes.append(name)
        elif kind == "kill" and now:
            name, _, killer = text.rpartition(" by ")
            if name in mobs:
                now.kills.append((t, name))
                now.boss = now.boss or ranks.get(name, 0) >= BOSS_RANK
            elif killer in own and name not in own:
                now.kills.append((t, A_PLAYER if name in players else SOMETHING))
        elif kind == "death" and now and text.endswith(" (me)"):
            now.deaths.append((t, text.removesuffix(" (me)")))
        elif kind == "zone":
            zone = text.partition(" ")[2] or zone   # some have no name: the last one that had
        last = t
    if now:
        close(last)
    return fights


def find_runs(notes: Iterable[Note], rec_start: float, rec_end: float,
              which: str = FIGHTS_ALL, dungeons: Iterable[Run] = ()) -> list[Run]:
    """A Run (a moment clip) per fight in the recording, or per few that are close together.
    which: FIGHTS_ALL, or FIGHTS_BEST for only those that stand out. In one of the
    dungeons (find_dungeons), whose clip has every fight, that's only its tough foes and deaths."""
    dungeons = list(dungeons)

    def wanted(f: Fight) -> bool:
        if which == FIGHTS_ALL:
            return True
        inside = [d for d in dungeons if d.start <= f.start <= d.end]
        if not inside:
            return f.stands_out
        return f.boss or bool(f.deaths) or any(
            f.start - FOE_LEAD <= e.start <= f.end for d in inside for e in d.encounters)
    found: list[Moment] = []
    for f in find_fights(notes):
        if f.end < rec_start or f.start > rec_end or not wanted(f):
            continue
        moments = [Moment("kill", t, f"Killed {name}", f.zone, f.start, end=f.end)
                   for t, name in f.kills
                   if name != SOMETHING or all(n == SOMETHING for _, n in f.kills)]
        moments += [Moment(MOMENT_DEATH, t, "Death", f.zone, f.start, who, f.end)
                    for t, who in f.deaths]
        if not moments:
            foe = f.foes[0] if f.foes else SOMETHING
            moments = [Moment("fight", f.end, f"Fought {foe}", f.zone, f.start)]
        found += moments
    runs = group_moments(found, PAD)
    for run in runs:
        run.pad = PAD
    return runs


# ── Dungeons ──
# One was recorded for real so far (an expedition, 2026-12-28), so what tells one is a guess: "match entered", or the name of a known
# place right after a loading screen. The fights in it have their own clips either way.

def _plain(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower()).removeprefix("the")


_KNOWN = {_plain(name): (name, kind) for kind, names in KNOWN.items() for name in names}


def known(name: str) -> tuple[str, str] | None:
    """(name, kind) of a place the app knows, "Dungeon", "Raid", ...; None for any other."""
    return _KNOWN.get(_plain(name))


def _place(kind: str, text: str) -> str:
    """The name in a zone or public event's note, or ""."""
    name = text.partition(" ")[2] if kind == "zone" else text if kind == "event-start" else ""
    return "" if name == "?" else name


def _rest(notes: list[Note], i: int) -> list[Note]:
    """The notes from i until the game was started again."""
    for j in range(max(i, 1), len(notes)):
        if notes[j][1] == "load" and notes[j][0] - notes[j - 1][0] > RELOAD:
            return notes[i:j]
    return notes[i:]


def _comes_back(rest: list[Note], j: int, names: set[tuple[str, str]]) -> bool:
    """Whether the loading screen at rest[j] leads back into the place it left, one of names: the
    game shows one when you come back to life in a dungeon."""
    for t, kind, text in rest[j + 1:]:
        if kind == "world" or t - rest[j][0] > ENTER:
            return False
        if known(_place(kind, text)) in names:
            return True
    return False


def _stays(notes: list[Note]) -> list[tuple[float, float, float]]:
    """(start, entered, end) of each stay in a dungeon or match: start is the loading screen before
    it, entered the note that told it. One with no "match exited" ends at the next
    loading screen that leads somewhere else, or the last thing noted."""
    stays: list[tuple[float, float, float]] = []
    unended = False          # nothing said where the last stay ended
    loaded = float("-inf")   # the last loading screen
    for i, (t, kind, text) in enumerate(notes):
        if kind == "world":
            loaded = t
        entered = (kind, text) == ("match", "entered")
        if not entered and not (known(_place(kind, text)) and t - loaded <= ENTER):
            continue
        if stays and t <= stays[-1][2] and not entered:
            continue   # in a stay already
        rest = _rest(notes, i + 1)
        if entered:
            again = next((j for j, n in enumerate(rest) if n[1:] == ("match", "entered")), len(rest))
            rest = rest[:again]
        left = [n[0] for n in rest if entered and n[1:] == ("match", "exited")]
        if not left:
            names = {known(_place(kind, text))}
            for j, n in enumerate(rest):
                names.add(known(_place(*n[1:])))
                if n[1] == "world" and n[0] - t > (ENTER if entered else 0) and \
                        not _comes_back(rest, j, names - {None}):
                    left = [n[0]]
                    break
        start, inside = loaded if t - loaded <= ENTER else t, t
        # "entered" again in the same stay (after a /reloadui, say) goes on with it.
        if stays and (start < stays[-1][2] or unended and start - stays[-1][2] <= RELOAD):
            start, inside, _ = stays.pop()
        stays.append((start, inside, left[0] if left else rest[-1][0] if rest else t))
        unended = not left
    return stays


def _number(text: str) -> float:
    try:
        return float(text)
    except ValueError:
        return 0.0


_TOUGH = re.compile(r"(.*) id (\S+) type .*? rank (\S+) level \S+ health (\S+)")


def _tough_foes(notes: list[Note], mobs: set[str]) -> list[Encounter]:
    """The foes that stand out from the rest: bosses, and others with far more health."""
    foes = [(t, *m.groups()) for t, kind, text in notes
            if kind == "foe" and (m := _TOUGH.fullmatch(text)) and m[1] in mobs]
    healths = sorted(h for *_, health in foes if (h := _number(health)) > 0)
    usual = healths[len(healths) // 2] if healths else 0.0
    found = []
    for t, name, foe_id, rank, health in foes:
        if _number(rank) < TOUGH_RANK and not (usual and _number(health) >= TOUGH_HEALTH * usual):
            continue
        over = [(at, text) for at, kind, text in notes if at >= t and (
            kind == "foe-end" and text.startswith(f"{name} id {foe_id} ")
            or kind == "kill" and text.startswith(f"{name} by "))]
        end, text = over[0] if over else (None, "")
        found.append(Encounter(name, t, end, killed=" by " in text or text.endswith(" dead")))
    return found


def find_dungeons(notes: Iterable[Note], rec_start: float, rec_end: float) -> list[Run]:
    """A Run for each whole stay in a dungeon or match in the recording, with its tough foes and the
    player's deaths."""
    notes = list(notes)
    mobs, _players, _own = _units(notes)
    runs = []
    for start, entered, end in _stays(notes):
        inside = [n for n in notes if start <= n[0] <= end]
        if (end < rec_start or start > rec_end or end - start < SHORTEST
                or not any(kind == "start" for _, kind, _ in inside)):
            continue
        # The event's name first: a zone's can be a corner of the dungeon. Only a name the app knows
        # is used: another can be a housing plot's, with its owner's name in it.
        places = [_place(kind, text) for want in ("event-start", "zone")
                  for t, kind, text in inside if kind == want and entered <= t < end]
        name, kind = next(filter(None, map(known, places)), None) or (UNNAMED, GUESS)
        runs.append(Run(name, start, end, kind, result=kind.lower(), kind="dungeon",
                        encounters=_tough_foes(inside, mobs),
                        deaths=[Death("You", t) for t, kind, text in inside
                                if kind == "death" and text.endswith(" (me)")]))
    return runs


# ── Its notes in a report file (logs.write_report) ──

YOU, SOMEONE, UNKNOWN = "<you>", "<player>", "<not a known foe>"
# What's kept of the notes that are only a word or a number.
_AS_IS = {"start": r"fight \d+", "end": r"fight \d+ (?:hits \d+ damage [\d.e+]+|left the world)",
          "world": "changed", "match": "entered|exited|finished", "load": r"[\d.]+", "level": r"\d+"}
# The events whose raw values ("shape") help to tell a dungeon.
_SHAPES = ("MatchEntered", "MatchExited", "MatchFinished", "ChangeWorld", "SubZoneChanged",
           "PublicEventStart", "PublicEventEnd")
_VALUES = re.compile(r"number:-?[\d.]+|boolean:(?:true|false)|(?:string|userdata|nil)(?=:)|\{")


def names_in(notes: Iterable[Note]) -> set[str]:
    """Every character and player named in the notes, for taking them out of a report. Add-ons
    before 0.2.3 wrote other players' names."""
    notes = list(notes)
    mobs, players, own = _units(notes)
    found = players | own
    for _, kind, text in notes:
        if kind == "kill":
            found.update(name for name in (text.rpartition(" by ")[0], text.rpartition(" by ")[2]))
        elif kind == "death":
            found.add(text.removesuffix(" (me)"))
    return found - mobs - {A_PLAYER, "", "?"}


def last_played(notes: list[Note]) -> tuple[float, float] | None:
    """(start, end) of the last time WildStar was played, by its notes."""
    if not notes:
        return None
    i = max((i for i, n in enumerate(notes) if n[1] == "load"
             and (i == 0 or n[0] - notes[i - 1][0] > RELOAD)), default=0)
    return notes[i][0], notes[-1][0]


def report_lines(notes: Iterable[Note], start: float, end: float) -> list[str]:
    """The notes between start and end for a report: only what's known to be harmless is kept, and
    nobody is named. A zone's name stays only when the app knows it (a housing plot's can have its
    owner's); its number always does."""
    notes = list(notes)
    mobs, _players, own = _units(notes)

    def who(name: str) -> str:
        return name if name in mobs else YOU if name in own else SOMEONE

    def safe(kind: str, text: str) -> str | None:
        if kind in _AS_IS:
            return text if re.fullmatch(_AS_IS[kind], text) else None
        if kind == "foe":
            m = _FOE.match(text)
            return text if m and m[1] in mobs and text.isprintable() else None
        if kind == "foe-end":
            return text if text.partition(" id ")[0] in mobs else None
        if kind == "kill":
            victim, _, killer = text.rpartition(" by ")
            return f"{victim if victim in mobs else YOU if victim in own else UNKNOWN} by {who(killer)}"
        if kind == "death":
            return YOU if text.endswith(" (me)") else SOMEONE
        if kind == "zone":
            number, _, name = text.partition(" ")
            if not re.fullmatch(r"\d+", number):
                return None
            return f"{number} {name}" if known(name) else f"{number} (name left out)"
        if kind in ("event-start", "event-end"):
            return text
        if kind == "shape":
            event, _, values = text.partition(" ")
            if event in _SHAPES:
                return f"{event} {' '.join('table' if v == '{' else v for v in _VALUES.findall(values))}"
        if kind in ("mark", "save"):
            return ""
        return None   # quests, achievements, titles and whatever a newer add-on writes

    lines = []
    for t, kind, text in notes:
        if start <= t <= end and (kept := safe(kind, text)) is not None:
            lines.append(f"{int(t - start) // 60:>4}:{int(t - start) % 60:02d}  {kind} {kept}".rstrip())
    return lines
