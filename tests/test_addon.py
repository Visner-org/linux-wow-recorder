import shutil
import subprocess

import pytest

from linux_wow_recorder import addon


def wow(tmp_path):
    """A WoW folder: <tmp>/_retail_ with its Logs and WTF."""
    game = tmp_path / "_retail_"
    (game / "Logs").mkdir(parents=True)
    (game / "WTF").mkdir()
    return game / "Logs"


def test_the_addon_ships_with_the_app():
    assert (addon.SOURCE / f"{addon.NAME}.toc").is_file()
    assert (addon.SOURCE / f"{addon.NAME}.lua").is_file()
    assert addon.version(addon.SOURCE)


def test_install_into_the_wow_folder_of_the_combat_logs(tmp_path):
    logs = wow(tmp_path)
    assert addon.status(logs) == addon.MISSING
    assert addon.install(logs) is None
    installed = tmp_path / "_retail_" / "Interface" / "AddOns" / addon.NAME
    assert (installed / f"{addon.NAME}.lua").read_bytes() == \
        (addon.SOURCE / f"{addon.NAME}.lua").read_bytes()
    assert addon.status(logs) == addon.INSTALLED


def test_not_a_wow_folder(tmp_path):
    (tmp_path / "Logs").mkdir()
    assert addon.status(tmp_path / "Logs") == addon.NO_WOW
    assert addon.status(None) == addon.NO_WOW
    assert addon.install(tmp_path / "Logs")   # says why
    assert not (tmp_path / "Interface").exists()


def test_an_older_installed_copy_is_updated_and_a_missing_one_left_alone(tmp_path):
    logs = wow(tmp_path)
    addon.refresh(logs)
    assert addon.status(logs) == addon.MISSING   # the user installs it, not the service
    addon.install(logs)
    toc = tmp_path / "_retail_" / "Interface" / "AddOns" / addon.NAME / f"{addon.NAME}.toc"
    toc.write_text(toc.read_text().replace(f"## Version: {addon.version(addon.SOURCE)}",
                                           "## Version: 0"))
    assert addon.status(logs) == addon.OLD
    addon.refresh(logs)
    assert addon.status(logs) == addon.INSTALLED


def test_remove(tmp_path):
    logs = wow(tmp_path)
    assert addon.remove(logs) is None
    addon.install(logs)
    gone = addon.remove(logs)
    assert gone and not gone.exists() and gone.parent.is_dir()   # AddOns itself stays


def test_installed_into_every_wow_client_beside_the_combat_logs(tmp_path):
    logs = wow(tmp_path)
    (tmp_path / "_forever_" / "WTF").mkdir(parents=True)
    assert addon.install(logs) is None
    for client in ("_retail_", "_forever_"):
        assert addon.version(tmp_path / client / "Interface" / "AddOns" / addon.NAME)
    assert addon.remove(logs)
    assert not (tmp_path / "_forever_" / "Interface" / "AddOns" / addon.NAME).exists()


def test_a_new_client_gets_the_addon_once_it_was_chosen(tmp_path):
    logs = wow(tmp_path)
    addon.install(logs)
    (tmp_path / "_forever_" / "WTF").mkdir(parents=True)   # WoW Forever installed later
    addon.refresh(logs)
    assert addon.version(tmp_path / "_forever_" / "Interface" / "AddOns" / addon.NAME)


def test_reads_level_ups_and_elites_from_wows_saved_variables(tmp_path):
    logs = wow(tmp_path)
    (tmp_path / "_forever_" / "WTF").mkdir(parents=True)
    for client, text in (
        ("_retail_", 'LinuxWoWRecorderDB = {\n["elites"] = {\n[3068] = "elite",\n'
                     '[5785] = "rareelite",\n},\n["levels"] = {\n"1762468288:12", -- [1]\n},\n}\n'),
        ("_forever_", 'LinuxWoWRecorderDB = {\n["levels"] = {\n"1762469000:13", -- [1]\n},\n'
                      '["elites"] = {\n},\n}\n'),
    ):
        saved = tmp_path / client / "WTF" / "Account" / "ACCOUNT" / "SavedVariables"
        saved.mkdir(parents=True)
        (saved / f"{addon.NAME}.lua").write_text(text)
    levels, elites, notes = addon.read_saved(logs)
    assert levels == [(1762468288.0, 12), (1762469000.0, 13)]
    assert elites == {3068: "elite", 5785: "rareelite"}
    assert notes == []
    assert addon.read_saved(None) == ([], {}, [])


# Enough of WoW for the addon to load; then a duel, a duel nearby, loot, a mount, achievements,
# quests and the key, and WoW's saved variables as it would write them.
WOW_LUA = r"""
now = 1000
function time() return now end
function GetInstanceInfo() return "", "none" end
function IsInInstance() return false end
function UnitName() return "Me" end
function strsplit(sep, text)
    local at = text:find(sep, 1, true)
    if at then return text:sub(1, at - 1), text:sub(at + 1) end
    return text
end
function issecretvalue(v) return v == "SECRET" end
C_Timer = { After = function(_, f) f() end }
SlashCmdList = {}
DUEL_COUNTDOWN = "Duel starting: %d"
DUEL_WINNER_KNOCKOUT = "%1$s has defeated %2$s in a duel"
DUEL_WINNER_RETREAT = "%2$s has fled from %1$s in a duel"
LOOT_ITEM_SELF = "You receive loot: %s."
LOOT_ITEM_PUSHED_SELF = "You receive item: %s."
WOW_PROJECT_ID, WOW_PROJECT_MAINLINE = 1, 1
C_Item = { GetItemQualityByID = function(link) return link:find("Epic") and 4 or 5 end }
Enum = { QuestClassification = { Important = 0, Legendary = 1, Normal = 7 } }
C_QuestInfoSystem = { GetQuestClassification = function(id) return id end }
C_QuestLog = { GetTitleForQuestID = function() return 'The "End"' end }
C_MountJournal = { GetMountInfoByID = function() return "Invincible" end }
function GetAchievementInfo(id)
    return id, "Feat; no\\1", 10, true, 1, 1, 1, "", 0, 0, "", id == 2
end
local handler
function CreateFrame()
    return { SetScript = function(_, _, f) handler = f end,
             RegisterEvent = function(_, e) if e == "NEW_MOUNT_ADDED" then error("unknown") end end }
end
LinuxWoWRecorderDB = { notes = { "5;mark;5;kept" } }
dofile(arg[1])
local function fire(event, ...) handler(nil, event, ...) end
fire("ADDON_LOADED", "LinuxWoWRecorder")
now = 2000; fire("CHAT_MSG_SYSTEM", "Duel starting: 3")
now = 2001; fire("CHAT_MSG_SYSTEM", "Duel starting: 2")
now = 2030; fire("CHAT_MSG_SYSTEM", "Bob has defeated Ann in a duel")
now = 2040; fire("CHAT_MSG_SYSTEM", "Rogue-Realm has fled from Me in a duel")
now = 2100; fire("CHAT_MSG_SYSTEM", "Mage has defeated Me in a duel")
fire("CHAT_MSG_SYSTEM", "SECRET"); fire("CHAT_MSG_SYSTEM", "Bob has come online.")
now = 2200; fire("CHAT_MSG_LOOT", "You receive loot: |cffff8000|Hitem:1|h[Thunderfury]|h|r.")
fire("CHAT_MSG_LOOT", "You receive loot: |cffa335ee|Hitem:2|h[Epic Hat]|h|r.")
fire("CHAT_MSG_LOOT", "Bob receives loot: [Thunderfury].")
now = 2300; fire("QUEST_TURNED_IN", 1); fire("QUEST_TURNED_IN", 7)
now = 2400; fire("NEW_MOUNT_ADDED", 1)
now = 2500; fire("ACHIEVEMENT_EARNED", 1, false); fire("ACHIEVEMENT_EARNED", 1, true)
fire("ACHIEVEMENT_EARNED", 2, false)
now = 2600; LinuxWoWRecorder_Mark()
print("LinuxWoWRecorderDB = {")
print('["notes"] = {')
for _, n in ipairs(LinuxWoWRecorderDB.notes) do print(string.format("%q,", n)) end
print("},")
print("}")
"""


@pytest.mark.skipif(not shutil.which("luajit"), reason="needs luajit")
def test_the_addon_notes_duels_loot_and_the_key(tmp_path):
    script = tmp_path / "wow.lua"
    script.write_text(WOW_LUA)
    out = subprocess.run(["luajit", str(script), str(addon.SOURCE / f"{addon.NAME}.lua")],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    logs = wow(tmp_path)
    saved = tmp_path / "_retail_" / "WTF" / "Account" / "ACCOUNT" / "SavedVariables"
    saved.mkdir(parents=True)
    (saved / f"{addon.NAME}.lua").write_text(out.stdout.partition("moment saved.\n")[2])
    notes = addon.read_saved(logs)[2]
    assert [(n.time, n.kind, n.start, n.what) for n in notes] == [
        (5, "mark", 5, "kept"),
        (2040, "duel", 2000, "Duel won against Rogue"),
        (2100, "duel", 2100, "Duel lost to Mage"),
        (2200, "loot", 2200, "Loot: Thunderfury"),
        (2300, "quest", 2300, "Quest: The End"),
        (2400, "mount", 2400, "New mount: Invincible"),
        (2500, "achievement", 2500, "Achievement: Feat no1"),
        (2600, "mark", 2600, "Saved moment")]
