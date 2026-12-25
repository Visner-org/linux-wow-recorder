"""The clips the after_clips command hasn't taken yet, in a small file that outlives the service:
a command that failed, or was cut short by logging out, gets them again next time."""

import contextlib
import json
import threading
import time
from pathlib import Path

from .config import STATE_DIR

WAITING_FILE = STATE_DIR / "after_clips.json"
# A command that still fails on a clip this long after it was cut won't get it again.
GIVE_UP_AFTER = 7 * 86400
_lock = threading.Lock()   # the cutter and the commands' threads both write the file


def _load() -> dict[str, float]:
    """Each waiting clip's path, and when it was cut."""
    try:
        data = json.loads(WAITING_FILE.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, (int, float))}


def _save(waiting: dict[str, float]):
    if not waiting:
        WAITING_FILE.unlink(missing_ok=True)
        return
    WAITING_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = WAITING_FILE.with_name(WAITING_FILE.name + ".tmp")
    tmp.write_text(json.dumps(waiting, indent=1))
    tmp.replace(WAITING_FILE)


def add(clips: list[Path]):
    with _lock:
        waiting, now = _load(), time.time()
        for clip in clips:
            waiting.setdefault(str(clip), now)
        _save(waiting)


def waiting() -> list[Path]:
    """The clips still waiting, oldest first. One that was deleted is forgotten, but not one
    whose whole folder is missing: its drive may not be mounted yet."""
    with _lock:
        found = _load()
        gone = [p for p in found if not Path(p).exists() and Path(p).parent.is_dir()]
        if gone:
            found = {p: t for p, t in found.items() if p not in gone}
            with contextlib.suppress(OSError):
                _save(found)
    return [Path(p) for p in sorted(found, key=found.get) if Path(p).exists()]


def done(clips: list[Path]):
    """The command took these."""
    with _lock:
        waiting = _load()
        _save({p: t for p, t in waiting.items() if Path(p) not in clips})


def give_up(clips: list[Path]) -> list[Path]:
    """The command failed on these: forgets the ones it has had long enough, and returns them."""
    with _lock:
        waiting, before = _load(), time.time() - GIVE_UP_AFTER
        old = [c for c in clips if waiting.get(str(c), before) < before]
        if old:
            _save({p: t for p, t in waiting.items() if Path(p) not in old})
    return old


def clear():
    with _lock:
        WAITING_FILE.unlink(missing_ok=True)
