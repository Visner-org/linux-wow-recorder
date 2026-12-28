"""The main loop: watches for WoW, WildStar or both, records each session, then cuts the clips."""

import logging
import os
import shlex
import signal
import subprocess
import sys
import textwrap
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import APP_TITLE, __version__, addon, handoff, logs, portal, service, state, wildstar
from .clips import (SessionResult, cleanup, free_gb, mark_wildstar, new_recording_path,
                    process_pending, sidecar_path, stale_recordings)
from .combatlog import (KEY_DONE, combat_logs_between, last_event_time, log_opened,
                        moments_name, read_log_events, run_in_progress)
from .config import WOW_SOUND, Config
from .detect import WOW_TITLE, find_wow, find_wow_process, wow_alive, wow_window
from .notify import Notifier
from .recorder import WOW_SOUND_NAME, Recorder, wildstar_pick

log = logging.getLogger(__name__)

# Webhook messages never carry log text, error output or file paths (docs/development.md,
# "Logging"); they point to the log on this computer instead.
SEE_LOG = "Details are in the log on this computer (tray menu: Open log folder)."

# After the recorder fails, a new recording is tried this often right away, then only every
# SLOW_RETRY seconds. The count starts over once a recording has run for GOOD_AFTER seconds.
MAX_RESTARTS = 3
SLOW_RETRY = 30
GOOD_AFTER = 300
DISK_CHECK_INTERVAL = 60
# After what was recorded is gone (WoW's window closed): a new recording starts when WoW is back
# as a new process, or after this long if it's the same one.
CAPTURE_RETRY = 30
# ... and says so if WoW is still there after this long. Closing WoW takes its window first, a
# few seconds before the process ends: that's no news.
CAPTURE_NOTICE = 20
# How long into a session the programs with sound are logged once: WoW opens its sound a little
# after it starts.
AUDIO_CHECK_AFTER = 90
# How long into a session a missing combat log is warned about, once: WoW may sit at the login
# screen for a while, and the addon turns logging on when a character is in.
LOG_CHECK_AFTER = 600
# Until a combat log is found, the logs folder is looked at this often.
LOG_RECHECK_INTERVAL = 60
NO_LOG_PROBLEM = "No combat log is being written. Is combat logging on?"
# The same for WildStar, whose clips are cut by the add-on's notes.
NO_ADDON_PROBLEM = "No clips from WildStar: its Fight Notes add-on isn't installed (Settings)."
# While "Cut the clips so far" waits for a key or boss pull to end, the combat log is read
# this often.
CUT_CHECK_INTERVAL = 30
# A completed key waiting for the next run to end: the whole session's combat log is read each
# look, so look less often than CUT_CHECK_INTERVAL while playing.
RUN_RECHECK_INTERVAL = 120
# WoW writes the combat log in batches, a minute or more after the events, so a cut waits for an
# event after it was asked (a key started just before the click isn't in the file yet), or this
# long if none comes (nothing happening in town).
CUT_LOG_WAIT = 120
# With portal capture the screen-share dialog waits for WoW's window, so it opens on top of WoW
# instead of behind it while WoW loads: this long after the window shows up, or at most this long
# if it never does (Wine's own Wayland driver: no X11 window to see).
WINDOW_SETTLE = 5
WINDOW_WAIT = 60
# While the screen-share dialog waits for a pick (it can open behind WoW).
PICK_PROBLEM = "Not recording: pick WoW's window in the screen-share dialog."
# While the output folder is gone (its drive unmounted after the service started).
OUTPUT_PROBLEM = "Not recording: the output folder isn't there (drive not mounted?)."
# While the desktop's screen-share service has no ScreenCast, even after restarting it.
PORTAL_PROBLEM = "Not recording: screen sharing isn't working. Try logging out and back in."
# ... it's asked again this often, and recording starts once it works.
PORTAL_RECHECK = 30
# While recording without the cover that was asked for (recorder.uncovered).
COVER_PROBLEM = "Recording, but your chat isn't covered."


@dataclass
class Session:
    flavor: str
    start: float = 0.0
    restarts: int = 0
    tried: float = 0.0           # the last new recording after a failure
    good_since: float = 0.0      # when this recording was first seen running
    declined: bool = False       # the screen-share dialog was closed; no new one by itself
    alerted: bool = False        # recording_failed already sent this session
    disk_warned: bool = False
    disk_stopped: bool = False   # stopped for low disk space; not restarted by itself
    no_output: bool = False      # the output folder is gone; recording starts when it's back
    cover_told: bool = False     # the "chat isn't covered" message was sent
    no_portal: bool = False      # screen sharing is broken; recording starts when it works
    portal_checked: float = 0.0  # when it was last asked about, while broken
    portal_restarted: bool = False   # the screen-share service was restarted this session
    paused: bool = False         # the user paused recording for this session
    picking: bool = False        # the screen-share dialog is waiting; nothing's recorded yet
    announced: bool = False      # session_started sent, once WoW was being recorded
    window_wait: float = 0.0     # when it started waiting for WoW's window; 0 when not
    window_seen: float = 0.0     # when WoW's window showed up while waiting
    monitor: bool = False        # recording the monitor instead, as asked
    repicked: float = 0.0        # the last "Pick another window" acted on
    cut: float = 0.0             # the last "Cut the clips so far" acted on
    cut_checked: float = 0.0     # when the combat log was last read for it
    keys_checked: float = 0.0    # when the combat log was last looked at for a completed key
    key_done: bool = False       # a key was completed: its clip is cut once it's out of it
    log_read: dict = field(default_factory=dict)   # combat log -> how far it was looked at
    pid: int | None = None       # WoW's process
    lost_at: float = 0.0         # when what was recorded went away; 0 while it's fine
    captures_lost: int = 0
    audio_checked: bool = False
    log_checked: float = 0.0     # when the logs folder was last looked at for a combat log
    log_found: bool = False      # a combat log is being written; combat_log_started sent
    log_missing: bool = False    # the no-combat-log warning is up
    last_disk_check: float = 0.0

    @property
    def is_wildstar(self) -> bool:
        return self.flavor == wildstar.NAME

    @property
    def game(self) -> str:
        return self.flavor if self.is_wildstar else f"WoW {self.flavor}"

    @property
    def name(self) -> str:
        """The game's name for messages."""
        return wildstar.NAME if self.is_wildstar else "WoW"


def run_summary(run) -> str:
    """" · 3/3 bosses · 2 deaths · 2 lusts", for the Discord message."""
    parts = []
    if run.encounters:
        bosses = {e.name for e in run.encounters}
        killed = {e.name for e in run.encounters if e.killed}
        parts.append(f"{len(killed)}/{len(bosses)} bosses")
    if run.deaths or run.encounters:
        parts.append(f"{len(run.deaths)} death{'s' if len(run.deaths) != 1 else ''}")
    if run.lusts:
        parts.append(f"{len(run.lusts)} lust{'s' if len(run.lusts) != 1 else ''}")
    return "".join(f" · {p}" for p in parts)


def wildstar_dungeon(run) -> str:
    """A WildStar dungeon for a message: "Stormtalon's Lair (24m52s) · 3 tough foes killed · 1
    death". Only a name the app knows is said."""
    killed = sum(e.killed for e in run.encounters)
    parts = [f"{run.name if wildstar.known(run.name) else 'A dungeon or match'} ({run.length})"]
    if killed:
        parts.append(f"{killed} tough foe{'s' if killed != 1 else ''} killed")
    if n := len(run.deaths):
        parts.append(f"{n} death{'s' if n != 1 else ''}")
    return " · ".join(parts)


def raid_summary(pulls) -> list[str]:
    """A line per raid and difficulty, for the Discord message: a night of wipes would
    otherwise be a line each. "• Liberation of Undermine (Heroic): 9 pulls, kills: Vexie"."""
    lines = []
    for raid, difficulty in dict.fromkeys((p.raid, p.difficulty) for p in pulls):
        these = [p for p in pulls if (p.raid, p.difficulty) == (raid, difficulty)]
        kills = [p.name for p in these if p.result == "kill"]
        n = len(these)
        lines.append(f"• {raid} ({difficulty}): {n} pull{'s' if n != 1 else ''}"
                     + (f", kills: {', '.join(kills)}" if kills else ", no kills"))
    return lines


class Daemon:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.notifier = Notifier(cfg, background=True)
        self.recorder = Recorder(cfg)
        self.session: Session | None = None
        self.status = state.Status()
        self._stop = threading.Event()
        # Clips are cut in a thread of their own, so WoW started again meanwhile is recorded.
        # The lock covers self.session and the cutter's fields, so the cutter never writes its
        # state over a new session's.
        self._lock = threading.Lock()
        self._cutter: threading.Thread | None = None
        self._cut_again = False   # a session ended while cutting: go round once more
        self._stale_warned: set[str] = set()   # un-cut recordings past retention, told once
        self._wildstar_told: set[str] = set()   # what kept a WildStar recording uncut, told once
        self._hooks: list[threading.Thread] = []   # after_clips commands still running
        self._handing: set[Path] = set()   # the clips those commands have now
        # A newer version installed under the service: it restarts into it once nothing is going
        # on (no session, no cutting, no after_clips), so a recording is never cut short.
        self.updates = service.UpdateWatch()
        self._update_checked = 0.0
        self._update_waiting: str | None = None   # a new version waiting, already logged
        self._restart = False

    def _on_signal(self, signum, frame):
        log.info(f"Signal {signum} received; stopping.")
        self._stop.set()

    def run(self):
        signal.signal(signal.SIGTERM, self._on_signal)
        signal.signal(signal.SIGINT, self._on_signal)
        cfg = self.cfg
        log.info(f"{APP_TITLE} {__version__} on {logs.system_summary()}")
        if cfg.wow:
            log.info(f"Combat logs : {cfg.combat_log_dir}")
        log.info(f"Output      : {cfg.output_dir}")
        log.info(f"Recorder    : {shlex.join(cfg.recorder_command)} -w {cfg.capture}")

        self.status.update(state=state.WAITING, free_gb=self._free(), wow=cfg.wow,
                           wildstar=cfg.wildstar)
        if self.recorder.adopt_leftover():
            log.warning("A recorder left running by an earlier run was found; stopping it.")
            self.recorder.stop()
        if not cfg.wow or not find_wow():
            self.start_cutting()   # whatever an earlier run left behind
        if cfg.wow:
            addon.refresh(cfg.combat_log_dir)
        if cfg.wildstar:
            log.info(f"WildStar    : {cfg.wildstar_dir or 'its folder is not set'}")
            try:
                wildstar.refresh_addon(cfg.wildstar_dir)
            except Exception:   # WoW is recorded whatever is wrong with WildStar's folder
                log.exception("Couldn't check WildStar's add-on")

        log.info(self.watching)
        misses = 0
        while not self._stop.is_set():
            try:
                found = self.find_game()
                flavor = found[0] if found else None
                if self.session is None:
                    if found:
                        self.start_session(*found)
                        misses = 0
                elif flavor:
                    misses = 0
                    self.check_session(found[2])
                else:
                    # Two misses in a row, so one odd read of /proc can't end a session.
                    misses += 1
                    if misses >= 2:
                        self.end_session()
                if self.update_ready():
                    self._restart = True
                    break
            except Exception:
                log.exception("Unexpected error")
            self._stop.wait(cfg.poll_interval)

        if self.session:
            log.info("Stopped mid-session: the recording so far is saved and gets cut after "
                     "the next session.")
            # 25 + 10 + 3 s, within TimeoutStopSec (45 s in units written before 1.2.1).
            self.recorder.stop(timeout=25)
        cutter = self._cutter
        if cutter is not None:
            # It stops after the recording it's on; the rest are cut next time.
            log.info("Waiting for the clip being cut...")
            cutter.join(timeout=10)   # within systemd's TimeoutStopSec, after recorder.stop()
        self.notifier.flush(timeout=3)   # all of it within systemd's TimeoutStopSec
        self.status.update(state=state.STOPPED)
        if self._restart:
            self.restart_into_new_version()
        log.info("Exiting.")

    @property
    def watching(self) -> str:
        return f"Watching for {self.cfg.games}..."

    def find_game(self) -> tuple[str, str, int] | None:
        """The running game, of those that are on in the config; WoW comes first. During a
        session, only that session's game counts."""
        s, found = self.session, None
        if self.cfg.wow and not (s and s.is_wildstar):
            found = find_wow_process()
        if self.cfg.wildstar and not found and (s is None or s.is_wildstar):
            found = wildstar.find_game()
        return found

    def update_ready(self) -> bool:
        """True when a newer version has been installed and nothing is going on: no session
        (recording or paused), no clips being cut, no after_clips command running."""
        now = time.time()
        if now - self._update_checked < service.UPDATE_CHECK_SECONDS:
            return False
        self._update_checked = now
        found = self.updates.check()
        if not found:
            return False
        with self._lock:
            busy = self.session is not None or self._cutter is not None
            self._hooks = [t for t in self._hooks if t.is_alive()]
            busy = busy or bool(self._hooks)
        if busy:
            if self._update_waiting != found:
                self._update_waiting = found
                log.info(f"Version {found} was installed; restarting into it once the game is closed "
                         "and the clips are cut.")
            return False
        log.info(f"Version {found} was installed; restarting into it.")
        return True

    def restart_into_new_version(self):
        """Replaces this process with the newly installed version (the same process ID, so
        systemd carries on as if nothing happened)."""
        logging.shutdown()   # flushes the log files; the new process opens them again
        os.execv(sys.executable, [sys.executable, "-m", "linux_wow_recorder", "run"])

    def _free(self) -> float | None:
        try:
            return round(free_gb(self.cfg), 1)
        except OSError:
            return None

    # ── Sessions ──

    def start_session(self, flavor: str, exe: str | None = None, pid: int | None = None):
        with self._lock:
            self.session = s = Session(flavor, start=time.time(), pid=pid)
        log.info(f"{s.game} ({exe}) started; recording.")
        self.recorder.token = wildstar_pick(self.cfg.recorder_command) if s.is_wildstar else None
        self.recorder.cover_off = s.is_wildstar and self.cfg.wow and not self.cfg.wildstar_cover
        # Requests for this same WoW from before the service restarted (a Settings save, say)
        # still hold; any others were for the session before.
        state.carry_requests(s.start, pid)
        self.recorder.game_exe = exe
        self.recorder.capture = None   # "Record monitor instead" was for the session before
        self.recorder.no_cover = False
        self.status.update(flavor=flavor, session_start=s.start, wow_pid=pid, problem=None,
                           monitor_switch=False, cut_waiting=False)
        s.repicked = state.repick_requested(s.start)   # already done by the run before
        s.cut = state.cut_requested(s.start)
        if self.check_pause():
            return
        if state.monitor_requested(s.start):
            s.monitor = True
            self.recorder.capture = self.cfg.monitor or "screen"
            self.status.update(monitor_switch=True)
        self.start_recording()

    def window_pending(self) -> bool:
        """With portal capture: True while the screen-share dialog waits for WoW's window, so it
        opens on top of WoW once it's loaded, rather than behind it."""
        s = self.session
        if self.recorder.capture_mode != "portal" or s.pid is None:
            s.window_wait = s.window_seen = 0.0
            return False
        now = time.time()
        shown = wow_window(s.pid, wildstar.NAME if s.is_wildstar else WOW_TITLE)
        if not s.window_wait:
            if shown is not False:
                return False
            s.window_wait = now
            log.info(f"Waiting for {s.name}'s window before opening the screen-share dialog.")
            if self.status.data["state"] == state.RECORDING:   # a new WoW: the old one's recording ended
                self.status.update(state=state.WAITING, recording_file=None)
        if shown and not s.window_seen:
            s.window_seen = now
        waited_out = now - s.window_wait >= WINDOW_WAIT
        if shown is None or waited_out or (s.window_seen and now - s.window_seen >= WINDOW_SETTLE):
            if waited_out and not s.window_seen:
                log.warning(f"{s.name}'s window wasn't seen; opening the screen-share dialog anyway.")
            s.window_wait = s.window_seen = 0.0
            return False
        return True

    def start_recording(self):
        cfg, s = self.cfg, self.session
        s.good_since = 0.0
        if self.window_pending():
            return
        try:
            free = free_gb(cfg)
        except OSError:
            self.output_missing()
            return
        s.no_output = False
        if not self.portal_ready():
            return
        if free < cfg.stop_below_gb:
            s.disk_stopped = True
            self.status.update(state=state.NOT_RECORDING, recording_file=None, free_gb=round(free, 1),
                               problem=f"Only {free:.1f} GB free; not recording.")
            log.error(f"Only {free:.1f} GB free in {cfg.output_dir}; not recording.")
            self.notifier.send("low_disk_space",
                               f"🛑 Only **{free:.1f} GB** free in the output folder: "
                               "this session isn't being recorded.")
            return
        s.disk_stopped = False   # there's room again: a recorder that dies is restarted
        path = new_recording_path(cfg)
        if s.is_wildstar:   # before it exists, so it's never taken for WoW's
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                mark_wildstar(path)
            except OSError as e:
                self.cant_mark(e)
                return
        if self.recorder.start(path):
            self.status.update(free_gb=round(free, 1), capture=self.recorder.capture_mode)
            s.picking = self.recorder.waiting_for_pick()
            if s.picking:
                self.status.update(state=state.NOT_RECORDING, recording_file=None, picking=True,
                                   problem=PICK_PROBLEM.replace("WoW", s.name))
            else:
                self.status.update(state=state.RECORDING, recording_file=str(self.recorder.file),
                                   picking=False)
                self.check_cover()
                self.announce()
            return
        if s.is_wildstar and not path.exists():
            sidecar_path(path).unlink(missing_ok=True)
        if self.recorder.canceled():
            self.not_picked()
            return
        self.status.update(state=state.NOT_RECORDING, recording_file=None, picking=False,
                           problem="The recorder didn't start.")
        if not s.alerted:
            s.alerted = True
            self.notifier.send("recording_failed", f"⚠️ **The recorder didn't start.** {SEE_LOG}")

    def cant_mark(self, error: OSError):
        """The output folder can't be written to, so a WildStar recording can't be either. Tried
        again by check_session, like a recorder that failed."""
        log.error(f"Couldn't write in the output folder: {error}")
        self.status.update(state=state.NOT_RECORDING, recording_file=None, picking=False,
                           problem="The output folder can't be written to.")
        if not self.session.alerted:
            self.session.alerted = True
            self.notifier.send("recording_failed", f"⚠️ **The recorder didn't start.** {SEE_LOG}")

    def check_cover(self):
        """Once recording: says so if the chat was to be covered and isn't."""
        if not self.recorder.uncovered:
            return
        self.status.update(problem=COVER_PROBLEM)
        if not self.session.cover_told:
            self.session.cover_told = True
            log.warning("Recording without the chat covered.")
            self.notifier.send("recording_failed", "⚠️ **Your chat isn't covered** in this "
                               f"recording. {SEE_LOG}")

    def portal_ready(self) -> bool:
        """With portal capture: True if the screen-share service can record. If it can't, it's
        restarted once a session; if that doesn't help, nothing is recorded until it works
        (check_session asks again) and the user is told once."""
        s = self.session
        if self.recorder.capture_mode != "portal" or portal.screencast_ok() is not False:
            s.no_portal = False
            return True
        if not s.portal_restarted:
            s.portal_restarted = True
            log.warning("The screen-share service (xdg-desktop-portal) has no ScreenCast, as "
                        "after logging out and back in; restarting it.")
            if portal.restart():
                log.info("Screen sharing works again.")
                s.no_portal = False
                return True
        if not s.no_portal:
            log.error("Screen sharing still isn't working after restarting xdg-desktop-portal; "
                      "not recording until it is. Logging out and back in usually fixes it.")
        s.no_portal = True
        s.portal_checked = time.time()
        self.status.update(state=state.NOT_RECORDING, recording_file=None, picking=False,
                           problem=PORTAL_PROBLEM)
        if not s.alerted:
            s.alerted = True
            self.notifier.send("recording_failed", "⚠️ **Not recording:** screen sharing "
                               f"isn't working. {SEE_LOG}")
        return False

    def check_session(self, pid: int | None = None):
        """pid: the game's process now."""
        s = self.session
        self.check_monitor()
        self.check_repick()
        if not s.is_wildstar:   # its clips can't be cut before it closes
            self.check_cut()
            self.check_keys_done()
        if self.check_pause() or self.check_pick() or self.check_capture(pid):
            return
        if s.window_wait:
            self.start_recording()
            self.recording_again()   # for whoever started the wait
            return
        if s.no_output:
            if self.cfg.output_dir.is_dir():
                log.info("The output folder is back; recording.")
                self.start_recording()
                self.recording_again()
            return
        if s.no_portal:
            if time.time() - s.portal_checked >= PORTAL_RECHECK:
                self.start_recording()   # asks again; records if it works now
                if not s.no_portal:
                    log.info("Screen sharing works again; recording.")
                    self.recording_again()
            return
        now = time.time()
        if now - s.last_disk_check >= DISK_CHECK_INTERVAL:
            s.last_disk_check = now
            self.check_disk()
        if not s.audio_checked and now - s.start >= AUDIO_CHECK_AFTER:
            s.audio_checked = True
            self.check_audio()
        if not s.log_found and now - s.log_checked >= LOG_RECHECK_INTERVAL:
            s.log_checked = now
            if s.is_wildstar:
                self.check_addon(s)
            else:
                self.check_combat_log(s, now)
        if self.recorder.is_running():
            s.good_since = s.good_since or now
            if now - s.good_since >= GOOD_AFTER:
                s.restarts = s.captures_lost = 0
            return
        if s.disk_stopped or s.declined or \
                (s.restarts >= MAX_RESTARTS and now - s.tried < SLOW_RETRY):
            return

        s.restarts += 1
        tail = self.recorder.log_tail()
        log.warning(f"The recorder isn't running; new recording (try {s.restarts}). "
                    f"Its last output:\n{tail}")
        if self.recorder.cover_failed() or (self.recorder.covering and s.restarts >= 2):
            log.warning("The chat cover may have caused it; recording without it.")
            self.recorder.no_cover = True
        self.recorder.stop()   # forgets the dead one
        if not s.alerted:
            s.alerted = True
            self.notifier.send("recording_failed", "⚠️ **The recorder stopped mid-session**; "
                               f"starting a new recording. {SEE_LOG}")
        self.start_recording()
        s.tried = time.time()
        self.recording_again()
        # Not over a reason of its own: the dialog closed, WoW's window, the drive, disk space.
        if s.restarts >= MAX_RESTARTS and not self.recorder.is_running() and not (
                s.declined or s.window_wait or s.no_output or s.no_portal or s.disk_stopped):
            if s.restarts == MAX_RESTARTS:
                log.error(f"The recorder keeps failing; trying again every {SLOW_RETRY} seconds.")
            self.status.update(problem="The recorder keeps failing; still trying.")

    def announce(self):
        """session_started, the first time WoW is being recorded this session: not while the
        screen-share dialog or WoW's window is waited for."""
        s = self.session
        if not s.announced:
            s.announced = True
            self.notifier.send("session_started", f"🔴 {s.game} started; recording.")

    def recording_again(self):
        """After a new recording was started for what went wrong: the problem goes, once it's
        recording. Not while the screen-share dialog waits: that problem stays up."""
        if self.recorder.is_running() and not self.session.picking:
            self.status.update(problem=None)
            self.check_cover()

    def output_missing(self):
        """The output folder is gone: nothing is recorded until it's back (check_session looks
        every poll), and the user is told once."""
        s = self.session
        if not s.no_output:
            log.error(f"The output folder {self.cfg.output_dir} isn't there (drive not mounted?); "
                      "not recording until it's back.")
        s.no_output = True
        self.status.update(state=state.NOT_RECORDING, recording_file=None, free_gb=None,
                           problem=OUTPUT_PROBLEM)
        if not s.alerted:
            s.alerted = True
            self.notifier.send("recording_failed", "⚠️ **Not recording:** the output folder "
                               "isn't there (drive not mounted?).")

    def check_pick(self) -> bool:
        """While the screen-share dialog waits: True until a pick starts the recording. Closing
        the dialog without a pick ends the recorder; this session then isn't recorded, rather
        than the dialog coming back again and again. A recorder that died by itself meanwhile is
        restarted (check_session), but the dialog comes back only a few times."""
        s = self.session
        if not s.picking:
            return False
        if self.recorder.waiting_for_pick():
            return True
        s.picking = False
        if self.recorder.is_running():
            log.info(f"Picked; recording to {self.recorder.file}")
            self.status.update(state=state.RECORDING, recording_file=str(self.recorder.file),
                               picking=False, problem=None)
            self.check_cover()
            self.announce()
            return False
        if not self.recorder.canceled() and s.restarts < MAX_RESTARTS:
            log.warning("The recorder stopped while the screen-share dialog was open.")
            self.status.update(picking=False)
            return False
        self.not_picked()
        return True

    def not_picked(self):
        log.warning("The screen-share dialog was closed without a pick; not recording this "
                    "session.")
        self.recorder.stop()
        self.session.declined = True
        self.status.update(state=state.NOT_RECORDING, recording_file=None, picking=False,
                           problem="Nothing picked: not recording this session.")

    def check_monitor(self):
        """Switches between the window picked in the screen-share dialog and the monitor, as
        the desktop app asked. The recording so far is kept; a new one starts."""
        s = self.session
        want = state.monitor_requested(s.start)
        if want == s.monitor:
            return
        s.monitor, s.picking, s.restarts, s.lost_at = want, False, 0, 0.0
        s.declined = False
        self.recorder.stop()
        self.recorder.capture = (self.cfg.monitor or "screen") if want else None
        log.info(f"Recording {self.recorder.capture_mode} instead, as asked.")
        self.status.update(monitor_switch=want, recording_file=None, problem=None)
        if not s.paused:
            self.start_recording()

    def check_repick(self):
        """Opens the screen-share dialog again, as the desktop app asked: the saved pick is
        forgotten and a new recording starts. The recording so far is kept."""
        s = self.session
        asked = state.repick_requested(s.start)
        if asked <= s.repicked:
            return
        s.repicked = asked
        if s.paused or self.recorder.capture_mode != "portal":
            return
        log.info("Picking another window, as asked.")
        self.recorder.stop()
        self.recorder.forget_pick()
        s.picking, s.restarts, s.lost_at, s.declined = False, 0, 0.0, False
        self.status.update(recording_file=None, problem=None)
        self.start_recording()

    def check_cut(self):
        """Cuts the clips recorded so far, as the desktop app (or the CLI) asked, and records on
        in a new file. Inside a key or a boss pull it waits for the end, so the run isn't split
        over two recordings."""
        s = self.session
        asked = state.cut_requested(s.start)
        now = time.time()
        if asked <= s.cut or now - s.cut_checked < CUT_CHECK_INTERVAL:
            return
        logs = combat_logs_between(self.cfg.combat_log_dir, s.start, now)
        if (last_event_time(logs) or 0.0) < asked and now - asked < CUT_LOG_WAIT:
            return
        s.cut_checked = now
        if run_in_progress(read_log_events(logs)):
            if not self.status.data.get("cut_waiting"):
                log.info("Cutting the clips so far once this run ends, as asked.")
                self.status.update(cut_waiting=True)
            return
        s.cut = asked
        self.status.update(cut_waiting=False)
        log.info("Cutting the clips so far, as asked; recording on in a new file.")
        self.cut_so_far()

    def cut_so_far(self):
        """Records on in a new file and cuts the one before it."""
        if self.recorder.is_running() and not self.session.picking:
            self.recorder.stop()
            self.start_recording()
        self.start_cutting()

    def check_keys_done(self):
        """With cut_after_runs: once a key is completed and the player is out of it (or still
        in the dungeon after it), its clip is cut, while WoW runs on. Only what the combat log
        gained since the last look is read, for a completed key's END; the whole log only then."""
        s, now = self.session, time.time()
        if (not self.cfg.cut_after_runs or s.paused or s.picking or not self.recorder.is_running()
                or now - s.keys_checked < CUT_CHECK_INTERVAL):
            return
        s.keys_checked = now
        logs = combat_logs_between(self.cfg.combat_log_dir, s.start, now)
        for f in logs:
            s.key_done |= self.log_news(f)
        if not s.key_done:
            return
        if run_in_progress(read_log_events(logs)):
            s.keys_checked = now + RUN_RECHECK_INTERVAL - CUT_CHECK_INTERVAL
            return
        s.key_done = False
        log.info("A key was completed; cutting its clip, recording on in a new file.")
        self.cut_so_far()

    def log_news(self, f: Path) -> bool:
        """Whether a combat log gained a completed key's END since it was last looked at. A log
        opened before the session is read from where it was then."""
        s = self.session
        try:
            size = f.stat().st_size
        except OSError:
            return False
        if f not in s.log_read:
            s.log_read[f] = 0 if (log_opened(f) or 0) >= s.start - 60 else size
        start = s.log_read[f]
        if size <= start:
            s.log_read[f] = min(start, size)   # a new log under the same name
            return False
        found = False
        try:
            with open(f, "rb") as fh:
                fh.seek(start)
                while chunk := fh.read(min(4 << 20, size - start)):
                    end = chunk.rfind(b"\n") + 1   # whole lines only
                    if not end:
                        break
                    found = found or bool(KEY_DONE.search(chunk, 0, end))
                    start += end
                    if start >= size:
                        break
                    fh.seek(start)
        except OSError:
            return found
        s.log_read[f] = start
        return found

    def check_capture(self, pid: int | None) -> bool:
        """Handles the recording losing what it records: WoW crashed and came back within a
        poll or two (or something kept the session going), and the recorder, given the old WoW
        window, records its last frame. The recording so far is kept; a new one starts once
        WoW is back. True while waiting for that."""
        s = self.session
        if pid is not None and s.pid is not None and pid != s.pid and \
                (wildstar.alive(s.pid) if s.is_wildstar else wow_alive(s.pid)):
            # Another process naming WoW's .exe (a launcher's) was found first: the same WoW.
            s.pid = pid
        restarted = pid is not None and s.pid is not None and pid != s.pid
        if s.lost_at:
            waited = time.time() - s.lost_at
            if restarted or waited >= CAPTURE_RETRY:
                s.lost_at, s.pid = 0.0, pid if pid is not None else s.pid
                log.info(f"{s.name} is back; starting a new recording.")
                self.start_recording()
                self.recording_again()
                return False
            if waited >= CAPTURE_NOTICE and self.status.data["state"] != state.NOT_RECORDING:
                log.warning(f"{s.name}'s window closed but {s.name} is still running; not recording.")
                pick = " (pick it in the screen-share dialog)" if self.recorder.capture_mode == "portal" else ""
                self.status.update(state=state.NOT_RECORDING, problem=(
                    f"{s.name}'s window closed: recording again when it's back{pick}."))
            return True
        if pid is not None and s.pid is None:
            s.pid = pid
        if restarted:
            log.info(f"{s.name} restarted (process {s.pid} -> {pid}).")
            s.pid = pid
        # A window picked in the screen-share dialog can't follow a new WoW: its window is new.
        lost = (self.recorder.is_running() and self.recorder.capture_lost()) or \
            (restarted and self.recorder.capture_mode == "portal" and self.recorder.is_running())
        if not lost:
            return False
        s.captures_lost += 1
        log.info(f"What was being recorded is gone ({s.name}'s window closed). The recording so "
                 f"far is kept; a new one starts if {s.name} comes back.")
        self.recorder.stop()
        self.status.update(recording_file=None)
        if restarted and s.captures_lost <= MAX_RESTARTS:   # WoW's already back
            s.lost_at = 0.0
            self.start_recording()
            self.recording_again()
            return False
        s.lost_at = time.time()
        return True

    def check_audio(self):
        """Logs which programs' sound can be recorded, and warns if WoW's sound is to be
        recorded but isn't among them under any of the names asked for."""
        if not any(WOW_SOUND in track for track in self.cfg.audio) or not self.recorder.is_running():
            return
        apps = self.recorder.audio_apps()
        if apps is None:
            return
        log.info(f"Programs with sound now: {', '.join(apps) or 'none'}")
        wanted = {n.lower() for n in (self.recorder.game_exe or "", WOW_SOUND_NAME) if n}
        if not wanted & {a.lower() for a in apps}:
            log.warning(f"{self.session.name}'s sound isn't among them, so it isn't being recorded. Please "
                        "report the list above.")

    def check_combat_log(self, s: Session, now: float):
        """Sends combat_log_started once a combat log is being written this session. Warns once
        if none is LOG_CHECK_AFTER into it, and takes the warning down once one is. The desktop
        app shows the problem; Discord/Fluxer get the combat_log_off message."""
        try:
            found = combat_logs_between(self.cfg.combat_log_dir, s.start, now)
        except OSError:
            return
        if found:
            s.log_found = True
            log.info("A combat log is being written.")
            self.notifier.send("combat_log_started", "📜 Combat logging started.")
            if s.log_missing:
                s.log_missing = False
                if self.status.data.get("problem") == NO_LOG_PROBLEM:
                    self.status.update(problem=None)
                    self.check_cover()
            return
        if s.log_missing or now - s.start < LOG_CHECK_AFTER:
            return
        s.log_missing = True
        log.warning("WoW has been running a while and no combat log is being written.")
        self.status.update(problem=NO_LOG_PROBLEM)
        self.notifier.send("combat_log_off", "⚠️ **WoW is running but no combat log is being "
                           "written**, so this session's runs can't be clipped. Is combat "
                           "logging on?")

    def check_addon(self, s: Session):
        """check_combat_log for WildStar: says so while its add-on isn't installed."""
        found = wildstar.addon_status(self.cfg.wildstar_dir) in (addon.INSTALLED, addon.OLD)
        if found:
            s.log_found = True
            if s.log_missing and self.status.data.get("problem") == NO_ADDON_PROBLEM:
                self.status.update(problem=None)
                self.check_cover()
            return
        if not s.log_missing:
            s.log_missing = True
            log.warning("WildStar's Fight Notes add-on isn't installed, or its folder in Settings "
                        "is wrong; this session can't be clipped without it.")
            self.status.update(problem=NO_ADDON_PROBLEM)
            self.notifier.send("combat_log_off", "⚠️ **WildStar is running without the Fight Notes "
                               "add-on**, so this session can't be clipped.")

    def check_pause(self) -> bool:
        """Pauses or resumes recording as the desktop app (or the CLI) asked. True while
        paused: the recorder is meant to be off, so it isn't restarted."""
        s = self.session
        want = state.pause_requested(s.start)
        if want and not s.paused:
            s.paused = True
            log.info("Recording paused for this session, as asked.")
            self.recorder.stop()   # what was recorded so far is kept and cut after the session
            s.picking = False
            self.status.update(state=state.PAUSED, recording_file=None, picking=False, problem=None)
        elif not want and s.paused:
            s.paused = s.declined = False
            log.info("Recording again, as asked.")
            self.start_recording()
        return s.paused

    def check_disk(self):
        cfg, s = self.cfg, self.session
        try:
            free = free_gb(cfg)
        except OSError:
            return   # the folder went away: the recorder fails, and its restart says so
        self.status.update(free_gb=round(free, 1))
        if free < cfg.stop_below_gb and self.recorder.is_running():
            log.error(f"Only {free:.1f} GB free; stopping the recording.")
            self.recorder.stop()
            s.disk_stopped = True
            self.status.update(state=state.NOT_RECORDING, recording_file=None,
                               problem=f"Only {free:.1f} GB free; recording stopped.")
            self.notifier.send("low_disk_space",
                               f"🛑 Only **{free:.1f} GB** left in the output folder: "
                               "recording stopped. What was recorded so far is kept.")
        elif free < cfg.min_free_gb and not s.disk_warned:
            s.disk_warned = True
            log.warning(f"Low disk space: {free:.1f} GB free.")
            self.notifier.send("low_disk_space",
                               f"⚠️ Low disk space: **{free:.1f} GB** free in the output folder.")

    def end_session(self):
        log.info(f"{self.session.game} closed; finishing the session.")
        # Closing WoW takes its window first, which ends the recording (lost_at).
        was_recording = bool(self.session.lost_at) or (
            self.recorder.is_running() and not self.session.picking)
        self.recorder.stop()
        length, game = time.time() - self.session.start, self.session.name
        with self._lock:
            self.session = None
        state.clear_requests()
        if was_recording:
            hours, rest = divmod(int(length), 3600)
            self.notifier.send("session_ended", f"⏹️ {game} closed after {hours}h{rest // 60:02d}m; "
                                                "the recording is saved. Cutting clips...")
        self.status.update(state=state.WAITING, flavor=None, session_start=None, wow_pid=None,
                           recording_file=None, problem=None, picking=False, capture=None,
                           monitor_switch=False, cut_waiting=False, free_gb=self._free())
        self.start_cutting()
        log.info(self.watching)

    # ── After a session ──

    def start_cutting(self):
        """Runs finish() in a thread of its own. If it's already running, it runs once more
        when done, for the recording that just ended."""
        with self._lock:
            if self._cutter is not None:
                self._cut_again = True
                return
            self._cutter = threading.Thread(target=self._cut_loop, name="cutter", daemon=True)
            self._cutter.start()

    def _cut_loop(self):
        while True:
            try:
                self.finish()
            except Exception:
                # Never fatal: systemd would restart the service into the same error forever.
                log.exception("Cutting clips failed")
            with self._lock:
                if self._cut_again and not self._stop.is_set():
                    self._cut_again = False
                    continue
                self._cutter = None
                if self.session is None and not self._stop.is_set():
                    self.status.update(state=state.WAITING)
                return

    def _set_idle_state(self, value: str):
        """Sets the state unless a session is running: its state (recording) wins."""
        with self._lock:
            if self.session is None:
                self.status.update(state=value)

    def finish(self):
        """Cuts the waiting recordings into clips, reports, runs the hook, cleans up. Runs in
        the cutter thread (start_cutting)."""
        self._set_idle_state(state.PROCESSING)
        # The recording of a session started meanwhile is still being written: not that one.
        results = process_pending(self.cfg, self._stop, lambda: self.recorder.file,
                                  on_cut=self.clips_cut)
        if results:
            self.status.update(last_session={
                "end": time.time(),
                "clips": [str(clip) for r in results for _, clip in r.clips],
                "problems": [r.detail for r in results if r.problem],
            })
        self.report(results)
        self.hand_over()
        deleted = cleanup(self.cfg)
        if deleted:
            self.notifier.send("cleanup", f"🧹 Deleted **{deleted}** old file(s) from the "
                                          "output folder.")
        self.warn_stale()

    def clips_cut(self, clips: list[Path]):
        """Clips were just cut: they wait for the after_clips command from now on, so stopping the
        service before or while it runs doesn't lose them."""
        if self.cfg.after_clips:
            try:
                handoff.add(clips)
            except OSError as e:
                log.error(f"Couldn't note the clips for the after_clips hook: {e}")

    def hand_over(self):
        """Runs the after_clips command on the clips waiting for it: the new ones, and those it
        failed on or was stopped at before."""
        if not self.cfg.after_clips:
            handoff.clear()
            return
        if self._stop.is_set():
            return   # next time
        waiting = handoff.waiting()
        with self._lock:
            clips = [c for c in waiting if c not in self._handing]
            if not clips:
                return
            # In the background: an upload can take hours, and WoW may be started again
            # meanwhile. cleanup() leaves waiting clips alone, so it can go ahead.
            hook = threading.Thread(target=self.run_hook, args=(clips,), daemon=True)
            self._handing.update(clips)
            self._hooks.append(hook)   # a restart for an update waits for it
        hook.start()

    def warn_stale(self):
        """Recordings whose clips still couldn't be cut, past their retention: kept, and the
        user told once per run of the service."""
        stale = [f for f in stale_recordings(self.cfg) if f.name not in self._stale_warned]
        if not stale:
            return
        self._stale_warned.update(f.name for f in stale)
        days = self.cfg.session_retention_days
        for f in stale:
            log.warning(f"{f.name} is older than {days} days but its clips couldn't be cut; "
                        "it's kept in sessions/ until it's cut or you delete it.")
        self.notifier.send("clip_failed", f"⚠️ **{len(stale)}** recording(s) older than {days} "
                                          "days still couldn't be cut into clips. They're kept "
                                          f"instead of deleted. {SEE_LOG}")

    def report(self, results: list[SessionResult]):
        clips = [(run, clip) for r in results for run, clip in r.clips]
        if clips:
            log.info(f"{len(clips)} clip(s) saved in {self.cfg.clips_dir}")
            # A WildStar zone isn't said: a housing plot's can have a player's name in it.
            wild = {clip for r in results if r.game == wildstar.NAME for _, clip in r.clips}
            lines = [f"✅ **{len(clips)}** clip(s) saved:"]
            lines += [f"• {run.name} {run.label} ({run.length}){run_summary(run)}"
                      for run, _ in clips if not run.is_raid and not run.is_moment and not run.kind]
            lines += [f"• {wildstar_dungeon(run)}" for run, _ in clips if run.kind]
            lines += [f"• {moments_name(m.message_text for m in run.moments)}"   # names nobody
                      f"{f' ({run.label})' if run.label and clip not in wild else ''}"
                      for run, clip in clips if run.is_moment]
            lines += raid_summary([run for run, _ in clips if run.is_raid])
            self.notifier.send("clips_ready", "\n".join(lines))
        for r in results:
            if r.problem:
                if r.game == wildstar.NAME and r.detail in self._wildstar_told:
                    continue   # the same recording again: its folder is still missing, say
                if r.game == wildstar.NAME:
                    self._wildstar_told.add(r.detail)
                log.warning(r.detail)
                self.notifier.send(r.problem, f"⚠️ {r.detail}")
        if results and not clips and not any(r.problem for r in results):
            what = ("fights" if all(r.game == wildstar.NAME for r in results)
                    else "dungeon runs or raid pulls")
            log.info(f"No {what} this session.")
            self.notifier.send("no_runs", f"Session recorded; no {what} in it.")

    def run_hook(self, clips: list[Path]):
        """Runs the after_clips command on clips. Called in a thread of its own."""
        try:
            cmd = shlex.split(self.cfg.after_clips)
            cmd[0] = os.path.expanduser(cmd[0])
            log.info(f"Running the after_clips hook ({len(clips)} clip(s))")
            result = subprocess.run([*cmd, *map(str, clips)], capture_output=True, text=True,
                                    timeout=4 * 3600)
            output = (result.stdout + result.stderr).strip()
            failed = result.returncode != 0
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired) as e:
            output, failed = str(e), True
        if output:
            # Indented: a line of it can't pass for one of the log's own (logs._without_hook).
            log.info("Hook output:\n" + textwrap.indent(output, "    ", lambda _line: True))
        try:
            if not failed:
                handoff.done(clips)
            elif self._stop.is_set():
                log.info("The after_clips hook was stopped; it gets these clips again next time.")
                return
            elif old := handoff.give_up(clips):
                log.warning(f"The after_clips hook won't get {len(old)} old clip(s) again.")
        except OSError as e:
            log.error(f"Couldn't note what the after_clips hook did: {e}")
        finally:
            with self._lock:
                self._handing.difference_update(clips)
        if failed:
            log.error("The after_clips hook failed; it gets the clips still in clips/ again after "
                      "the next session.")
            self.notifier.send("hook_failed", f"❌ **The after_clips command failed.** {SEE_LOG}")
