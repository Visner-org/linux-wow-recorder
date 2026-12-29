# Reference

- [Commands](#commands)
- [Config file](#config-file)
- [Files and folders](#files-and-folders)
- [Clip details (.json)](#clip-details-json)
- [Full recording details (.json)](#full-recording-details-json)
- [Service status (status.json)](#service-status-statusjson)

## Commands

`linux-wow-recorder`:

| Command | Does |
|---|---|
| `setup` | asks for the folders and options and writes the config; offers a test recording, then to start the recorder **at every login** (the service) |
| `run` | watches for WoW and records, in the foreground (what the service runs) |
| `status` | the config, the service and what it's doing, and any problem with the setup; exit code 1 if there is one |
| `process` | cuts the recordings waiting in `sessions/` now; refuses while WoW (or WildStar, if it's on) is running |
| `add-casts` | adds what older versions didn't read to the clips and full recordings they cut, from the combat logs still there: the group's spell casts (before 1.2.0), the enemies' casts (before 1.3.4), dispels and what killed each player (before 1.3.5); refuses while clips are being cut |
| `keep <clip>...` | keeps clips forever, whatever `clip_retention_days` says; `--undo` lets them expire again. A clip is a path, or a file name in `clips/` |
| `test-recorder` | records 5 seconds to `<output>/test-recording.mkv`; refuses while the service is recording |
| `pause`, `resume` | stops recording for the rest of this session (what was recorded so far is kept), or records again; the next session always records |
| `cut-now` | while WoW runs: cuts the clips recorded so far and records on in a new file (a second or so isn't recorded); inside a key, a dungeon run or a raid boss pull, once it ends. Not for WildStar, whose clips are cut when it closes |
| `test-webhooks` | sends a test message to every webhook and names any that failed (`test-discord` is the old name) |
| `install-addon` | optional: copies the app's WoW addon, which turns combat logging on in dungeons and raids, into the AddOns folder next to the combat log folder ([user guide](user-guide.md#the-wow-addon)); `status` says whether it's installed. `--wildstar` copies [WildStar's add-on](user-guide.md#wildstar) instead, into the data folder in `[wildstar]` or the one it finds |
| `install-service` | installs and starts the systemd user service, which then **starts at every login** until `uninstall-service` (the desktop app's Settings > Advanced does the same with its "Record from every login" tick) |
| `uninstall-service` | stops and removes the service; the config and recordings stay |
| `uninstall` | a clean uninstall (Settings > Advanced > Uninstall... runs it): stops and removes the service, the autostart and menu entries the app wrote, the config, logs and runtime files, and for a uv or pipx install the program too; an RPM or Arch package is removed with the `dnf`/`pacman` command it prints. Recordings and clips stay unless asked: `--delete-recordings` removes `sessions/`, `processed/` and `clips/` (nothing else in the output folder, nor other folders' clips). `--yes` asks nothing; `--keep-program` leaves the program installed |
| `logs [-n LINES]` | where the logs are, and the service log's last lines (40) |
| `report [FOLDER]` | writes `linux-wow-recorder-report-<date>.txt` to FOLDER (default: the Desktop) for sharing by hand; nothing is sent ([Logs](#logs)). `--wildstar` adds the add-on's notes of the last WildStar session, without anyone's names |

`linux-wow-recorder-gui` (desktop app):

| Command | Does |
|---|---|
| (none) | starts the tray icon; opens Settings if nothing is set up |
| `--autostart on` / `off` | shows the tray icon at every login (and lists it in the app menu), or stops doing so |

## Config file

`~/.config/linux-wow-recorder/config.toml` (or under `$XDG_CONFIG_HOME`). `setup` and the
settings window write it, keeping a comment above each setting; you can also edit it by hand.
After a hand edit, run `systemctl --user restart linux-wow-recorder`. Settings missing from the
file take their defaults, and unknown ones are ignored. A value of the wrong kind (text where a
number goes) stops the service with a "Bad value in the config" line in its log; the settings
window shows that setting's default, and saving writes it.

### `[paths]`

| Key | Default | |
|---|---|---|
| `combat_log_dir` | (none) | WoW's `Logs` folder. Subfolders are searched too (e.g. an addon's archive). |
| `output_dir` | (none) | where `sessions/`, `processed/` and `clips/` go |

### `[recorder]`

| Key | Default | |
|---|---|---|
| `command` | `"gpu-screen-recorder"` | the recorder. For the Flatpak: `"flatpak run --command=gpu-screen-recorder com.dec05eba.gpu_screen_recorder"` |
| `capture` | `"portal"` | `"portal"`, a monitor name from `gpu-screen-recorder --list-capture-options`, or `"screen"`: the first monitor in that list, not necessarily your main one |
| `monitor` | `""` | what **Record monitor instead** switches a session to while `capture` is `"portal"`: a monitor name, or `""` for `"screen"` |
| `fps` | `30` | |
| `quality` | `""` | `"medium"`, `"high"`, `"very_high"` or `"ultra"`; empty uses gpu-screen-recorder's default |
| `audio` | `["wow"]` | one track per entry: `"wow"` is only WoW's own sound, `"default_output"` all desktop sound (WoW, Discord, music...), `"default_input"` the microphone; `"wow\|default_input"` mixes two into one track. `[]` records no sound. Anything else goes to gpu-screen-recorder's `-a` as it is, e.g. `"app:discord"`. |
| `cover` | `false` | cover parts of the picture (your chat) while recording |
| `cover_boxes` | `[]` | the parts: `"x,y,width,height"` each, as fractions of the picture, 8 at most; `"0,0.7,0.25,0.3"` is the bottom left |
| `cover_picture` | `""` | a picture to cover them with; `""` = black |
| `extra_args` | `[]` | passed to gpu-screen-recorder as they are, e.g. `["-k", "hevc"]` |

### `[clips]`

| Key | Default | |
|---|---|---|
| `pad_before` | `10` | seconds of video kept before a run |
| `pad_after` | `15` | seconds of video kept after a run |
| `min_run_minutes` | `5` | shorter runs are skipped, except completed keys |
| `raids` | `"all"` | raid boss pulls: `"all"` (a clip per pull, kills and wipes; pulls under 30 s that aren't kills are skipped), `"kills"`, or `"off"` |
| `cut_after_runs` | `true` | cut a completed key's clip a minute or two after it ends, while WoW still runs; `false` cuts everything when WoW closes |
| `key_min_level` | `0` | Mythic+ keys below this level get no clip; 0 = all |
| `key_min_time_left` | `""` | a completed key gets a clip only with at least this many minutes left on its timer; negative is over time (`-5` = up to 5 minutes over). `""` = no limit. Abandoned keys have no time left, so only the level applies to them |
| `key_max_time_left` | `""` | the same, for the most time left |
| `moments` | `["death", "level", "rare", "normal_elite"]` | short clips outside dungeons and raid pulls: `"death"` (yours), `"level"` (level-ups), `"rare"` (rare and world boss kills) and `"normal_elite"` (elite kills) in the open world, `"duel"`, `"achievement"`, `"quest"` (important and legendary ones), `"mount"` (new ones) and `"loot"` (legendary; epics too in Classic games). All but `"death"` need the WoW addon. `[]` = none, except moments saved with the addon's key |
| `moment_seconds` | `30` | seconds of video kept either side of a moment; at least 5 |
| `other_folders` | `[]` | folders on this computer the clip browser also lists clips from (only the desktop app reads it). A clip there whose `.json` stayed in `clips/` is matched to it by name, ignoring spaces, hyphens and punctuation, so a renamed copy still finds its details |

### `[storage]`

| Key | Default | |
|---|---|---|
| `session_retention_days` | `3` | full recordings are deleted this many days after they're made; 0 = never. One whose clips couldn't be cut is kept, with a warning |
| `clip_retention_days` | `0` | clips are deleted this many days after they're cut; 0 = never. Kept clips never are. |
| `min_free_gb` | `20` | warn below this much free space on the output folder's drive |
| `stop_below_gb` | `5` | stop recording below this |

### `[discord]`

| Key | Default | |
|---|---|---|
| `webhook_urls` | `[]` | Discord or Fluxer webhook URLs, at most 25; every message goes to each one. They must start with `https://`. `[]` = no messages. An older config's single `webhook_url` is read as the first entry |

`[discord.notify]`, one true/false per message:

| Key | Default | Sent when |
|---|---|---|
| `session_started` | false | WoW started and recording began |
| `combat_log_started` | false | WoW started writing a combat log (checked once a minute) |
| `session_ended` | false | WoW closed and the recording was saved |
| `clips_ready` | true | clips are ready after a session |
| `no_runs` | false | a session ended with no dungeon runs or raid pulls in it |
| `no_combat_log` | true | no combat log covers a session |
| `combat_log_off` | true | WoW has run 10 minutes and no combat log is being written |
| `recording_failed` | true | the recorder didn't start, or stopped mid-session |
| `low_disk_space` | true | free space is under `min_free_gb`, or recording stopped under `stop_below_gb` |
| `clip_failed` | true | a clip couldn't be cut |
| `hook_failed` | true | the `after_clips` command failed |
| `cleanup` | false | old recordings were deleted |

### `[hooks]`

| Key | Default | |
|---|---|---|
| `after_clips` | `""` | a command run after each session (in the background), with the new clips' paths added as arguments. If it fails or is cut short, it gets the clips still in `clips/` again after the next session, for up to 7 days. `~` is expanded in the program's path. It's split like a shell would, but not run through one, so pipes and `&&` need a script. |

### `[clips_window]`

What the clips window shows. Only the desktop app reads these (Settings > Clips and storage >
Clips window); `false` hides it.

| Key | Default | |
|---|---|---|
| `raids` | `true` | the Raids view (raid boss pull clips) |
| `tales` | `true` | the Talebound view (Talebound tale clips) |
| `full_sessions` | `true` | the Full sessions view (the whole recordings) |
| `hide_chat` | `true` | the Hide chat button |
| `highlights` | `true` | the Highlight button (save part of a clip) |
| `youtube` | `true` | the Upload to YouTube button |

With both views off, the Keystones button is hidden too.

### `[updates]`

| Key | Default | |
|---|---|---|
| `check` | `false` | the tray app asks GitHub once a day for the newest release's version (`api.github.com/repos/Visner-org/linux-wow-recorder/releases/latest`; the request carries nothing about you) and, if it's newer, says so in a popup once and in the menu, with a link. It never downloads or installs anything. Setup asks; configs from before 0.6.0 stay `false` until you tick it in Settings > About. |

### `[wow]`

| Key | Default | |
|---|---|---|
| `enabled` | `true` | record WoW. `false` (only WildStar) needs no `combat_log_dir`, never looks for WoW, and hides what's about WoW in the app |

### `[wildstar]`

[WildStar](user-guide.md#wildstar); Settings > Game and capture, and with both games Settings > WildStar.
With WoW off, `cover_chat` and `after_clips` count as on.

| Key | Default | |
|---|---|---|
| `enabled` | `false` | record WildStar |
| `data_dir` | `""` | its data folder, in its Wine prefix: `.../AppData/Roaming/NCSOFT/WildStar`. The add-on goes in its `Addons/`, and what that noted is read from its `AddonSaveData/` |
| `fights` | `"all"` | which fights get a clip: `"all"`, or `"best"` for only those with a boss killed (rank 4 or higher), your death, or three or more kills; in a dungeon only its toughest foes and your deaths |
| `cover_chat` | `true` | the chat cover (`[recorder]` `cover`, with the same boxes) goes for WildStar too |
| `after_clips` | `false` | the `after_clips` command gets WildStar's clips too |

### `[daemon]`

| Key | Default | |
|---|---|---|
| `poll_interval` | `5` | seconds between checks for the game |

### `[logging]`

| Key | Default | |
|---|---|---|
| `detailed` | `false` | adds detailed (debug) lines to the logs, for tracking down a problem |

## Files and folders

| Path | |
|---|---|
| `~/.config/linux-wow-recorder/config.toml` | the config |
| `~/.config/linux-wow-recorder/gui.ini` | the desktop app's own choices: the clips window's view, and when GitHub was last asked about a new version and what it said |
| `~/.config/systemd/user/linux-wow-recorder.service` | the service, written by `install-service` or the desktop app's setup; it starts at login only when linked into `default.target.wants/` (enabled). If the program it starts is gone (the app was reinstalled another way, say uv and then a package), the desktop app points it at itself when it opens |
| `~/.config/autostart/linux-wow-recorder-gui.desktop` | starts the tray icon at login |
| `~/.local/share/applications/linux-wow-recorder-gui.desktop` | the app menu entry |
| `~/.local/state/linux-wow-recorder/recorder.json` | the recorder's process, so a restarted service can stop one left running |
| `~/.local/state/linux-wow-recorder/wildstar-addon.json` | where WildStar's add-on was installed, for uninstalling |
| `~/.local/state/linux-wow-recorder/logs/` | the logs ([below](#logs)) |
| `$XDG_RUNTIME_DIR/linux-wow-recorder/status.json` | what the service is doing ([below](#service-status-statusjson)) |
| `$XDG_RUNTIME_DIR/linux-wow-recorder/control.json` | a pause (`pause` or the tray), a cut (`cut-now` or the tray), a switch to the monitor or another pick (tray or clips window), for one session |
| `<WoW>/_retail_/Interface/AddOns/LinuxWoWRecorder/` | the WoW addon (`install-addon` or Settings); updated by the service when the app has a newer one, removed by uninstall |
| `<WildStar data folder>/Addons/FightNotes/` | WildStar's add-on (`install-addon --wildstar` or Settings); updated and removed the same way |
| `<output>/sessions/` | the recording being made, and recordings not cut yet (`2026-10-08_19-03-12.mkv`) |
| `<output>/processed/` | full recordings already cut, each with its details (`.json`) and, once the clip browser has shown it, a picture (`.jpg`) |
| `<output>/clips/` | the clips (`.mp4`), their details (`.json`) and pictures (`.jpg`) |

Recordings are `.mkv`, which stays playable even if the recorder is killed. Clips are `.mp4`
with the index at the front (written once, in space kept for it), so they play in browsers and
web galleries before they're fully downloaded.

## Logs

Everything is in `~/.local/state/linux-wow-recorder/logs/` and stays on this computer. The app
never sends logs anywhere: webhook messages say that something went wrong and point here, without
log lines, error output or file paths.

| File | |
|---|---|
| `recorder.log` | the background service; each start is logged with the app version, distro, kernel and desktop (also in its journal, `journalctl --user -u linux-wow-recorder`) |
| `app.log` | the desktop app |
| `cli.log` | the other commands (`process`, `test-recorder`, `setup`, ...) |
| `sessions/<date time>.log` | gpu-screen-recorder's own output, one file per recording; the last 10 are kept |
| `crash.log` | a hard crash's stack trace, if one ever happens |

`recorder.log`, `app.log` and `cli.log` start a new file at 1 MB and keep 4 old ones (`.log.1` ...), and any
log untouched for 30 days is deleted. Lines are cleaned before they're written: webhook links
become `webhook 2 (...a1b2)`, the home folder `~`, and the computer's name, the user name, IP
addresses and the names of players you dueled are replaced. gpu-screen-recorder's own output is saved as it is.

**Report file:** `linux-wow-recorder report`, or Settings > Make a report file, writes a plain
text file with the app, system, gpu-screen-recorder and ffmpeg versions, the GPU, the config
(webhook links and the `after_clips` command removed) and the end of each log, all cleaned the
same way. It's for sharing by hand when asking for help; read it first.

## Clip details (.json)

Each clip has a `.json` file of the same name beside it, written when the clip is cut. Other
programs are welcome to read it, e.g. a web gallery that shows the deaths on a timeline. Times
called "at", "start" or "end" are **seconds from the clip's start**. Times called `run_*` and
`clip_start` are Unix times. Anything that happened outside the clip is left out (a run split
over two recordings gets one clip from each, each with its own part).

```json
{
  "version": 1,
  "dungeon": "Ara-Kara, City of Echoes",
  "label": "+11 Timed",
  "level": 11,
  "result": "completed",
  "run_start": 1791694680.0,
  "run_end": 1791696281.0,
  "run_length": "26m41s",
  "timer": 1601.0,
  "time_limit": 1800,
  "clip_start": 1791694670.0,
  "clip_length": 1626.0,
  "run_offset": 10.0,
  "bosses_killed": 3,
  "deaths_total": 2,
  "encounters": [
    {"name": "Avanoxx", "start": 205.3, "end": 291.0, "killed": true, "forces": 41.8}
  ],
  "deaths": [
    {"name": "Tank-Realm-US", "at": 742.1}
  ],
  "lusts": [
    {"name": "Bloodlust", "caster": "Shammy-Realm-US", "at": 206.0}
  ],
  "player": "Tank-Realm-US",
  "casters": ["Tank-Realm-US", "Healer-Realm-US"],
  "casts": [[198.4,53600,0],[199.1,774,1],[201.2,19750,0,1.5]],
  "spells": {"53600": "Shield of the Righteous", "774": "Rejuvenation", "19750": "Flash of Light"},
  "recording": "2026-10-10_19-03-12.mkv",
  "thumbnail": "2026-10-10 19-03 Ara-Kara, City of Echoes +11 Completed (26m41s).jpg",
  "keep": false
}
```

| Field | |
|---|---|
| `version` | the format's version; it goes up if fields change meaning |
| `dungeon` | the dungeon's name as WoW logs it; a raid pull's boss |
| `label` | `"+11 Timed"`, `"+11 Over time"`, `"+11 Completed"` (a dungeon whose time limit the app doesn't know), `"+10 Abandoned"`, or a difficulty: `"Heroic"`, `"Mythic"`, `"Normal"`, `"Timewalking"`, `"Follower"`; a raid pull's difficulty and result: `"Heroic Kill"`, `"LFR Wipe"` |
| `level` | the keystone level, or `null` without a key |
| `result` | `"completed"`, `"abandoned"`, or the difficulty in lower case; a raid pull's `"kill"` or `"wipe"` |
| `kind`, `raid`, `difficulty`, `pull` | a raid pull's only: `"raid"`, the raid's name, its difficulty (`"LFR"`, `"Normal"`, `"Heroic"`, `"Mythic"`, ...), and the pull's number on that boss and difficulty in the recording, from 1 |
| `kind`, `zone`, `moments` | a moment clip's only: `"moment"`, the zone it happened in, and each moment as `{"kind", "what", "at"}`: `"death"`, `"level"`, `"elite"`, `"duel"`, `"achievement"`, `"quest"`, `"mount"`, `"loot"` or `"mark"` (saved with the addon's key); what happened (`"Death"`, `"Level 12"`, `"Elite: Bristleback Chief"`); and when. `dungeon` is what happened (`"Death + Level 12"`), `label` the zone, `result` `"moment"`, and `run_length` the clip's length |
| `game` | `"WildStar"` for a WildStar clip; not there for WoW's. A fight's is a moment clip (`kind`), with two kinds of moment of its own: `"kill"` and `"fight"` (nothing died). A whole dungeon's `kind` is `"dungeon"`: `label` is `"Dungeon"`, `"Adventure"`, `"Expedition"`, `"Raid"`, `"Battleground"` or `"Best guess"`, `encounters` the toughest foes, and `deaths` only yours, as `"You"` |
| `marks` | what the WoW addon noted during the clip, shaped like `moments`; added once WoW is closed, and only there when there is any |
| `highlight`, `chat_hidden` | a copy's only: a highlight has `{"of", "start", "end", "length"}` (the clip it was cut from, where, and how long; `"session": true` if from a full recording); `chat_hidden` is `true` for a copy with the chat blacked out |
| `run_start`, `run_end` | when the run started and ended |
| `run_length` | the in-game timer for a completed key, the run's length otherwise |
| `timer` | a completed key's in-game time in seconds, death penalties included; `null` otherwise |
| `time_limit` | a completed key's dungeon's time limit in seconds (`keytimers.py`); `null` if not known. Clips cut before 0.8.1 don't have it; the clip browser looks the dungeon up by name |
| `clip_start`, `clip_length` | where the clip starts, and how long it is |
| `run_offset` | how far into the clip the run starts (`pad_before`, unless the recording started later) |
| `bosses_killed`, `deaths_total` | over the whole run |
| `encounters` | each boss pull: its name, start, end (`null` if the log ended mid-pull) and whether it was a kill. A wipe and the kill after it are separate pulls of the same boss. A key's kills have `forces`, the enemy forces percent then (`forces.py`); `null` for wipes, dungeons without a key or not in the table, keys with `log_late`, and older clips. |
| `log_late` | a key whose combat log began after its timer did: by this many seconds. Only there when it did; its forces are left out, since kills before the log began aren't in it |
| `deaths` | each player death: the name as logged (`Name-Realm-Region`) and when. Since 1.3.5, when the log has them, `hits`: the last hits on that player in the 10 seconds before (5 at most, oldest first), each with `at` (seconds before the death, 0 or below), `by` (who did it; `""` for falling and the like), `spell`, `amount`, and `"killing": true` on the one that killed (the last with overkill, or else the last) |
| `dispels` | the group's dispels, purges and Spellsteals (pets' too), each as `[at, who, the spell ID taken off, whom it was on]`, all on one line; their spells are in `spells`. Clips cut before 1.3.5 don't have them (`add-casts`) |
| `log_basic`, `log_version` | only there when something's off with the combat log: `log_basic` is `true` when Advanced Combat Logging was off; `log_version` is the log's `COMBAT_LOG_VERSION` when it's newer than the app knows |
| `lusts` | each Bloodlust-type effect: `"Bloodlust"`, `"Heroism"`, `"Time Warp"`, `"Primal Rage"`, `"Fury of the Aspects"`, `"Harrier's Cry"` or `"Drums"`; the caster (the drummer for drums), or `null` when the log doesn't say; and when |
| `player`, `casters`, `casts`, `spells` | the spells cast by the group: `player` is the one whose WoW wrote the combat log (`null` if they cast nothing), `casters` everyone who cast, `player` first, then by how much they cast; each `SPELL_CAST_SUCCESS` in `casts` as `[at, spell ID, index in casters]`, plus the cast time in seconds for a hard cast, all on one line; since 1.3.5 a cast that was begun and never finished is `[at, spell ID, index, 0, "stopped"]`, `at` being when it began; `spells` names the IDs. Clips cut before 1.2.0 don't have them (`add-casts`). A full recording's `.json` has them too, for the whole recording, not in its `runs` |
| `enemies`, `enemy_casts` | the spells cast by hostile mobs: `enemies` their names, by how much they cast; each cast in `enemy_casts` as `[at, spell ID, index in enemies]`, `at` being when it began (its `SPELL_CAST_START`, or an instant's `SPELL_CAST_SUCCESS`), then its cast time in seconds if it's known (0 if not), and for one that didn't go off `"kicked"` and who kicked it (a player, or a pet's name), or `"stopped"` (no kick seen: a stun, the mob died...); all on one line. Their spells are in `spells`. Clips cut before 1.3.4 don't have them (`add-casts`). A full recording's `.json` has them too |
| `recording` | the full recording it was cut from |
| `thumbnail` | a 480 px wide picture from the clip, 20 s into the first boss pull (a minute into the run without one), beside it; `null` if ffmpeg couldn't make it. Clips cut before pictures existed get one from the clip browser, as `<clip>.jpg`. |
| `keep` | `true` keeps the clip forever, whatever `clip_retention_days` says |

Clips cut by versions from before the `.json` existed don't have one. The clip browser falls
back on the clip's name for those.

## Full recording details (.json)

Each full recording in `processed/` gets a `.json` of the same name when it's cut, for the clip
browser's **Full sessions**. Times in it are **seconds from the recording's start**, except
`recording_start` (a Unix time); `runs` holds each dungeon run and raid pull in the recording, shaped like a
clip's details above, including runs too short to get a clip. `"moments": "pending"` is there
until its moment clips are cut (once WoW is closed). `keep` works as it does for clips:
a kept recording is never deleted, whatever `session_retention_days` says. Those days count from
`processed_at` (a Unix time), when it was cut. Recordings cut by
0.5.0 or earlier have no `.json`; the clip browser finds their runs from the clips cut from them
(while those clips exist).

```json
{
  "version": 1,
  "recording_start": 1791692400.0,
  "length": 8040.3,
  "runs": [{"dungeon": "Ara-Kara, City of Echoes", "label": "+11 Completed", "run_offset": 2280.0, "...": "..."}],
  "keep": false,
  "processed_at": 1791700500.0
}
```

## Service status (status.json)

The service writes what it's doing to `$XDG_RUNTIME_DIR/linux-wow-recorder/status.json`, whole,
on every change. The tray icon and `status` read it, and so can your own scripts. If the file
is missing, its `pid` isn't running, or `state` is `"stopped"`, the service isn't running.

```json
{
  "pid": 12345,
  "state": "recording",
  "wow": true,
  "wildstar": false,
  "flavor": "Retail",
  "session_start": 1791694600.0,
  "wow_pid": 4321,
  "recording_file": "/media/games/wow-recordings/sessions/2026-10-10_19-03-12.mkv",
  "free_gb": 412.3,
  "problem": null,
  "picking": false,
  "capture": "portal",
  "monitor_switch": false,
  "cut_waiting": false,
  "last_session": {"end": 1791610000.0, "clips": ["/media/.../clips/....mp4"], "problems": []},
  "updated": 1791694660.2
}
```

| `state` | |
|---|---|
| `waiting` | watching for the game |
| `recording` | WoW is running and being recorded |
| `not_recording` | WoW is running but isn't being recorded: the screen-share dialog is waiting for a pick (`picking`), the recorder failed, or the disk is nearly full (`problem` says which) |
| `paused` | WoW is running; recording was paused for this session (`pause`, or the tray) |
| `processing` | cutting clips after a session (while WoW isn't running) |
| `stopped` | the service has exited |

`problem` is a sentence while something is wrong, `null` otherwise. `wow` and `wildstar` are which
games it records; while WildStar is the game running, `flavor` is `"WildStar"` and `wow_pid` its process. `capture` is what this
session records (`-w`), and `monitor_switch` is true once it was switched to the monitor. `cut_waiting` is
true while a cut asked for (`cut-now`) waits for a key, dungeon run or boss pull to end. `last_session` is the last
time recordings were cut: when, the new clips, and any problems (as Discord message text).
