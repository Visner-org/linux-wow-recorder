-- Linux WoW Recorder cuts its clips from the combat log, so this turns logging on wherever a
-- clip can come from: dungeons and raids. Other addons start it on zone changes only, and miss
-- a key when the dungeon becomes Mythic+ without one (zoned in before it had a difficulty).
-- So it checks again when the keystone slot opens, when the key starts, when the difficulty
-- changes, at a boss pull and after each loading screen. It never turns logging off.
--
-- It also notes what the combat log doesn't have, for the recorder's moment clips: when the
-- character levels up, and which NPCs are elite or rare (by NPC ID, seen on nameplates and
-- targets out in the world). Duels, achievements, special quests, new mounts, legendary loot and
-- the moments you save with a key (Options > Keybindings > AddOns, or /saveclip) are notes. WoW
-- saves these at logout or /reload; the recorder reads them once WoW is closed.

local KEEP_SECONDS = 30 * 24 * 3600   -- level-ups older than this are dropped
local ELITE = { elite = true, rareelite = true, rare = true, worldboss = true }

local function LogOn()
    local _, instanceType = GetInstanceInfo()
    if instanceType ~= "party" and instanceType ~= "raid" then
        return
    end
    if GetCVar("advancedCombatLogging") ~= "1" then
        SetCVar("advancedCombatLogging", "1")   -- the recorder reads mob health and positions
    end
    if not LoggingCombat() then
        LoggingCombat(true)
    end
end

local function Secret(value)
    return issecretvalue ~= nil and issecretvalue(value)
end

local function NoteUnit(unit)
    local db = LinuxWoWRecorderDB
    if not db or IsInInstance() or not UnitExists(unit) or UnitIsPlayer(unit) then
        return
    end
    local class = UnitClassification(unit)
    local guid = UnitGUID(unit)
    if Secret(class) or Secret(guid) or not ELITE[class] or not guid then
        return
    end
    local kind, _, _, _, _, npc = strsplit("-", guid)
    npc = tonumber(npc)
    if (kind == "Creature" or kind == "Vehicle") and npc then
        db.elites[npc] = class
    end
end

-- A note is "time;kind;start;text": start is when it began (a duel), else the same time.
local function Note(kind, text, start)
    local db = LinuxWoWRecorderDB
    if not db or not db.notes then
        return
    end
    text = Secret(text) and "" or tostring(text or "")
    text = text:gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|[Tt].-|[Tt]", ""):gsub("|r", "")
    text = text:gsub('[%c"\\|;]', ""):sub(1, 80)
    local now = time()
    table.insert(db.notes, table.concat({ now, kind, start or now, text }, ";"))
end

BINDING_NAME_LINUXWOWRECORDER_MARK = "Linux WoW Recorder: save this moment"
function LinuxWoWRecorder_Mark()
    Note("mark", "Saved moment")
    print("Linux WoW Recorder: moment saved.")
end
SLASH_LINUXWOWRECORDER1 = "/saveclip"
SlashCmdList.LINUXWOWRECORDER = LinuxWoWRecorder_Mark

-- Matches a chat message against one of the game's own formats ("%1$s has defeated %2$s in a
-- duel"), in any language. Returns its parts, in the format's order of numbers.
local function Match(message, format)
    if type(format) ~= "string" then
        return
    end
    local order = {}
    local pattern = format:gsub("[%^%$%(%)%.%[%]%*%+%-%?%%]", "%%%0")
    pattern = pattern:gsub("%%%%(%d?)%%?%$?([sd])", function(n, what)
        table.insert(order, tonumber(n) or #order + 1)
        return what == "d" and "(%d+)" or "(.+)"
    end)
    local found = { message:match("^" .. pattern .. "$") }
    if #found == 0 then
        return
    end
    local parts = {}
    for i, n in ipairs(order) do
        parts[n] = found[i]
    end
    return parts[1] or true, parts[2]
end

local duelStart

local function SystemMessage(message)
    if Secret(message) or type(message) ~= "string" then
        return
    end
    if Match(message, DUEL_COUNTDOWN) then
        if not duelStart or time() - duelStart > 10 then
            duelStart = time()
        end
        return
    end
    local winner, loser = Match(message, DUEL_WINNER_KNOCKOUT)
    if not winner then
        winner, loser = Match(message, DUEL_WINNER_RETREAT)
    end
    if not winner or not loser then
        return
    end
    -- Duels nearby are announced too: only the player's own.
    local me = UnitName("player")
    winner, loser = strsplit("-", winner), strsplit("-", loser)
    if winner == me then
        Note("duel", "Duel won against " .. loser, duelStart)
    elseif loser == me then
        Note("duel", "Duel lost to " .. winner, duelStart)
    else
        return
    end
    duelStart = nil
end

local function QuestTurnedIn(id)
    local info, kinds = C_QuestInfoSystem, Enum and Enum.QuestClassification
    if not kinds or not info or not info.GetQuestClassification then
        return
    end
    local kind = info.GetQuestClassification(id)
    if kind ~= nil and (kind == kinds.Important or kind == kinds.Legendary) then
        local title = C_QuestLog.GetTitleForQuestID and C_QuestLog.GetTitleForQuestID(id)
        Note("quest", title and "Quest: " .. title or "Quest done")
    end
end

local function Loot(message)
    if Secret(message) or type(message) ~= "string" then
        return
    end
    local item = Match(message, LOOT_ITEM_SELF) or Match(message, LOOT_ITEM_PUSHED_SELF)
    local quality = item and C_Item and C_Item.GetItemQualityByID and C_Item.GetItemQualityByID(item)
    -- Epics are everywhere in Retail; elsewhere one is an event. 5 is legendary, 6 artifact.
    local least = WOW_PROJECT_ID == WOW_PROJECT_MAINLINE and 5 or 4
    if quality and quality >= least and quality <= 6 then
        Note("loot", "Loot: " .. (item:match("%[(.-)%]") or "item"))
    end
end

-- What makes a note, by event. Not every client has every event.
local NOTED = {
    CHAT_MSG_SYSTEM = SystemMessage,
    CHAT_MSG_LOOT = Loot,
    QUEST_TURNED_IN = QuestTurnedIn,
    ACHIEVEMENT_EARNED = function(id, alreadyEarned)
        local _, name, _, _, _, _, _, _, _, _, _, guild = GetAchievementInfo(id)
        if not alreadyEarned and not guild then
            Note("achievement", "Achievement: " .. (name or ""))
        end
    end,
    NEW_MOUNT_ADDED = function(id)
        local name = C_MountJournal and C_MountJournal.GetMountInfoByID(id)
        Note("mount", "New mount: " .. (name or ""))
    end,
}

local function Load()
    LinuxWoWRecorderDB = LinuxWoWRecorderDB or {}
    local db = LinuxWoWRecorderDB
    db.elites = db.elites or {}
    local levels, now = {}, time()
    for _, entry in ipairs(db.levels or {}) do   -- "time:level"
        local t = tonumber((strsplit(":", entry)))
        if t and now - t < KEEP_SECONDS then
            table.insert(levels, entry)
        end
    end
    db.levels = levels
    local notes = {}
    for _, entry in ipairs(db.notes or {}) do
        local t = tonumber((strsplit(";", entry)))
        if t and now - t < KEEP_SECONDS then
            table.insert(notes, entry)
        end
    end
    db.notes = notes
end

local frame = CreateFrame("Frame")
frame:SetScript("OnEvent", function(_, event, arg1, arg2)
    if NOTED[event] then
        NOTED[event](arg1, arg2)
    elseif event == "ADDON_LOADED" then
        if arg1 == "LinuxWoWRecorder" then
            Load()
        end
    elseif event == "PLAYER_LEVEL_UP" then
        if LinuxWoWRecorderDB then
            table.insert(LinuxWoWRecorderDB.levels, time() .. ":" .. tostring(arg1))
        end
    elseif event == "NAME_PLATE_UNIT_ADDED" then
        NoteUnit(arg1)
    elseif event == "PLAYER_TARGET_CHANGED" then
        NoteUnit("target")
    elseif event == "UPDATE_MOUSEOVER_UNIT" then
        NoteUnit("mouseover")
    else
        LogOn()
        if event == "PLAYER_ENTERING_WORLD" then
            C_Timer.After(3, LogOn)   -- the instance's type can come a moment after the loading screen
        end
    end
end)
for _, event in ipairs({
    "PLAYER_ENTERING_WORLD",
    "ZONE_CHANGED_NEW_AREA",
    "PLAYER_DIFFICULTY_CHANGED",
    "CHALLENGE_MODE_KEYSTONE_RECEPTABLE_OPEN",   -- Blizzard's spelling
    "CHALLENGE_MODE_START",
    "ENCOUNTER_START",
    "ADDON_LOADED",
    "PLAYER_LEVEL_UP",
    "NAME_PLATE_UNIT_ADDED",
    "PLAYER_TARGET_CHANGED",
    "UPDATE_MOUSEOVER_UNIT",
}) do
    frame:RegisterEvent(event)
end
for event in pairs(NOTED) do
    pcall(frame.RegisterEvent, frame, event)
end
