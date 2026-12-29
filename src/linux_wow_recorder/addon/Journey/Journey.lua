-- Journey, an add-on for WildStar: writes down fights, deaths, places, dungeon events and milestones
-- (levels, quests, achievements) with the real clock time. The game saves them at logout or /reloadui.
-- Lines are "time;kind;text", and other programs read them: keep that the same.
-- Copyright (C) 2026 Visner-org. GPL-3.0-or-later, see LICENSE.
--
-- /journey shows the counts, /journey copy opens a window that copies the notes, /journey mark adds a note by hand.

require "Apollo"
require "GameLib"
pcall(require, "Quest")
pcall(require, "ApolloTimer")

local Journey = {}
Journey.__index = Journey

local VERSION = "0.4.0"   -- toc.xml's
local MAX_LINES = 6000

local function call(obj, method)
	if obj == nil then return nil end
	local ok, value = pcall(function() return obj[method](obj) end)
	if ok then return value end
	return nil
end

-- The name of an enum's value: CodeEnumClass.Stalker's number -> "Stalker".
local function enum(name, value)
	local ok, found = pcall(function()
		for key, number in pairs(GameLib[name]) do
			if number == value then return key end
		end
	end)
	return ok and found or tostring(value)
end

local function clean(value)
	return (tostring(value == nil and "?" or value):gsub("[;%c]", " "))
end

-- A unit's name for a note. Other players' names are never written down.
local function named(unit)
	if call(unit, "GetType") == "Player" and not call(unit, "IsThePlayer") then return "a player" end
	return clean(call(unit, "GetName"))
end

-- The notes as text to paste on a page. Working notes stay out, and so do names of other players that
-- versions before 0.2.3 wrote down.
local function to_text(lines)
	local mine, creatures, out = {}, {}, { "Journey 1" }
	for _, line in ipairs(lines) do
		local kind, text = line:match("^%d+;([%w-]+);(.*)$")
		if kind == "who" then
			mine[text:match("^(.-) |") or ""] = true
		elseif kind == "foe" and not text:find(" type Player ", 1, true) then
			creatures[text:match("^(.-) id %d+ ") or ""] = true
		end
	end
	for _, line in ipairs(lines) do
		local kind, text = line:match("^%d+;([%w-]+);(.*)$")
		local keep = kind and kind ~= "shape" and kind ~= "foe-end"
		if kind == "foe" then
			keep = not text:find(" type Player ", 1, true)
		elseif kind == "death" then
			keep = text:find("%(me%)$")
		elseif kind == "kill" then
			local victim, by = text:match("^(.*) by (.-)$")
			keep = victim and creatures[victim]
			if keep and not mine[by] then line = line:sub(1, #line - #by) .. "?" end
		end
		if keep then out[#out + 1] = line end
	end
	return table.concat(out, "\n") .. "\n", #out - 1
end

-- The copy window, made here so the add-on stays two files. The game only lets its own kind of button
-- (ActionConfirmButton) put text on the clipboard.
local function place(node, l, t, r, b, left, top, right, bottom)
	node.LAnchorPoint, node.TAnchorPoint, node.RAnchorPoint, node.BAnchorPoint = l, t, r, b
	node.LAnchorOffset, node.TAnchorOffset, node.RAnchorOffset, node.BAnchorOffset = left, top, right, bottom
	return node
end
local function button(node)
	node.__XmlNode, node.ButtonType, node.Base, node.Font = "Control", "PushButton", "BK3:btnHolo_Blue_Med", "CRB_Button"
	node.DT_CENTER, node.DT_VCENTER, node.BGColor, node.TextColor = 1, 1, "white", "white"
	-- Placed like the buttons in the game's own error window: any lower, and only their upper half takes clicks.
	node.RelativeToClient, node.NoClip = 0, 1
	node.NormalTextColor, node.PressedTextColor = "UI_BtnTextHoloNormal", "UI_BtnTextHoloPressed"
	node.FlybyTextColor, node.PressedFlybyTextColor = "UI_BtnTextHoloFlyby", "UI_BtnTextHoloPressedFlyby"
	return node
end
local function copy_form()
	return { __XmlNode = "Forms",
		place({ __XmlNode = "Form", Name = "JourneyCopy", Class = "Window", Template = "Holo_Medium", UseTemplateBG = 1,
			Border = 1, Picture = 0, Moveable = 1, Escapable = 1, Overlapped = 1, SwallowMouseClicks = 1, BGColor = "white", TextColor = "white",
			place({ __XmlNode = "Control", Name = "Words", Class = "Window", Font = "CRB_InterfaceMedium", TextColor = "UI_TextHoloBody",
				BGColor = "white", RelativeToClient = 1, IgnoreMouse = 1, DT_WORDBREAK = 1, DT_CENTER = 1, Text = "" }, 0, 0, 1, 1, 20, 24, -20, -90),
			place(button({ Name = "Copy", Class = "ActionConfirmButton", Text = "Copy my notes" }), 0.5, 1, 0.5, 1, -200, -110, 0, -37),
			place(button({ Name = "Close", Class = "Button", Text = "Close",
				{ __XmlNode = "Event", Name = "ButtonSignal", Function = "OnCloseCopy" } }), 0.5, 1, 0.5, 1, 10, -110, 200, -37),
		}, 0.5, 0.5, 0.5, 0.5, -270, -140, 270, 140) }
end

local function say(text)
	text = "Journey: " .. text
	local ok = pcall(function()
		ChatSystemLib.PostOnChannel(ChatSystemLib.ChatChannel_Command, text, "")
	end)
	if not ok then pcall(Print, text) end
end

function Journey:new()
	return setmetatable({ lines = {}, shapes = {}, foes = {}, done = {}, fights = 0, fight = nil }, self)
end

function Journey:Init()
	Apollo.RegisterAddon(self, false, "", {})
end

function Journey:Note(kind, text)
	self.lines[#self.lines + 1] = os.time() .. ";" .. kind .. ";" .. clean(text)
	if #self.lines > MAX_LINES then table.remove(self.lines, 1) end
end

-- What an event hands over, noted once for each event: shows what this server really sends.
function Journey:Shape(event, ...)
	if self.shapes[event] then return end
	self.shapes[event] = true
	local out = {}
	for i = 1, select("#", ...) do
		local arg = select(i, ...)
		if type(arg) == "table" then
			local keys = {}
			for key, value in pairs(arg) do keys[#keys + 1] = tostring(key) .. "=" .. type(value) end
			table.sort(keys)
			out[#out + 1] = "{" .. table.concat(keys, " ") .. "}"
		else
			out[#out + 1] = type(arg) .. ":" .. tostring(arg)
		end
	end
	self:Note("shape", event .. " " .. table.concat(out, ", "))
end

function Journey:OnLoad()
	for event, handler in pairs({
		UnitEnteredCombat = "OnUnitEnteredCombat",
		CombatLogDamage = "OnDamage",
		CombatLogDeath = "OnDeath",
		ChangeWorld = "OnChangeWorld",
		SubZoneChanged = "OnSubZone",
		MatchEntered = "OnMatchEntered",
		MatchExited = "OnMatchExited",
		MatchFinished = "OnMatchFinished",
		PublicEventStart = "OnPublicEventStart",
		PublicEventEnd = "OnPublicEventEnd",
		CharacterCreated = "OnCharacter",
		PlayerLevelChange = "OnLevel",
		UnitLevelChanged = "OnUnitLevel",
		PathLevelUp = "OnPathLevel",
		QuestStateChanged = "OnQuest",
		AchievementGranted = "OnAchievement",
		AchievementUpdated = "OnAchievement",
		ChallengeCompleted = "OnChallenge",
		PlayerTitleChange = "OnTitle",
	}) do
		Apollo.RegisterEventHandler(event, handler, self)
	end
	Apollo.RegisterSlashCommand("journey", "OnSlash", self)
	Apollo.RegisterSlashCommand("fn", "OnSlash", self)   -- the old name
	self:Note("load", VERSION)
	-- After /reloadui the character is there already, or a moment later.
	pcall(function() self.timer = ApolloTimer.Create(1, true, "OnCharacter", self) end)
	self:OnCharacter()
	-- The chat isn't ready to show anything yet.
	pcall(function() self.hello = ApolloTimer.Create(5, false, "OnHello", self) end)
end

function Journey:OnHello()
	say("on. Type /journey to check it.")
end

-- Whose notes these are: the lines after it, up to the next one, are this character's.
function Journey:OnCharacter()
	if self.who then return end
	local ok, me = pcall(GameLib.GetPlayerUnit)
	local name = ok and call(me, "GetName")
	if not name or name == "" then return end
	local realmOk, realm = pcall(GameLib.GetRealmName)
	self.who, self.level = name, call(me, "GetLevel")
	self.about = string.format("%s | %s | %s | %s | level ", clean(name),
		clean(enum("CodeEnumRace", call(me, "GetRaceId"))),
		clean(enum("CodeEnumClass", call(me, "GetClassId"))),
		clean(realmOk and realm or "?"))
	self:Note("who", self.about .. clean(self.level))
	if self.timer then pcall(function() self.timer:Stop() end) end
end

function Journey:Level(level)
	level = tonumber(level)
	if not level or level == self.level then return end
	self.level = level
	self:Note("level", level)
end

function Journey:OnLevel(level, ...)
	self:Shape("PlayerLevelChange", level, ...)
	local ok, me = pcall(GameLib.GetPlayerUnit)
	self:Level(tonumber(level) or (ok and call(me, "GetLevel")))
end

function Journey:OnUnitLevel(unit, level, ...)
	if not call(unit, "IsThePlayer") then return end
	self:Shape("UnitLevelChanged", unit, level, ...)
	self:Level(tonumber(level) or call(unit, "GetLevel"))
end

function Journey:OnPathLevel(level, ...)
	self:Shape("PathLevelUp", level, ...)
	self:Note("path-level", level)
end

-- Once each: the game can say the same thing more than once.
function Journey:Once(kind, text)
	local key = kind .. ";" .. text
	if self.done[key] then return end
	self.done[key] = true
	self:Note(kind, text)
end

function Journey:OnQuest(quest, state, ...)
	self:Shape("QuestStateChanged", quest, state, ...)
	local ok, completed = pcall(function() return Quest.QuestState_Completed end)
	if ok and completed ~= nil and state == completed then
		self:Once("quest", clean(call(quest, "GetTitle")))
	end
end

function Journey:OnAchievement(achievement, ...)
	self:Shape("Achievement", achievement, ...)
	if call(achievement, "IsComplete") then
		self:Once("achievement", clean(call(achievement, "GetName")))
	end
end

-- The game's own message: "Flitterfly Chaser Complete!"
function Journey:OnChallenge(id, message, ...)
	self:Shape("ChallengeCompleted", id, message, ...)
	local name = type(message) == "string" and message:gsub("%s*[Cc]omplete!?%s*$", "") or ""
	self:Note("challenge", name ~= "" and name or "completed")
end

function Journey:OnTitle(...)
	self:Shape("PlayerTitleChange", ...)
	local ok, me = pcall(GameLib.GetPlayerUnit)
	self:Once("title", clean(ok and call(me, "GetTitle")))
end

function Journey:OnUnitEnteredCombat(unit, inCombat)
	self:Shape("UnitEnteredCombat", unit, inCombat)
	if call(unit, "IsThePlayer") then
		if inCombat and not self.fight then
			self.fights = self.fights + 1
			self.fight = { hits = 0, damage = 0 }
			self:Note("start", "fight " .. self.fights)
		elseif not inCombat and self.fight then
			self:Note("end", string.format("fight %d hits %d damage %d",
				self.fights, self.fight.hits, self.fight.damage))
			self.fight = nil
		end
		return
	end
	local id = call(unit, "GetId")
	if id == nil then return end
	if not inCombat then
		if self.foes[id] then
			self:Note("foe-end", self.foes[id] .. (call(unit, "IsDead") and " dead" or " alive"))
		end
		self.foes[id] = nil
	elseif not self.foes[id] and call(unit, "GetType") ~= "Player" then   -- other players nearby fight too
		self.foes[id] = string.format("%s id %s", clean(call(unit, "GetName")), tostring(id))
		self:Note("foe", string.format("%s type %s rank %s level %s health %s", self.foes[id],
			clean(call(unit, "GetType")), clean(call(unit, "GetRank")),
			clean(call(unit, "GetLevel")), clean(call(unit, "GetMaxHealth"))))
	end
end

function Journey:OnDamage(args)
	self:Shape("CombatLogDamage", args)
	if type(args) ~= "table" then return end
	if self.fight then
		self.fight.hits = self.fight.hits + 1
		self.fight.damage = self.fight.damage + (tonumber(args.nDamageAmount) or 0)
	end
	if args.bTargetKilled then
		self:Note("kill", named(args.unitTarget) .. " by " .. named(args.unitCaster))
	end
end

function Journey:OnDeath(args)
	self:Shape("CombatLogDeath", args)
	local unit = type(args) == "table" and (args.unitCaster or args.unitTarget) or nil
	self:Note("death", named(unit) .. (call(unit, "IsThePlayer") and " (me)" or ""))
end

function Journey:OnChangeWorld(...)
	self:Shape("ChangeWorld", ...)
	-- A fight never carries over a loading screen.
	if self.fight then self:Note("end", "fight " .. self.fights .. " left the world") end
	self.fight, self.foes = nil, {}
	self:Note("world", "changed")
end

function Journey:OnSubZone(id, name)
	self:Shape("SubZoneChanged", id, name)
	self:Note("zone", clean(id) .. " " .. clean(name))
end

function Journey:OnMatchEntered(...) self:Shape("MatchEntered", ...) self:Note("match", "entered") end
function Journey:OnMatchExited(...) self:Shape("MatchExited", ...) self:Note("match", "exited") end
function Journey:OnMatchFinished(...) self:Shape("MatchFinished", ...) self:Note("match", "finished") end

function Journey:OnPublicEventStart(event, ...)
	self:Shape("PublicEventStart", event, ...)
	self:Note("event-start", call(event, "GetName"))
end

function Journey:OnPublicEventEnd(event, reason, ...)
	self:Shape("PublicEventEnd", event, reason, ...)
	self:Note("event-end", clean(call(event, "GetName")) .. " reason " .. clean(reason))
end

function Journey:OnSlash(_, args)
	if (args or ""):lower():match("^%s*mark") then
		self:Note("mark", "by hand")
		say("marked.")
	elseif (args or ""):lower():match("^%s*copy") then
		self:OpenCopy()
	else
		say(string.format("%d fights this session, %d notes. They save at logout or /reloadui. /journey copy copies them.",
			self.fights, #self.lines))
	end
end

function Journey:OpenCopy()
	self:OnCloseCopy()
	local text, count = to_text(self.lines)
	local ok = pcall(function()
		self.copyWindow = Apollo.LoadForm(XmlDoc.CreateFromTable(copy_form()), "JourneyCopy", nil, self)
		self.copyWindow:FindChild("Words"):SetText(string.format(
			"%d notes. Press the button, then paste them on your Journey page.", count))
		self.copyWindow:FindChild("Copy"):SetActionData(GameLib.CodeEnumConfirmButtonType.CopyToClipboard, text)
		self.copyWindow:Show(true)
	end)
	if not ok then
		self:OnCloseCopy()
		say("couldn't open the copy window. Your notes still save at logout or /reloadui.")
	end
end

function Journey:OnCloseCopy()
	local window = self.copyWindow
	self.copyWindow = nil
	if window then pcall(function() window:Destroy() end) end
end

function Journey:OnSave(level)
	if level ~= GameLib.CodeEnumAddonSaveLevel.Account then return nil end
	-- Again at each save: the oldest lines go once there are MAX_LINES.
	if self.about then self:Note("who", self.about .. clean(self.level)) end
	self:Note("save", self.level or "?")   -- when this stretch of play ended
	return { version = 1, saved = os.time(), lines = self.lines }
end

function Journey:OnRestore(level, data)
	if level ~= GameLib.CodeEnumAddonSaveLevel.Account or type(data) ~= "table"
		or type(data.lines) ~= "table" then return end
	local all = {}
	for _, line in ipairs(data.lines) do all[#all + 1] = line end
	for _, line in ipairs(self.lines) do all[#all + 1] = line end
	while #all > MAX_LINES do table.remove(all, 1) end
	self.lines = all
end

Journey:new():Init()
