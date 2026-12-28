# Linux WoW Recorder

Records World of Warcraft and WildStar on Linux, and cuts the clips for you.

- **World of Warcraft:** one clip per dungeon run and per raid boss pull, with the boss pulls,
  deaths and lusts marked.
- **WildStar:** one clip per fight and per dungeon, with your deaths marked. See [WildStar](#wildstar).

**Everything stays on your computer.** No account, no telemetry. See [Privacy](#privacy).

![The clip browser: Mythic+ clips with their results, and a run's timeline of boss pulls, deaths and lusts](docs/screenshot.png)

**New in 2.0:** it asks which game you play and can record [WildStar](#wildstar) too, or only WildStar.
There's also a new theme, Cosmic Toon. If you use it for WoW, nothing changes unless you turn WildStar on.
Older changes: [Releases](../../releases).

**Docs:** [user guide](docs/user-guide.md) · [reference](docs/reference.md) ·
[development](docs/development.md)

## What it does

- **Notices the game by itself**, however you launch it (Lutris, Heroic, Bottles, Steam/Proton, Wine),
  and records with [gpu-screen-recorder](https://git.dec05eba.com/gpu-screen-recorder/about/).
- **Cuts the clips itself**: each Mythic+ key a minute or two after it ends, each dungeon
  without a key and each raid boss pull when WoW closes. No re-encoding, so it takes seconds.
  Full recordings are deleted after 3 days.
- **Only the game's sound** by default, so Discord and music stay out.
- **Only the game's window** if you like, so notifications stay out.
- **Clip browser** with a timeline of pulls, deaths, lusts and casts, the enemies' casts too,
  and what killed whom (casts and killers: WoW only); highlights, drawing on a frame, **Hide chat** (a copy with your chat
  blacked out), two clips side by side, and a YouTube description with chapters.
- **Discord or Fluxer messages** (optional) when clips are ready or something goes wrong.
- WoW: Retail, Classic, PTR and beta. Runs as you, never as root.

## WildStar

![Setup asks which game you play: World of Warcraft, WildStar or both](docs/setup-game.png)

Setup asks which game you play: World of Warcraft, WildStar or both. For WildStar it finds the
game's folder and installs a small add-on. You get a clip of each fight, with your deaths marked,
and one of each whole dungeon, when WildStar closes: that's when the game saves what the add-on noted.

Already set up? It's the first thing in **Settings**. More in the
[user guide](docs/user-guide.md#wildstar).

It's new: tried on one PC, with ordinary fights. Nobody has recorded a dungeon with it yet. If one is
missing or wrong, click **Dungeon missing or wrong? Tell us**.

## Privacy

- It connects to nothing, unless you add a webhook (Discord or Fluxer) or turn on the daily
  update check (asks GitHub for the newest version number, nothing else).
- Messages never contain logs, paths, computer details or character names.
- Logs stay on your computer, with your names, IPs and webhook links already blanked out.
  **Make a report file** writes a copy you can share yourself; nothing is sent.
- The YouTube button only opens youtube.com/upload in your browser. You do the upload.
- The game's chat is in your clips. Turn on **Cover chat while recording**, or use **Hide chat**
  before sharing.

Check it yourself: `grep -rn urlopen src/` finds the only two places that connect,
[`notify.py`](src/linux_wow_recorder/notify.py) and
[`updates.py`](src/linux_wow_recorder/updates.py). The tests fail if anything else does.

## Requirements

- Linux with systemd, on X11 or Wayland; Python 3.11+
- gpu-screen-recorder (distro package or Flatpak) and ffmpeg
- For WoW: **combat logging on** (`/combatlog`, or an auto-logging addon) with *Advanced Combat
  Logging* on. Without a log a session is recorded but not cut. There's also an
  [optional addon](docs/user-guide.md#the-wow-addon).
- For WildStar: the Fight Notes add-on, which setup installs for you

## Install

Recording is proven on Nobara 44. Other distros install and set up fine in VMs, but haven't
recorded on a real PC yet. If you try one, please say how it went in an issue.

**Nobara, Fedora 44:** download the `.rpm` from [Releases](../../releases), then

```bash
sudo dnf install ./linux-wow-recorder-2.0.1-1.fc44.noarch.rpm
```

On plain Fedora, also install the gpu-screen-recorder Flatpak (below).

**Ubuntu 25.10+, Debian 13:** download the `.deb` from [Releases](../../releases), then

```bash
sudo apt install ./linux-wow-recorder_2.0.1-1_all.deb
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user flathub com.dec05eba.gpu_screen_recorder
```

**Arch, CachyOS:** build the package in `packaging/aur`:

```bash
sudo pacman -S --needed git base-devel
git clone https://github.com/Visner-org/linux-wow-recorder
cd linux-wow-recorder/packaging/aur && makepkg -si
```

**Everything else** (Bazzite, Fedora Atomic, SteamOS, Ubuntu 24.04, Mint, Pop!_OS, openSUSE):
install ffmpeg and gpu-screen-recorder (your distro's package, or the Flatpak above), then

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
uv tool install 'linux-wow-recorder[gui] @ git+https://github.com/Visner-org/linux-wow-recorder'
linux-wow-recorder-gui
```

Per-distro notes, the Steam Deck and running without the desktop app:
[user guide](docs/user-guide.md).

## Setting it up

Open **Linux WoW Recorder** from the app menu. The first time, it asks which game you
play, the game's folder, an output folder (a few GB per hour), what to record and which sound, and
optional webhooks. Then record a 5-second test and save. It records while the app is open; Settings >
Advanced can start it at login instead.

Stock GNOME needs the
[AppIndicator](https://extensions.gnome.org/extension/615/appindicator-support/) extension for
the tray icon.

## Commands

```bash
linux-wow-recorder setup            # set up in the terminal
linux-wow-recorder status           # settings, service state, problems
linux-wow-recorder cut-now          # cut the clips so far while WoW runs
linux-wow-recorder report           # a report file to share by hand
```

All commands: [reference](docs/reference.md).

## Getting help

Open an issue. A report file (Settings > Make a report file) helps; read it first and share
what you're happy with.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).

Not affiliated with Blizzard Entertainment or NCSOFT. World of Warcraft and WildStar are
trademarks of their owners.

Enemy forces counts are from [Mythic Dungeon Tools](https://github.com/Nnoggie/MythicDungeonTools)
by Nnoggie and its contributors. Thanks!

## Development

```bash
uv sync --extra gui
uv run pytest
```

How it works and the rules for changes: [docs/development.md](docs/development.md).
