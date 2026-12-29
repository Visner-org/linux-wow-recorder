# Built by packaging/build-rpm.sh from the wheel it makes; not for building from a source RPM.
# For Fedora-based distros (Nobara, Fedora). Every dependency comes from the distro's repos, except
# gpu-screen-recorder on plain Fedora: it's only recommended, so the Flatpak can stand in.
%global debug_package %{nil}
# The chat cover (cover-x86_64.so) is the one built file, and optional: on another computer the app
# builds its own. The package stays noarch.
%global _binaries_in_noarch_packages_terminate_build 0
%global __requires_exclude_from /cover-[^/]*\\.so$
%global __provides_exclude_from /cover-[^/]*\\.so$

Name:           linux-wow-recorder
Version:        %{app_version}
Release:        1%{?dist}
Summary:        Records World of Warcraft sessions and cuts one clip per dungeon run
License:        GPL-3.0-or-later
BuildArch:      noarch
Source0:        %{wheel_name}
Source1:        linux-wow-recorder-gui.desktop
Source2:        LICENSE

Requires:       python(abi) = %{python_abi}
Requires:       python3-pyside6
# In Nobara's repos, not Fedora's; dnf installs it where it can and skips it where it can't.
Recommends:     gpu-screen-recorder
Recommends:     flatpak
# Opens the screen-share dialog once WoW's window is up; without it, right away.
Recommends:     xprop
# Either ffmpeg (RPM Fusion) or ffmpeg-free provides these.
Requires:       /usr/bin/ffmpeg
Requires:       /usr/bin/ffprobe
Requires:       grep
Requires:       systemd

%description
Watches for World of Warcraft, records the whole session with gpu-screen-recorder, and afterwards
cuts one clip per Mythic+ run from the combat log. A tray icon shows when it's recording; the
window lists the clips with their bosses, deaths and lusts. It can record WildStar too.

%prep
cp %{SOURCE2} .

%build

%install
pip3 install --root %{buildroot} --prefix /usr --no-deps --no-index --no-compile \
    --no-warn-script-location --disable-pip-version-check %{SOURCE0}
rm -f %{buildroot}%{python_sitelib}/*.dist-info/direct_url.json
sed -i '/direct_url.json/d' %{buildroot}%{python_sitelib}/*.dist-info/RECORD
echo rpm > %{buildroot}%{python_sitelib}/linux_wow_recorder-%{app_version}.dist-info/INSTALLER
install -Dm644 %{SOURCE1} %{buildroot}%{_datadir}/applications/linux-wow-recorder-gui.desktop
install -Dm644 %{buildroot}%{python_sitelib}/linux_wow_recorder/gui/icon.svg \
    %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/linux-wow-recorder.svg

%files
%license LICENSE
%{_bindir}/linux-wow-recorder
%{_bindir}/linux-wow-recorder-gui
%{python_sitelib}/linux_wow_recorder/
%{python_sitelib}/linux_wow_recorder-%{app_version}.dist-info/
%{_datadir}/applications/linux-wow-recorder-gui.desktop
%{_datadir}/icons/hicolor/scalable/apps/linux-wow-recorder.svg

%preun
if [ "$1" -eq 0 ]; then
    echo "Before removing: each user who set it up should run 'linux-wow-recorder uninstall-service'"
    echo "(the service lives in their ~/.config/systemd/user)."
fi

%changelog
* Tue Dec 29 2026 Linux WoW Recorder - 2.0.5-1
- WildStar: the add-on is now Journey (it was Fight Notes); the old one is swapped out by itself

* Mon Dec 28 2026 Linux WoW Recorder - 2.0.4-1
- WildStar: dying in a dungeon no longer splits its clip

* Mon Dec 28 2026 Linux WoW Recorder - 2.0.3-1
- WildStar: a multi-kill is three or more, and eggs and the like don't count
- WildStar: in a dungeon, only bosses and your deaths get their own clip (with "Only bosses, deaths and multi-kills")
- WildStar: a boss whose kill the game didn't tell of says "fight over", not "not killed"

* Mon Dec 28 2026 Linux WoW Recorder - 2.0.2-1
- WildStar: choose which fights get a clip, every one or only bosses, deaths and multi-kills

* Sun Dec 27 2026 Linux WoW Recorder - 2.0.1-1
- Setup asks which game you play: WoW, WildStar or both. Change it at the top of Settings
- WildStar only: no WoW settings or views, and the Cosmic Toon theme until you pick one
- WildStar's clips have their own views: Fights, Deaths and Dungeons
- One clip for a whole WildStar dungeon, with deaths and tough foes marked. Not tried in a real one yet
- Dungeon missing or wrong? Tell us: makes a file for you to read, then share

* Sun Dec 27 2026 Linux WoW Recorder - 2.0.0-1
- Records WildStar too, with a clip of each fight: turn it on in Settings > WildStar
- A new theme: Cosmic Toon
- The clips window can show one game's moments and full sessions
- Messages no longer name the player you dueled

* Tue Dec 22 2026 Linux WoW Recorder - 1.3.22-1
- Fixes a rare freeze when pausing a clip

* Tue Dec 22 2026 Linux WoW Recorder - 1.3.21-1
- The tray icon has the app icon's colors

* Tue Dec 22 2026 Linux WoW Recorder - 1.3.20-1
- Cover your chat while recording, with black boxes or a picture
- A "save that" key in the WoW addon, and clips of duels, achievements, quests, mounts and loot
- Compare two clips of the same boss or dungeon side by side
- Highlights that fit an upload limit, or upright for phones
- A volume for each sound track

* Tue Dec 22 2026 Linux WoW Recorder - 1.3.18-1
- A failed or interrupted After clips command gets its clips again after the next session
- Recording restarts after a crash once disk space is back, or while the screen-share dialog is open
- When one clip can't be cut, the others are no longer cut and sent again
- Less memory for big combat logs, and Full sessions opens faster

* Sat Dec 19 2026 Linux WoW Recorder - 1.3.17-1
- Themes: Settings > Appearance has seven colors, or your desktop's own
- A new app icon

* Sat Dec 19 2026 Linux WoW Recorder - 1.3.16-1
- A new vaporwave look, the same on every desktop
- Clips window: search, sort and settings share one row above the list

* Fri Dec 18 2026 Linux WoW Recorder - 1.3.15-1
- Clips window: a Sort button, keyboard shortcuts (Ctrl+F, Ctrl+1 to 5) and a ? that lists them
- Kept clips show a gold star; Settings has a search box

* Thu Dec 17 2026 Linux WoW Recorder - 1.3.14-1
- Rare and world boss kills are clipped again with settings from before 1.3.13

* Thu Dec 17 2026 Linux WoW Recorder - 1.3.13-1
- Back-to-back runs of the same dungeon are no longer merged into one clip
- Dungeons entered without a zone change (such as Deadmines in WoW Forever) are now clipped
- Skips Auto Shot and wand Shoot in casts, fixing Hunter cast tracking, and ignores outsider kicks
- Moments split rare/world boss kills from regular elites, stop overlapping, and show on the timeline
- Adds Classic / WoW Forever major cooldowns, checks other WoW clients' logs in Settings, and updates the addon TOC

* Fri Dec 04 2026 Linux WoW Recorder - 1.3.12-1
- Talebound tales are cut as clips, with their own button in the clips window
- WoW Forever runs are named for the dungeon, not "UNKNOWN AREA"

* Fri Nov 27 2026 Linux WoW Recorder - 1.3.10-1
- Finds keys that were missed when WoW set the dungeon's difficulty late
- Settings keeps a sound setup edited in the config file
- The clip browser uses less CPU while it's closed
- Fixes for a few rare crashes and leftover files

* Wed Nov 25 2026 Linux WoW Recorder - 1.3.9-1
- Keeps trying when recording fails, instead of giving up until WoW is restarted
- No more frozen video when WoW's window is lost several times in a session
- The "session ended" message is sent when WoW's window closes first
- Other programs that name Wow.exe no longer start a recording

* Mon Nov 23 2026 Linux WoW Recorder - 1.3.8-1
- Fixes recording when the service starts at login before the desktop is ready

* Sun Nov 22 2026 Linux WoW Recorder - 1.3.7-1
- The screen-share dialog opens as soon as WoW's window is up on KDE, also with Wine's
  Wayland driver, instead of after a minute

* Sun Nov 22 2026 Linux WoW Recorder - 1.3.6-1
- Fixes recording after logging out and back in: screen sharing is restarted when it's broken,
  and the tray says so if that doesn't help

* Wed Nov 11 2026 Linux WoW Recorder - 1.3.5-1
- Deaths say what killed, with the last hits before them
- A Kicks tab: who kicked and dispelled, and the kickable casts that went off
- Coming up: the enemies' next casts, with a countdown
- A key's boss kills are compared with your best run of that dungeon
- A note when Advanced Combat Logging is off or the combat log's version is new
- Casts you stopped are marked; right-click an enemy's cast to hide that spell

* Wed Nov 11 2026 Linux WoW Recorder - 1.3.4-3
- add-casts reaches copies and highlights made from older recordings
- Your own casts keep two rows beside the enemies' lane

* Wed Nov 11 2026 Linux WoW Recorder - 1.3.4-2
- The play button and scrub bar sit right under the video, the casts below them
- The scrub bar stands out on dark and light themes

* Wed Nov 11 2026 Linux WoW Recorder - 1.3.4-1
- Enemies' casts in their own lane under the group's, with kicked casts marked
- Pick which enemies show, and hide their spammed spells
- add-casts adds enemies' casts to older clips

* Tue Nov 10 2026 Linux WoW Recorder - 1.3.3-4
- setup asks again for a webhook link that doesn't start with https://
- test-recorder says so when no output folder is set

* Tue Nov 10 2026 Linux WoW Recorder - 1.3.3-3
- Settings opens even when the config file has a value it can't read
- Drawings and chat-hidden copies of clips in other folders go to the clips folder
- Webhook links must start with https://, and messages never ping anyone

* Mon Nov 09 2026 Linux WoW Recorder - 1.3.3-2
- Clear old logs keeps the logs of a recording it can't read
- One bad line in the combat log no longer stops a recording's clips

* Mon Nov 09 2026 Linux WoW Recorder - 1.3.3-1
- Saving after the 5-second test restarts the service with the new settings
- A wrong webhook link no longer stops the other messages
- Fixes for cutting clips while WoW runs, long moment clip names and the update check

* Mon Nov 09 2026 Linux WoW Recorder - 1.3.2-1
- A paused clip no longer shows the app as playing sound

* Mon Nov 09 2026 Linux WoW Recorder - 1.3.1-1
- Elite and rare kill clips start before the fight, so long kills are whole

* Fri Nov 06 2026 Linux WoW Recorder - 1.3.0-1
- A key's clip is cut as soon as it's done, while you play on
- Rules for which keys get a clip: lowest level, least and most time left
- Moments: short clips of your deaths, level-ups and elite kills (Moments view)
- WoW Forever: its combat logs are read and the addon installs there too

* Thu Nov 05 2026 Linux WoW Recorder - 1.2.7-1
- The screen-share dialog waits for WoW's window; on KDE Plasma the picked window is remembered
- Drag on the timeline or the casts strip to scrub
- A warning when WoW runs 10 minutes without writing a combat log
- An optional "Combat logging started" message (Discord/Fluxer)
- Settings: a WoW addon page, and Clear old logs
- Full sessions get Highlight, Hide chat and YouTube
- The "WoW started" message waits until WoW is being recorded
- Keep clips deletes a clip's drawings along with it; a kept clip's stay

* Mon Oct 26 2026 Linux WoW Recorder - 1.2.5-1
- An optional WoW addon for combat logs that miss keys (Settings > WoW addon)
- A key whose combat log began late shows no enemy forces instead of wrong ones
- Cut the clips so far waits for WoW to finish writing the combat log

* Mon Oct 26 2026 Linux WoW Recorder - 1.2.4-1
- Cut the clips so far waits for WoW to write the combat log, so a key just started isn't split

* Sun Oct 25 2026 Linux WoW Recorder - 1.2.3-1
- Drawings save themselves beside the clip when you leave them

* Sun Oct 25 2026 Linux WoW Recorder - 1.2.2-1
- Cut the clips so far while WoW runs (tray menu or `cut-now`); recording goes on

* Sun Oct 25 2026 Linux WoW Recorder - 1.2.1-1
- Draw on a paused moment of a clip (D), then copy or save the picture
- Click the video to play or pause; a 2x to 16x speed button
- Says so when the clips folder is missing, and records once it's back

* Sun Oct 25 2026 Linux WoW Recorder - 1.2.0-1
- Casts: a strip under the video shows the spells cast, with a tick for each player in the
  group and one for major cooldowns only; `linux-wow-recorder add-casts` adds them to older
  clips
- Enemy forces at boss kills match the game's bar more often
- Drag the bars in the clips window to resize the player and the list

* Fri Oct 23 2026 Linux WoW Recorder - 1.1.0-1
- A key's boss kills show the enemy forces % at that moment, in the clips window and the
  clip's details

* Wed Oct 21 2026 Linux WoW Recorder - 1.0.0-1
- Highlights: save part of a clip (a boss kill, a wipe) as a clip of its own, from the clips
  window; a new one flashes in the list until you click it
- Space, F, the arrow keys, I and O work after clicking a clip in the list
- One button switches between cards and table, one steps through the result filters
- A bigger or maximized clips window grows the video, not the list
- Closing the clips window while a card's picture is made no longer logs an error

* Tue Oct 20 2026 Linux WoW Recorder - 0.8.6-1
- A .deb for Ubuntu 25.10 and newer and Debian 13
- Installs on plain Fedora: gpu-screen-recorder is recommended, not required (Fedora has only
  the Flatpak)
- Closing the clips window right after switching what's recorded no longer logs an error
- Switching how the app is installed (uv to a package) no longer leaves a recorder service
  that can't start
- A completed key is found even when combat logging started after the key did

* Tue Oct 20 2026 Linux WoW Recorder - 0.8.5-1
- Bug fixes: a pause lasts through a Settings save, Cut now can't clash with the service or
  get stuck, an update waits for work in progress, rate-limited webhook messages are resent

* Mon Oct 19 2026 Linux WoW Recorder - 0.8.4-1
- Switching "What to record" to a window you pick opens the screen-share dialog again
- New installs record at 30 fps

* Thu Oct 15 2026 Linux WoW Recorder - 0.8.3-1
- Nothing starts at login by default: the recorder runs while the app is open; Settings >
  Advanced can start it at every login
- The command-line setup says plainly that it starts the recorder at every login

* Thu Oct 15 2026 Linux WoW Recorder - 0.8.2-1
- Completed keys say Timed or Over time, by the dungeon's time limit; the clips window shows the
  keystone upgrade and the time left or over

* Thu Oct 15 2026 Linux WoW Recorder - 0.8.1-1
- Settings > Clips and storage > Clips window: turn off the Raids and Full sessions views and the
  Hide chat and YouTube buttons

* Thu Oct 15 2026 Linux WoW Recorder - 0.8.0-1
- Cutting clips is much faster
- YouTube button in the clips window: copies a description with chapters, opens the upload page
  and shows the clip to drag onto it
- Hide chat: a copy of a clip with a black box over the chat, made when you ask
- Full screen in the clips window, with the timeline kept; a mute button by the volume

* Wed Oct 14 2026 Linux WoW Recorder - 0.7.0-1
- Several clips at once: Ctrl+click or Shift+click in the clips window, then the trash can
  (or Delete) moves them all to the trash

* Tue Oct 13 2026 Linux WoW Recorder - 0.6.0-1
- After an update, the service and the tray app restart into the new version by themselves:
  the service once WoW is closed and the clips are cut, the tray app once its windows are closed
- A clean uninstall: Settings > Advanced > Uninstall..., or the uninstall command
- While the screen-share dialog waits for a pick, nothing is recorded and the app now says so
  (tray, clips window); closing WoW then no longer waits 30 s
- Record monitor instead: for a session, from the tray or the clips window (Settings: Monitor
  instead)
- Pick another window: forgets the screen-share pick and opens the dialog again (tray, clips
  window)
- The player is black with the app's icon until a clip plays (was an empty grey frame)
- Raids: a clip per boss pull (kills and wipes), in the clips window's new Raids view, and one
  Discord line per raid; Settings > Clips and storage > Raid boss clips (every pull, kills
  only, or none)
- New versions: if you turn it on (setup asks; Settings > About), the tray app asks GitHub once a
  day for the newest version and says when one is out. Nothing about you is sent; installing
  is up to you. "Check now" asks once.

* Mon Oct 12 2026 Linux WoW Recorder - 0.5.0-1
- Sound: "Only WoW's sound" recorded silence; the game's sound is "World of Warcraft" in PipeWire
- A key WoW announces again after a crash stays one run (was split into Abandoned + Completed)
- When WoW's window goes away mid-session, the recording stops and a new one starts when WoW is
  back (it used to record the crashed window's last frame)
- A cut that comes out short (a disk read error) fails and is retried instead of being saved
- Lusts found by their debuff: no more double counts; Harrier's Cry and current drums added
- Clips are cut in the background, so a relaunched WoW is recorded meanwhile
- Pause recording for the rest of a session (tray menu, or the pause/resume commands)
- Clip browser: cards with pictures, a timeline of pulls, deaths and lusts, events by boss, a
  setup checklist; the live preview waits while the window is in the background
- Settings: pages in a sidebar, a three-step first-run setup, a check under each field; saving
  restarts the service only when needed
- Webhooks are sent in the background; clips go to the trash instead of being deleted
- Clip browser: Keystones / Full sessions; full recordings get a details file, can be played
  with their runs on the timeline, and kept forever with Keep; the "No key" filter is gone
- The version is in each window's title; Settings has an About page with the license
- Clip browser: "Also show clips from" other folders on this computer; a moved clip whose .json
  stayed behind keeps its details, even renamed with hyphens; deleting one in a read-only folder
  says why it can't instead of failing
* Sun Oct 11 2026 Linux WoW Recorder - 0.4.1-1
- Clips window: no black bars in the player when no clip is loaded; it says where clips will
  appear instead

* Sun Oct 11 2026 Linux WoW Recorder - 0.4.0-1
- Records "A window or screen you pick" (the screen-share dialog) by default; Settings explains
  it in a popup and a ? button
- "Whole screen" names the monitor it records: the first one gpu-screen-recorder lists, which
  may not be the desktop's main monitor
- Picking a monitor in Settings shows a big red "THIS ONE" on it
- Clips window: "Recording now" shows the newest frame of the recording in progress

* Sun Oct 11 2026 Linux WoW Recorder - 0.3.0-1
- Log files in ~/.local/state/linux-wow-recorder/logs/, kept on this computer and cleaned of
  webhook links, home folder, user and computer names and IP addresses
- Settings: Detailed logging, Make a report file; tray: Open log folder; logs and report commands
- Webhook messages no longer include log lines or folder paths
- Each log starts with the app version, distro, kernel and desktop

* Sun Oct 11 2026 Linux WoW Recorder - 0.2.0-1
- Records only WoW's sound by default; all desktop sound or none are options
- Licensed GPL-3.0-or-later
- Package carries no build machine name or private addresses

* Sun Oct 11 2026 Linux WoW Recorder - 0.1.0-1
- First package
