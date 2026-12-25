from linux_wow_recorder.combatlog import (Cast, Death, Dispel, EnemyCast, Hit, Run, add_death_hits,
                                          count_special_mobs, drop_despawns, find_runs, hits_before,
                                          last_event_time, log_header, log_notes, parse_log_time,
                                          read_casts, read_hits, read_log_events, run_in_progress)

T0 = 1_800_000_000.0


def zone(t, inst, name, diff):
    return (T0 + t, "ZONE_CHANGE", [str(inst), name, str(diff)])


def key_start(t, inst, name, level):
    return (T0 + t, "CHALLENGE_MODE_START", [name, str(inst), "375", str(level), "[10", "9]"])


def key_end(t, inst, level, ms, success=None):
    """success defaults to whether there's a time, so key_end(t, inst, 0, 0) is all zeros."""
    success = bool(ms) if success is None else success
    return (T0 + t, "CHALLENGE_MODE_END", [str(inst), "1" if success else "0", str(level), str(ms)])


def boss(t):
    return (T0 + t, "ENCOUNTER_START", ["2397", "Boss", "8", "5", "2290"])


def test_completed_key():
    runs = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 8),
        key_start(10, 2290, "Mists of Tirna Scithe", 12),
        boss(100),
        key_end(1700, 2290, 12, 1_650_000),
        zone(1800, 0, "Ardenweald", 0),
    ])
    assert len(runs) == 1
    run = runs[0]
    assert (run.name, run.label) == ("Mists of Tirna Scithe", "+12 Completed")
    assert run.start == T0 + 10 and run.end == T0 + 1700
    assert run.length == "27m30s"   # the in-game timer, not the wall-clock time


def test_a_run_in_progress_is_one_not_ended_yet_with_the_player_inside():
    key = [zone(0, 2290, "Mists of Tirna Scithe", 8), key_start(10, 2290, "Mists of Tirna Scithe", 12)]
    assert run_in_progress(key)
    assert not run_in_progress(key + [key_end(1700, 2290, 12, 1_650_000)])
    mythic = [zone(0, 2290, "Mists of Tirna Scithe", 23)]   # in before the key, at Mythic 0
    assert run_in_progress(mythic)
    assert not run_in_progress(mythic + key[1:] + [key_end(1700, 2290, 12, 1_650_000)])
    assert not run_in_progress(key + [zone(900, 0, "Ardenweald", 0)])   # left: abandoned
    assert not run_in_progress([zone(0, 2552, "Liberation of Undermine", 15)])
    pull = (T0 + 60, "ENCOUNTER_START", ["3009", "Vexie", "15", "20", "2552"])
    assert run_in_progress([zone(0, 2552, "Liberation of Undermine", 15), pull])
    assert not run_in_progress([])


def test_abandoned_key_ends_when_leaving():
    runs = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 8),
        key_start(10, 2290, "Mists of Tirna Scithe", 10),
        zone(900, 0, "Ardenweald", 0),
        key_end(1000, 2290, 0, 0),   # reset: all zeros
    ])
    assert [(r.label, r.end) for r in runs] == [("+10 Abandoned", T0 + 900)]


def test_key_end_success_field_decides_completed():
    # success=0 with the level and a time filled in: abandoned, whatever those say.
    runs = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 8),
        key_start(10, 2290, "Mists of Tirna Scithe", 10),
        zone(900, 0, "Ardenweald", 0),
        key_end(1000, 2290, 10, 600_000, success=False),
    ])
    assert [(r.label, r.end, r.timer) for r in runs] == [("+10 Abandoned", T0 + 900, None)]

    # success=1: completed, with the in-game time.
    [run] = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 8),
        key_start(10, 2290, "Mists of Tirna Scithe", 2),
        key_end(1000, 2290, 2, 950_000, success=True),
    ])
    assert (run.label, run.timer) == ("+2 Completed", 950.0)


def test_a_key_resumed_after_a_crash_is_one_run():
    # Seen in a real log: WoW crashed mid-key and, back in, announced the same key again with
    # no END before it. A reset starts with an all-zeros END instead (test above).
    [run] = find_runs([
        zone(0, 1762, "Kings' Rest", 23),
        key_end(30, 1762, 0, 0),                      # the keystone going in
        key_start(31, 1762, "Kings' Rest", 10),
        (T0 + 150, "ENCOUNTER_START", ["2139", "The Golden Serpent", "8", "5", "1762"]),
        (T0 + 250, "ENCOUNTER_END", ["2139", "The Golden Serpent", "8", "5", "1", "99850"]),
        aura(600, 80353, caster="Mage-Realm-US"),
        aura(600, 80354),
        # The crash: the log stops; WoW's back 90 s later and says it all again.
        zone(902, 1762, "UNKNOWN AREA", 8),
        key_start(903, 1762, "Kings' Rest", 10),
        aura(904, 80354),                             # the debuff put back on: not a new lust
        (T0 + 1000, "ENCOUNTER_START", ["2143", "King Dazar", "8", "5", "1762"]),
        (T0 + 1100, "ENCOUNTER_END", ["2143", "King Dazar", "8", "5", "1", "99824"]),
        key_end(1400, 1762, 10, 1_442_631),
    ])
    assert (run.label, run.start, run.end, run.length) == ("+10 Timed", T0 + 31, T0 + 1400, "24m02s")
    assert [e.name for e in run.encounters] == ["The Golden Serpent", "King Dazar"]
    assert [(l.name, l.time - T0) for l in run.lusts] == [("Time Warp", 600)]


def test_a_key_whose_start_isnt_logged_is_timed_from_its_end():
    # Seen in a real log: an addon turned logging on 1m42s into the key, so the log opens inside
    # the dungeon (difficulty 8) with no START. The END's in-game time says when it began.
    [run] = find_runs([
        zone(0, 2825, "Den of Nalorakk", 8),
        died(200, "Creature-0-1-2825-1-241808-0000A", "Territorial Matriarch"),   # 8
        (T0 + 300, "ENCOUNTER_START", ["3203", "Nalorakk", "8", "5", "2825"]),
        (T0 + 400, "ENCOUNTER_END", ["3203", "Nalorakk", "8", "5", "1", "99850"]),
        key_end(1442, 2825, 12, 1_543_915),
        zone(1532, 0, "Silvermoon City", 0),
    ])
    assert (run.name, run.label, run.length) == ("Den of Nalorakk", "+12 Timed", "25m43s")
    assert run.start == T0 + 1442 - 1543.915 and run.end == T0 + 1442
    assert run.time_limit == 1920 and run.level == 12
    assert [e.name for e in run.encounters] == ["Nalorakk"]
    # Kills before the log began aren't in it: forces would be too low, so there are none.
    assert run.challenge == 586 and [e.forces for e in run.encounters] == [None]
    assert run.log_late == 102


def test_a_key_logged_from_its_start_keeps_its_forces_without_the_start_line():
    # The addon turns logging on as the key starts: the START line itself is missed, but nothing
    # died before the log began. The timer starts 10 s later; two deaths add 30 s to its time.
    [run] = find_runs([
        zone(0, 2825, "Den of Nalorakk", 8),
        died(200, "Creature-0-1-2825-1-241808-0000A", "Territorial Matriarch"),   # 8
        died(250, "Player-1-0A", "Me-Realm-US"),
        died(260, "Player-1-0B", "You-Realm-US"),
        (T0 + 300, "ENCOUNTER_START", ["3203", "Nalorakk", "8", "5", "2825"]),
        (T0 + 400, "ENCOUNTER_END", ["3203", "Nalorakk", "8", "5", "1", "99850"]),
        key_end(1500, 2825, 12, 1_520_000),
    ])
    assert run.log_late is None and [e.forces for e in run.encounters] == [1.1]


def test_a_keystone_dungeon_without_an_end_or_with_a_reset_gives_nothing():
    # Back inside a finished key (to loot or talk), or a key reset: no run to time.
    assert find_runs([
        zone(0, 2825, "Den of Nalorakk", 8),
        boss(60),
        zone(900, 0, "Silvermoon City", 0),
    ]) == []
    assert find_runs([
        zone(0, 2825, "Den of Nalorakk", 8),
        key_end(600, 2825, 0, 0),
    ]) == []


def test_a_started_key_replaces_the_unconfirmed_one():
    [run] = find_runs([
        zone(0, 2825, "Den of Nalorakk", 8),
        key_end(30, 2825, 0, 0),                     # the keystone going in
        key_start(31, 2825, "Den of Nalorakk", 10),
        key_end(1500, 2825, 10, 1_460_000),
    ])
    assert (run.label, run.start) == ("+10 Timed", T0 + 31)


def test_heroic_dungeon_with_a_boss():
    runs = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 2),
        boss(60),
        zone(1200, 0, "Ardenweald", 0),
        zone(2000, 1, "Orgrimmar", 0),   # more than 10 minutes later: the visit is over
    ])
    assert [(r.label, r.start, r.end) for r in runs] == [("Heroic", T0, T0 + 1200)]


def test_dungeon_entered_at_difficulty_0_then_set():
    # WoW often enters at difficulty 0 and sets the real one in a second ZONE_CHANGE (10-30 Ruby
    # Life Pools, 10-31 Temple of Sethraliss had no clip)
    runs = find_runs([
        zone(0, 2521, "Ruby Life Pools", 0),
        zone(3, 2521, "Ruby Life Pools", 23),
        boss(60),
        zone(700, 0, "Thaldraszus", 0),
        zone(1400, 1, "Valdrakken", 0),
    ])
    assert [(r.label, r.start, r.end) for r in runs] == [("Mythic", T0 + 3, T0 + 700)]


def test_back_in_on_another_difficulty_is_a_new_visit():
    # 11-01: Normal for a moment, out, reset, back in on Mythic; the bosses were on Mythic
    runs = find_runs([
        zone(0, 2825, "Zul'Aman", 0),
        zone(1, 2825, "Den of Nalorakk", 1),
        zone(34, 0, "Zul'Aman", 0),
        zone(46, 2825, "Den of Nalorakk", 23),
        boss(330),
        zone(1200, 0, "Silvermoon City", 0),
        zone(2000, 1, "Orgrimmar", 0),
    ])
    assert [(r.label, r.start) for r in runs] == [("Mythic", T0 + 46)]


def test_same_instance_again_is_still_ignored():
    # a sub-zone or reload in the same instance and difficulty doesn't start the visit over
    runs = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 2),
        boss(60),
        zone(300, 2290, "Mists of Tirna Scithe", 2),
        zone(1200, 0, "Ardenweald", 0),
        zone(2000, 1, "Orgrimmar", 0),
    ])
    assert [(r.label, r.start) for r in runs] == [("Heroic", T0)]


def test_dungeon_without_a_boss_is_dropped():
    runs = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 1),
        zone(1200, 0, "Ardenweald", 0),
        zone(2000, 1, "Orgrimmar", 0),
    ])
    assert runs == []


def test_short_runs_are_dropped():
    events = [zone(0, 2290, "Mists of Tirna Scithe", 2), boss(30), zone(120, 0, "Ardenweald", 0)]
    assert find_runs(events, min_run_minutes=5) == []
    assert len(find_runs(events, min_run_minutes=1)) == 1


def test_parse_log_time():
    assert parse_log_time("10/8/2026 19:03:12.345-7") == 1791511392.345
    assert parse_log_time("not a time") is None
    assert parse_log_time("10/8/2026 19:03:12.345-99") is None   # no such time zone: a bad line


def test_read_log_events(tmp_path):
    log = tmp_path / "WoWCombatLog-100826_190000.txt"
    log.write_text(
        '10/8/2026 19:03:12.345-7  COMBAT_LOG_VERSION,22,ADVANCED_LOG_ENABLED,1\n'
        '10/8/2026 19:03:13.000-7  ZONE_CHANGE,2290,"Mists of Tirna Scithe, Hard",8\n'
        '10/8/2026 19:03:14.000-7  SPELL_DAMAGE,Player-1,"Someone",0x511\n'
    )
    events = list(read_log_events([log]))
    assert events == [(1791511393.0, "ZONE_CHANGE", ["2290", "Mists of Tirna Scithe, Hard", "8"])]


def boss_end(t, name, killed):
    return (T0 + t, "ENCOUNTER_END", ["2397", name, "8", "5", "1" if killed else "0", "90000"])


def died(t, guid, name, feign=False):
    return (T0 + t, "UNIT_DIED", ["0000000000000000", "nil", "0x80000000", "0x80000000",
                                  guid, name, "0x511", "0x0", "1" if feign else "0"])


def test_bosses_and_deaths_of_a_key():
    runs = find_runs([
        died(-50, "Player-1-AAA", "Early-Realm-US"),   # before the key: not counted
        zone(0, 2290, "Mists of Tirna Scithe", 8),
        key_start(10, 2290, "Mists of Tirna Scithe", 12),
        (T0 + 100, "ENCOUNTER_START", ["2397", "Ingra Maloch", "8", "5", "2290"]),
        died(130, "Player-1-BBB", "Tank-Realm-US"),
        died(140, "Creature-0-1-2-3", "Some Add"),     # not a player
        died(150, "Player-1-CCC", "Hunter-Realm-US", feign=True),   # Feign Death
        boss_end(160, "Ingra Maloch", killed=False),
        (T0 + 200, "ENCOUNTER_START", ["2397", "Ingra Maloch", "8", "5", "2290"]),
        boss_end(280, "Ingra Maloch", killed=True),
        key_end(1700, 2290, 12, 1_650_000),
    ])
    [run] = runs
    assert run.level == 12 and run.result == "completed"
    assert [(e.start - T0, e.end - T0, e.killed) for e in run.encounters] == [
        (100, 160, False), (200, 280, True)]
    assert [(d.name, d.time - T0) for d in run.deaths] == [("Tank-Realm-US", 130)]


def test_dungeon_without_a_key_keeps_its_bosses():
    runs = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 2),
        boss(60),
        boss_end(120, "Boss", killed=True),
        zone(1200, 0, "Ardenweald", 0),
        zone(2000, 1, "Orgrimmar", 0),
    ])
    [run] = runs
    assert run.result == "heroic" and run.level is None
    assert [(e.name, e.killed) for e in run.encounters] == [("Boss", True)]


def test_encounter_end_matches_its_start_by_id():
    [run] = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 2),
        (T0 + 60, "ENCOUNTER_START", ["2397", "Ingra Maloch", "2", "5", "2290"]),
        (T0 + 70, "ENCOUNTER_START", ["2400", "Mistcaller", "2", "5", "2290"]),
        (T0 + 90, "ENCOUNTER_END", ["2397", "Ingra Maloch (renamed)", "2", "5", "1", "30000"]),
        (T0 + 95, "ENCOUNTER_END", ["9999", "Mistcaller", "2", "5", "1", "25000"]),   # not its ID
        zone(1200, 0, "Ardenweald", 0),
    ])
    assert [(e.encounter_id, e.end and e.end - T0, e.killed) for e in run.encounters] == [
        (2397, 90, True), (2400, None, False)]


def aura(t, spell, caster="Shammy-Realm-US", dest="Player-1-AAA"):
    return (T0 + t, "SPELL_AURA_APPLIED", ["Player-1-CCC", caster, "0x511", "0x0", dest,
                                           "Someone-Realm-US", "0x511", "0x0", str(spell),
                                           "Spell", "8", "BUFF"])


def test_lusts():
    runs = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 8),
        key_start(10, 2290, "Mists of Tirna Scithe", 12),
        # Bloodlust: the buff and Sated on each of the five players count once.
        *[aura(100, 2825, dest=f"Player-1-{i}") for i in range(5)],
        *[aura(100, 57724, dest=f"Player-1-{i}") for i in range(5)],
        aura(105, 2825, dest="Pet-0-1"),          # not a player
        # Sated applied again to one player before it ran out: a refresh, not a lust.
        aura(400, 57724, dest="Player-1-3"),
        # Drums later: only the Exhaustion debuff, no caster.
        aura(900, 57723),
        key_end(1700, 2290, 12, 1_650_000),
    ])
    [run] = runs
    assert [(l.name, l.time - T0, l.caster) for l in run.lusts] == [
        ("Bloodlust", 100, "Shammy-Realm-US"), ("Drums", 900, None)]


def test_harriers_cry_and_drums_name_their_caster():
    [run] = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 8),
        key_start(10, 2290, "Mists of Tirna Scithe", 10),
        aura(100, 466904, caster="Hunter-Realm-US"),
        aura(100.1, 264689, dest="Player-1-AAA"),   # its debuff, Fatigued
        aura(800, 1243972, caster="Drummer-Realm-US", dest="Player-1-BBB"),
        aura(800.1, 57723, dest="Player-1-BBB"),    # Exhaustion
        key_end(1700, 2290, 10, 1_650_000),
    ])
    assert [(l.name, l.caster) for l in run.lusts] == [("Harrier's Cry", "Hunter-Realm-US"),
                                                      ("Drums", "Drummer-Realm-US")]


def aura_removed(t, spell, dest="Player-1-AAA"):
    t, _, f = aura(t, spell, dest=dest)
    return (t, "SPELL_AURA_REMOVED", f)


def test_lust_buffs_without_a_debuff_are_not_lusts():
    [run] = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 8),
        key_start(10, 2290, "Mists of Tirna Scithe", 10),
        aura(50, 390386, caster="Evoker-Realm-US"),   # a talent's self-buff: no debuff
        aura(500, 390386, caster="Evoker-Realm-US"),  # the real one, with Exhaustion
        aura(500, 390435),
        aura(533, 390386, caster="Evoker-Realm-US"),  # extended: the buff again, no debuff
        key_end(1700, 2290, 10, 1_650_000),
    ])
    assert [(l.name, l.time - T0) for l in run.lusts] == [("Fury of the Aspects", 500)]


def test_a_lust_after_the_debuff_was_taken_off_counts():
    # The game takes the debuffs off after a boss wipe; a lust 4 minutes later is a new one.
    [run] = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 8),
        key_start(10, 2290, "Mists of Tirna Scithe", 10),
        aura(100, 80353, caster="Mage-Realm-US"),
        aura(100, 80354),
        aura_removed(150, 80354),
        aura(340, 1243972, caster="Drummer-Realm-US"),
        aura(340, 57723),
        aura(400, 57724),        # Sated on a player still exhausted: not possible, so a refresh
        key_end(1700, 2290, 10, 1_650_000),
    ])
    assert [(l.name, l.time - T0) for l in run.lusts] == [("Time Warp", 100), ("Drums", 340)]


def test_a_buff_names_only_the_lust_whose_debuff_it_leaves():
    [run] = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 8),
        key_start(10, 2290, "Mists of Tirna Scithe", 10),
        aura(95, 390386, caster="Evoker-Realm-US"),   # a self-buff just before drums
        aura(100, 57723),                             # Exhaustion: drums, not Fury
        key_end(1700, 2290, 10, 1_650_000),
    ])
    assert [(l.name, l.caster) for l in run.lusts] == [("Drums", None)]


def test_read_log_events_keeps_only_lust_auras(tmp_path):
    log = tmp_path / "WoWCombatLog-100826_190000.txt"
    log.write_text(
        '10/8/2026 19:03:13.000-7  SPELL_AURA_APPLIED,Player-1-C,"Shammy",0x511,0x0,Player-1-A,'
        '"Someone",0x511,0x0,2825,"Bloodlust",8,BUFF\n'
        '10/8/2026 19:03:14.000-7  SPELL_AURA_APPLIED,Player-1-C,"Shammy",0x511,0x0,Player-1-A,'
        '"Someone",0x511,0x0,974,"Earth Shield",8,BUFF\n'
    )
    assert [f[8] for _, _, f in read_log_events([log])] == ["2825"]


def test_parse_log_time_without_a_year():
    import datetime
    now = datetime.datetime(2027, 1, 5, 12, 0).timestamp()
    # December's log read in January belongs to last year.
    assert parse_log_time("12/30 19:03:12.000", now=now) == datetime.datetime(2026, 12, 30, 19, 3, 12).timestamp()
    assert parse_log_time("1/4 19:03:12.000", now=now) == datetime.datetime(2027, 1, 4, 19, 3, 12).timestamp()
    assert parse_log_time("10/8/2026 19:03:12.000+5.5") == datetime.datetime(
        2026, 10, 8, 13, 33, 12, tzinfo=datetime.UTC).timestamp()
    assert parse_log_time("2/30/2026 19:03:12.000") is None


# ── Raids: a run per boss pull ──

def raid_boss(t, name="Vexie", diff=17, encounter=3009, inst=2769):
    return (T0 + t, "ENCOUNTER_START", [str(encounter), name, str(diff), "25", str(inst)])


def raid_boss_end(t, killed, name="Vexie", diff=17, encounter=3009):
    return (T0 + t, "ENCOUNTER_END", [str(encounter), name, str(diff), "25",
                                      "1" if killed else "0", "120000"])


def test_raid_pulls_are_runs():
    runs = find_runs([
        zone(0, 2769, "Liberation of Undermine", 17),
        raid_boss(100),
        died(150, "Player-1-AAA", "Tank-Realm-US"),
        raid_boss_end(250, killed=False),
        raid_boss(400),
        aura(410, 2825, dest="Player-1-AAA"), aura(410, 57724, dest="Player-1-AAA"),
        raid_boss_end(700, killed=True),
        raid_boss(900, "Cauldron of Carnage", encounter=3010),
        raid_boss_end(910, False, "Cauldron of Carnage", encounter=3010),   # reset at once
        zone(1200, 0, "Undermine", 0),
    ])
    wipe, kill = runs
    assert (wipe.name, wipe.raid, wipe.label, wipe.result, wipe.pull) == (
        "Vexie", "Liberation of Undermine", "LFR Wipe", "wipe", 1)
    assert wipe.start == T0 + 100 and wipe.end == T0 + 250 and wipe.length == "2m30s"
    assert [d.name for d in wipe.deaths] == ["Tank-Realm-US"]
    assert [(e.name, e.killed) for e in wipe.encounters] == [("Vexie", False)]
    assert (kill.label, kill.pull, kill.difficulty) == ("LFR Kill", 2, "LFR")
    assert [lust.name for lust in kill.lusts] == ["Bloodlust"] and not kill.deaths
    assert kill.encounters[0].killed and kill.is_raid and not kill.level


def test_raid_kills_only_or_none():
    events = [zone(0, 2769, "Liberation of Undermine", 15),
              raid_boss(100, diff=15), raid_boss_end(250, False, diff=15),
              raid_boss(300, diff=15), raid_boss_end(310, True, diff=15)]   # a short kill counts
    assert [r.label for r in find_runs(events)] == ["Heroic Wipe", "Heroic Kill"]
    assert [r.label for r in find_runs(events, raids="kills")] == ["Heroic Kill"]
    assert find_runs(events, raids="off") == []


def test_a_raid_pull_without_an_end():
    runs = find_runs([
        zone(0, 2769, "Liberation of Undermine", 16),
        raid_boss(100, diff=16),
        zone(200, 0, "Undermine", 0),        # disconnected or hearthed mid-pull
        zone(300, 2769, "Liberation of Undermine", 16),
        raid_boss(400, diff=16),
        raid_boss(600, diff=16),             # crashed: no END before the next pull
        raid_boss_end(700, True, diff=16),
    ])
    assert [(r.result, r.pull, r.end - T0) for r in runs] == [
        ("wipe", 1, 200), ("wipe", 2, 600), ("kill", 3, 700)]


def test_a_log_started_inside_a_raid():
    runs = find_runs([raid_boss(100, diff=14), raid_boss_end(400, True, diff=14)])
    assert [(r.raid, r.label) for r in runs] == [("Raid", "Normal Kill")]


def test_dungeon_bosses_arent_raid_pulls():
    runs = find_runs([
        zone(0, 2290, "Mists of Tirna Scithe", 2),
        boss(100),
        (T0 + 200, "ENCOUNTER_END", ["2397", "Boss", "2", "5", "1", "99000"]),
        zone(500, 0, "Ardenweald", 0),
    ])
    assert [(r.label, r.is_raid) for r in runs] == [("Heroic", False)]


def test_a_completed_key_is_timed_or_over_time_by_its_dungeons_limit():
    def run(ms, name="Murder Row"):   # 34 minutes
        return find_runs([
            zone(0, 2290, name, 8),
            (T0 + 10, "CHALLENGE_MODE_START", [name, "2290", "587", "12", "[10", "9]"]),
            boss(100),
            key_end(2200, 2290, 12, ms),
        ])[0]
    timed = run(1_600_000)
    assert (timed.label, timed.result, timed.time_limit) == ("+12 Timed", "completed", 2040)
    over = run(2_046_000)   # 34m06s: by 6 seconds, as on 10-14
    assert (over.label, over.result) == ("+12 Over time", "completed")
    # A dungeon not in the table (a new season's, before an update): "Completed" as before.
    unknown = find_runs([zone(0, 2290, "New Dungeon", 8), key_start(10, 2290, "New Dungeon", 12),
                         boss(100), key_end(1700, 2290, 12, 1_600_000)])[0]
    assert (unknown.label, unknown.time_limit) == ("+12 Completed", None)


def test_enemy_forces_at_each_boss_kill():
    def mob(t, npc, spawn):
        return died(t, f"Creature-0-1-2290-1-{npc}-{spawn}", "Mob")
    runs = find_runs([
        zone(0, 2290, "Altar of Fangs", 8),
        mob(5, 261573, "A"),                           # before the key: not counted
        (T0 + 10, "CHALLENGE_MODE_START", ["Altar of Fangs", "2290", "588", "12", "[10", "9]"]),
        mob(50, 261573, "B"), mob(51, 261573, "B"),     # 30, and the same mob again: once
        mob(52, 261554, "C"),                           # 25
        mob(53, 1, "D"),                                # worth nothing
        died(54, "Player-1-AAA", "Tank-Realm-US"),
        (T0 + 100, "ENCOUNTER_START", ["2397", "Rav'i", "8", "5", "2290"]),
        boss_end(130, "Rav'i", killed=False),          # a wipe: no forces
        (T0 + 200, "ENCOUNTER_START", ["2397", "Rav'i", "8", "5", "2290"]),
        boss_end(230, "Rav'i", killed=True),
        key_end(1700, 2290, 12, 1_600_000),
    ])
    [run] = runs
    assert [e.forces for e in run.encounters] == [None, 6.73]   # 55 of 817
    # A dungeon not in the table: none.
    other = find_runs([zone(0, 2290, "New Dungeon", 8), key_start(10, 2290, "New Dungeon", 12),
                       mob(50, 261573, "B"), boss(100), boss_end(130, "Boss", killed=True),
                       key_end(1700, 2290, 12, 1_600_000)])[0]
    assert [e.forces for e in other.encounters] == [None]


def test_despawned_mobs_dont_count(tmp_path):
    # Two Ascendant Serpents (30 each) die; one was fought, the other only has its UNIT_DIED.
    log = tmp_path / "WoWCombatLog-100826_190000.txt"
    fought, gone = "Creature-0-1-2290-1-261573-0000A", "Creature-0-1-2290-1-261573-0000B"
    log.write_text("".join(f"10/8/2026 19:{m}-7  {line}\n" for m, line in [
        ("00:00.000", 'ZONE_CHANGE,2290,"Altar of Fangs",8'),
        ("00:10.000", 'CHALLENGE_MODE_START,"Altar of Fangs",2290,588,12,[10,9]'),
        ("01:00.000", f'SPELL_DAMAGE,Player-1-AAA,"Tank",0x511,0x0,{fought},"Ascendant Serpent"'),
        ("01:01.000", f'UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,{fought},'
                      '"Ascendant Serpent",0xa48,0x80000000,0'),
        ("01:02.000", f'UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,{gone},'
                      '"Ascendant Serpent",0xa48,0x80000000,0'),
        ("02:00.000", 'ENCOUNTER_START,2397,"Rav\'i",8,5,2290'),
        ("02:30.000", 'ENCOUNTER_END,2397,"Rav\'i",8,5,1,30000'),
        ("30:00.000", "CHALLENGE_MODE_END,2290,1,12,1600000"),
    ]))
    [run] = find_runs(read_log_events([log]))
    assert [e.forces for e in run.encounters] == [7.34]   # both: 60 of 817
    drop_despawns([run], [log])
    assert [e.forces for e in run.encounters] == [3.67]   # the fought one: 30
    assert [g for _, g, _ in run.kills] == [fought]


def test_mobs_the_deaths_get_wrong(tmp_path):
    # Temple of Sethraliss: a Static Anomaly that took a killing blow but logs no death, one
    # that didn't, and two Imbued Stormcallers: one of the 12-forces spawns before Galvazzt
    # (its killing blow comes before its death line), and a 7.
    log = tmp_path / "WoWCombatLog-100826_190000.txt"
    anomaly, hurt = "Creature-0-1-1877-1-134691-0000A", "Creature-0-1-1877-1-134691-0000B"
    far, near = "Creature-0-1-1877-1-134599-0000C", "Creature-0-1-1877-1-134599-0000D"

    def hit(guid, name, health, x, y, overkill=-1):
        return (f'SPELL_DAMAGE,Player-1-AAA,"Tank",0x511,0x0,{guid},"{name}",0xa48,0x0,'
                f'1,"Hit",0x1,{guid},0000000000000000,{health},7161107,0,0,1470,0,0,0,1,0,0,0,'
                f'{x},{y},1038,0.07,90,1000,1000,{overkill},1,0,0,0,nil,nil,nil,ST')

    def died(guid, name):
        return f'UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,{guid},"{name}",0xa48,0x0,0'
    log.write_text("".join(f"10/8/2026 19:{m}-7  {line}\n" for m, line in [
        ("00:00.000", 'ZONE_CHANGE,1877,"Temple of Sethraliss",8'),
        ("00:10.000", 'CHALLENGE_MODE_START,"Temple of Sethraliss",1877,250,12,[10,9]'),
        ("01:00.000", hit(anomaly, "Static Anomaly", 2000, 3700, 3390)),
        ("01:01.000", hit(anomaly, "Static Anomaly", 1, 3700, 3390, overkill=999)),
        ("01:01.500", hit(anomaly, "Static Anomaly", 1, 3700, 3390, overkill=500)),
        ("01:02.000", hit(hurt, "Static Anomaly", 5000, 3700, 3390)),
        ("01:03.000", hit(far, "Imbued Stormcaller", 0, 3678, 3353)),
        ("01:03.100", died(far, "Imbued Stormcaller")),
        ("01:04.000", hit(near, "Imbued Stormcaller", 1, 3700, 3392, overkill=200)),
        ("01:14.000", died(near, "Imbued Stormcaller")),
        ("02:00.000", 'ENCOUNTER_START,2127,"Galvazzt",8,5,1877'),
        ("02:30.000", 'ENCOUNTER_END,2127,"Galvazzt",8,5,1,30000'),
        ("30:00.000", "CHALLENGE_MODE_END,1877,1,12,1600000"),
    ]))
    [run] = find_runs(read_log_events([log]))
    assert [e.forces for e in run.encounters] == [2.04]   # the two deaths: 14 of 687
    count_special_mobs([run], [log])
    assert [e.forces for e in run.encounters] == [3.49]   # 5 + 7 + 12: 24 of 687
    assert [(g, w) for _, g, w in run.kills] == [(anomaly, 5), (far, 7), (near, 12)]
    count_special_mobs([run], [log])   # once only
    assert [e.forces for e in run.encounters] == [3.49]


def test_a_party_kill_with_no_death_counts():
    def kill(t, guid):
        return (T0 + t, "PARTY_KILL", ["Player-1-AAA", "Dps-Realm-US", "0x512", "0x0",
                                       guid, "Mob", "0xa48", "0x0", "0"])
    hydra, serpent = "Creature-0-1-2290-1-261573-0000A", "Creature-0-1-2290-1-261573-0000B"
    [run] = find_runs([
        zone(0, 2290, "Altar of Fangs", 8),
        (T0 + 10, "CHALLENGE_MODE_START", ["Altar of Fangs", "2290", "588", "12", "[10", "9]"]),
        kill(50, hydra),                                  # only a PARTY_KILL: 30
        kill(51, serpent), died(51, serpent, "Mob"),      # both lines: 30, once
        (T0 + 100, "ENCOUNTER_START", ["2397", "Rav'i", "8", "5", "2290"]),
        boss_end(130, "Rav'i", killed=True),
        key_end(1700, 2290, 12, 1_600_000),
    ])
    assert [e.forces for e in run.encounters] == [7.34]   # 60 of 817


def cast_line(at, event, spell, name, guid="Player-1-ME", who="Me-Realm-US", flags="0x511"):
    return (f'10/8/2026 19:03:{at:06.3f}-7  {event},{guid},"{who}",{flags},0x0,Creature-0-1-2-3-4-5,'
            f'"Mob",0xa48,0x0,{spell},"{name}",0x4,Player-1-ME,0000000000000000,100,100\n')


def test_read_casts_keeps_the_groups(tmp_path):
    log = tmp_path / "WoWCombatLog-100826_190000.txt"
    t = parse_log_time("10/8/2026 19:03:00.000-7")
    log.write_text(
        cast_line(1, "SPELL_CAST_START", 11366, "Pyroblast")
        + cast_line(4.5, "SPELL_CAST_SUCCESS", 11366, "Pyroblast")     # a hard cast
        + cast_line(5, "SPELL_CAST_SUCCESS", 108853, "Fire Blast")     # an instant
        + cast_line(6, "SPELL_CAST_START", 133, "Fireball")            # interrupted: no SUCCESS
        + cast_line(7, "SPELL_CAST_SUCCESS", 2825, "Bloodlust", "Player-1-SH", "Shammy-Realm-US",
                    "0x512")                                           # a party member's
        + cast_line(7.5, "SPELL_CAST_SUCCESS", 2825, "Bloodlust", "Player-1-X", "Stranger-Realm-US",
                    "0x548")                                           # someone nearby
        + cast_line(8, "SPELL_CAST_SUCCESS", 17253, "Bite", "Pet-0-1-2-3-4-5", "Wolf", "0x1111")
        + cast_line(20, "SPELL_CAST_SUCCESS", 133, "Fireball")         # the START was long ago
    )
    assert read_casts([log]) == [
        Cast(t + 4.5, 11366, "Pyroblast", "Me-Realm-US", 3.5, mine=True),
        Cast(t + 5, 108853, "Fire Blast", "Me-Realm-US", mine=True),
        Cast(t + 7, 2825, "Bloodlust", "Shammy-Realm-US"),
        Cast(t + 20, 133, "Fireball", "Me-Realm-US", mine=True),
    ]
    # WoW is still writing the last line: it ends after the spell's ID, with no name yet
    with log.open("a") as f:
        f.write(cast_line(21, "SPELL_CAST_SUCCESS", 133, "Fireball").partition(',"Fireball"')[0])
    assert len(read_casts([log])) == 4


def mob_line(at, event, spell, name, guid="Creature-0-1-2-3-100-A", who="Caster", flags="0xa48"):
    return cast_line(at, event, spell, name, guid, who, flags)


def kick_line(at, kicked, kicked_name, mob="Creature-0-1-2-3-100-A", who="Caster",
              kicker="Player-1-ME", kicker_name="Me-Realm-US", flags="0xa48"):
    return (f'10/8/2026 19:03:{at:06.3f}-7  SPELL_INTERRUPT,{kicker},"{kicker_name}",0x511,0x0,'
            f'{mob},"{who}",{flags},0x0,47528,"Mind Freeze",0x10,{kicked},"{kicked_name}",4\n')


def test_read_casts_keeps_the_enemies(tmp_path):
    log = tmp_path / "WoWCombatLog-100826_190000.txt"
    t = parse_log_time("10/8/2026 19:03:00.000-7")
    other = "Creature-0-1-2-3-100-B"
    log.write_text(
        mob_line(1, "SPELL_CAST_START", 1, "Earth Bolt")
        + mob_line(3, "SPELL_CAST_SUCCESS", 1, "Earth Bolt")            # went off: cast 2 s
        + mob_line(4, "SPELL_CAST_SUCCESS", 2, "Fel Missiles")          # a channel: no START
        + mob_line(5, "SPELL_CAST_START", 1, "Earth Bolt")
        + kick_line(6.5, 1, "Earth Bolt")                               # kicked 1.5 s in
        + mob_line(7, "SPELL_CAST_START", 3, "Healing Breeze", other, "Tender", "0x10a48")
        + mob_line(9, "SPELL_CAST_START", 1, "Earth Bolt", other, "Tender", "0x10a48")  # stopped
        + kick_line(10, 4, "Lightning Bolt", "Vehicle-0-1-2-3-200-C", "Boss",
                    "Pet-0-1-2-3-4-5", "Felhunter")                     # START not in the log
        + mob_line(11, "SPELL_CAST_SUCCESS", 205231, "Eye Beam", "Creature-0-1-2-3-103673-D",
                   "Darkglare", "0x2148")                               # an outsider's pet
        + mob_line(12, "SPELL_CAST_SUCCESS", 5, "Bite", "Creature-0-1-2-3-300-E", "Wolf",
                   "0xa18")                                             # not hostile
        + kick_line(13, 6, "Chaos Bolt", "Player-1-PVP", "Enemy-Realm-US", flags="0x548")
        + mob_line(14, "SPELL_CAST_START", 7, "Summon", "Creature-0-1-2-3-400-F", "Totem",
                   "0x2248")                                            # a mob's summon
        + mob_line(50, "SPELL_CAST_SUCCESS", 7, "Summon", "Creature-0-1-2-3-400-F", "Totem",
                   "0x2248")                                            # far too late
        + mob_line(52, "SPELL_CAST_SUCCESS", 8, "Mending Void", "Creature-0-1-2-3-500-G", "Minder")
        + kick_line(53.5, 8, "Mending Void", "Creature-0-1-2-3-500-G", "Minder")   # a channel
    )
    assert read_casts([log]) == [
        EnemyCast(t + 1, 1, "Earth Bolt", "Caster", 2.0),
        EnemyCast(t + 4, 2, "Fel Missiles", "Caster"),
        EnemyCast(t + 5, 1, "Earth Bolt", "Caster", 1.5, "kicked", "Me-Realm-US"),
        EnemyCast(t + 7, 3, "Healing Breeze", "Tender", result="stopped"),
        EnemyCast(t + 9, 1, "Earth Bolt", "Tender", result="stopped"),
        EnemyCast(t + 10, 4, "Lightning Bolt", "Boss", result="kicked", kicker="Felhunter"),
        EnemyCast(t + 14, 7, "Summon", "Totem", result="stopped"),
        EnemyCast(t + 50, 7, "Summon", "Totem"),
        EnemyCast(t + 52, 8, "Mending Void", "Minder", 1.5, "kicked", "Me-Realm-US"),
    ]


def test_last_event_time_is_the_newest_whole_line(tmp_path):
    log = tmp_path / "WoWCombatLog-102626_120415.txt"
    assert last_event_time([]) is None
    log.write_text("10/26/2026 12:04:15.240+0  ZONE_CHANGE,2813,\"Murder Row\",8\n")
    assert last_event_time([log]) == parse_log_time("10/26/2026 12:04:15.240+0")
    filler = "10/26/2026 12:05:00.000+0  SPELL_DAMAGE," + "x" * 200 + "\n"
    with log.open("a") as f:
        f.write(filler * 400)                                     # past the 64 KB read
        f.write("10/26/2026 12:06:00.000+0  SPELL_DAMAGE,x\n")
        f.write("10/26/2026 12:07:00.000+0  SPELL_DA")            # still being written
    assert last_event_time([log]) == parse_log_time("10/26/2026 12:06:00.000+0")


# ── Moments ──

from linux_wow_recorder.combatlog import (KEY_DONE, elite_kills, find_moments,  # noqa: E402
                                          log_dirs, my_deaths)


def unit_died(t, guid, flags, unconscious="0"):
    return (T0 + t, "UNIT_DIED", ["0000000000000000", "nil", "0x80000000", "0x80000000", guid,
                                  "Name-Realm-US", flags, "0x0", unconscious])


def test_only_the_loggers_own_deaths_are_moments():
    events = [unit_died(10, "Player-1-A", "0x511"), unit_died(20, "Player-1-B", "0x512"),
              unit_died(30, "Player-1-A", "0x511", "1"),   # Feign Death
              unit_died(40, "Creature-0-1-1-1-2958-00006E70C1", "0xa48")]
    assert my_deaths(events) == [T0 + 10]


def test_moments_close_together_are_one_clip_and_none_inside_a_run():
    events = [zone(0, 1, "Mulgore", 0), unit_died(100, "Player-1-A", "0x511"),
              zone(500, 2290, "Mists of Tirna Scithe", 8), unit_died(600, "Player-1-A", "0x511"),
              zone(900, 1, "Mulgore", 0), unit_died(2000, "Player-1-A", "0x511")]
    levels = [(T0 + 130, 12)]
    elites = [(T0 + 2010, "Bristleback Chief", "elite", T0 + 1960),   # a 50 s fight
              (T0 + 700, "Ingra Maloch", "elite", T0 + 690)]   # in a dungeon: every mob there is elite
    runs = find_moments(events, ["death", "level", "rare", "normal_elite"], levels, elites,
                        runs=[(T0 + 500, T0 + 900)])
    assert [(r.name, r.label, r.start - T0, r.end - T0) for r in runs] == [
        ("Death + Level 12", "Mulgore", 100, 130),
        ("Death + Elite: Bristleback Chief", "Mulgore", 1960, 2010)]
    assert all(r.is_moment and r.result == "moment" for r in runs)
    assert find_moments(events, ["level"], levels) [0].name == "Level 12"
    assert find_moments(events, [], levels, elites) == []


def test_an_elite_counts_only_when_the_group_hurt_it(tmp_path):
    log = tmp_path / "WoWCombatLog-110626_162246.txt"
    chief, other = "Creature-0-1-1-1-3068-0000000001", "Creature-0-1-1-1-3068-0000000002"
    wolf = "Creature-0-1-1-1-2958-0000000003"
    log.write_text(
        f'11/6/2026 16:30:00.000-8  SWING_DAMAGE,Player-1-A,"Me-Realm-US",0x511,0x0,{chief},'
        f'"Bristleback Chief",0x10a48,0x0,10,0,-1\n'
        f'11/6/2026 16:30:05.000-8  UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,{chief},'
        f'"Bristleback Chief",0x10a48,0x0,0\n'
        f'11/6/2026 16:31:00.000-8  SWING_DAMAGE,Player-1-X,"Them-Realm-US",0x548,0x0,{other},'
        f'"Bristleback Chief",0x10a48,0x0,10,0,-1\n'
        f'11/6/2026 16:31:05.000-8  UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,{other},'
        f'"Bristleback Chief",0x10a48,0x0,0\n'
        f'11/6/2026 16:32:05.000-8  UNIT_DIED,0000000000000000,nil,0x80000000,0x80000000,{wolf},'
        f'"Prairie Wolf",0x10a48,0x0,0\n')
    [(t, name, kind, began)] = elite_kills([log], {3068: "elite"})
    assert (name, kind) == ("Bristleback Chief", "elite") and t - began == 5   # the fight began at its first hit
    assert elite_kills([log], {}) == []


def test_logs_of_the_other_wow_clients_are_read_too(tmp_path):
    retail, forever = tmp_path / "_retail_" / "Logs", tmp_path / "_forever_" / "Logs"
    retail.mkdir(parents=True)
    forever.mkdir(parents=True)
    assert log_dirs(retail) == [retail, forever]
    assert log_dirs(tmp_path) == [tmp_path]   # not a WoW client's Logs folder


def test_a_completed_keys_end_is_spotted_in_raw_log_text():
    assert KEY_DONE.search(b"11/6/2026 16:30:00.000-8  CHALLENGE_MODE_END,2290,1,12,1650000\n")
    assert not KEY_DONE.search(b"11/6/2026 16:30:00.000-8  CHALLENGE_MODE_END,2290,0,0,0\n")


def test_a_string_of_kills_names_a_few_and_counts_the_rest():
    elites = [(T0 + 100 + 40 * i, f"Mob {i}", "elite", T0 + 95 + 40 * i) for i in range(6)]
    [m] = find_moments([], ["normal_elite"], elites=elites)
    assert m.name == "Elite: Mob 0 + Elite: Mob 1 + Elite: Mob 2 + 3 more"
    assert len(m.moments) == 6                          # the clip's details still have them all
    [m] = find_moments([], ["normal_elite"], elites=elites[:4])
    assert m.name.count(" + ") == 3 and "more" not in m.name   # four fit: no "1 more"


def test_a_garbled_guid_is_no_npc():
    from linux_wow_recorder import forces
    assert forces.npc_id("Creature-0-3767-2290-17123-164567-00004A2F1D") == 164567
    assert forces.npc_id("Creature-0-3767-2290-17123-16x-00") is None


def test_a_cast_begun_and_never_finished_is_listed_as_stopped(tmp_path):
    log = tmp_path / "WoWCombatLog-100826_190000.txt"
    t = parse_log_time("10/8/2026 19:03:00.000-7")
    log.write_text(
        cast_line(1, "SPELL_CAST_START", 133, "Fireball")
        + cast_line(2, "SPELL_CAST_SUCCESS", 108853, "Fire Blast")     # an instant mid-cast
        + cast_line(3, "SPELL_CAST_SUCCESS", 133, "Fireball")          # went off: cast 2 s
        + cast_line(4, "SPELL_CAST_START", 133, "Fireball")            # moved: never went off
        + cast_line(6, "SPELL_CAST_START", 11366, "Pyroblast")         # nor did this, by the end
        + cast_line(7, "SPELL_CAST_START", 6478, "Opening")            # a door: never "goes off"
        + cast_line(30, "SPELL_CAST_SUCCESS", 108853, "Fire Blast")
    )
    assert read_casts([log]) == [
        Cast(t + 2, 108853, "Fire Blast", "Me-Realm-US", mine=True),
        Cast(t + 3, 133, "Fireball", "Me-Realm-US", 2.0, mine=True),
        Cast(t + 4, 133, "Fireball", "Me-Realm-US", mine=True, result="stopped"),
        Cast(t + 30, 108853, "Fire Blast", "Me-Realm-US", mine=True),
    ]


def test_read_casts_keeps_the_groups_dispels(tmp_path):
    log = tmp_path / "WoWCombatLog-100826_190000.txt"
    t = parse_log_time("10/8/2026 19:03:00.000-7")

    def dispel(at, event, who, flags, target):
        return (f'10/8/2026 19:03:{at:06.3f}-7  {event},Player-1-H,"{who}",{flags},0x0,'
                f'Player-1-T,"{target}",0x512,0x0,77130,"Purify Spirit",0x8,1294569,'
                f'"Paralyzing Shots",8,DEBUFF\n')
    log.write_text(dispel(1, "SPELL_DISPEL", "Healer-Realm-US", "0x512", "Tank-Realm-US")
                   + dispel(2, "SPELL_STOLEN", "Me-Realm-US", "0x511", "Mage Mob")
                   + dispel(3, "SPELL_DISPEL", "Stranger-Realm-US", "0x548", "Tank-Realm-US"))
    assert read_casts([log]) == [
        Dispel(t + 1, "Healer-Realm-US", 1294569, "Paralyzing Shots", "Tank-Realm-US"),
        Dispel(t + 2, "Me-Realm-US", 1294569, "Paralyzing Shots", "Mage Mob"),
    ]


# The unit's 19 advanced-logging fields, between a damage line's spell and its amounts.
INFO = "Player-1-T,0000000000000000,100,200,1,2,3,4,0,5,6,7,1.0,2.0,2588,3.1,700"


def hit_line(at, spell, amount, overkill=-1, mob="Venom Leech", name="Tank-Realm-US", flags="0x512",
             event="SPELL_DAMAGE", info=INFO + ","):
    what = "" if event == "SWING_DAMAGE" else f'{spell},"Spell {spell}",0x8,'
    end = "" if event == "SWING_DAMAGE" else ",ST"
    return (f'10/8/2026 19:03:{at:06.3f}-7  {event},Creature-0-1-2-3-100-A,"{mob}",0xa48,0x0,'
            f'Player-1-T,"{name}",{flags},0x0,{what}{info}{amount},{amount + 5},{overkill},8,0,0,0,nil,nil,nil{end}\n')


def test_the_hits_before_a_death(tmp_path):
    log = tmp_path / "WoWCombatLog-100826_190000.txt"
    t = parse_log_time("10/8/2026 19:03:00.000-7")
    fall = ('10/8/2026 19:03:40.000-7  ENVIRONMENTAL_DAMAGE,0000000000000000,nil,0x80000000,0x80000000,'
            f'Player-1-M,"Me-Realm-US",0x511,0x0,{INFO},Falling,900,900,0,1,0,0,0,nil,nil,nil\n')
    log.write_text(
        hit_line(1, 1, 100)                                        # long before: not kept
        + "".join(hit_line(20 + i, 2, 200 + i) for i in range(6))  # six in the last 10 s
        + hit_line(26, 3, 5000, overkill=1200, event="SPELL_PERIODIC_DAMAGE")   # the killing one
        + hit_line(26.2, 0, 50, event="SWING_DAMAGE")              # logged after it, before the death
        + hit_line(26.1, 4, 70, name="Healer-Realm-US")            # someone else
        + hit_line(26.1, 4, 70, name="Stranger-Realm-US", flags="0x548")   # not in the group
        + hit_line(27, 5, 10, info="")                             # without advanced logging
        + fall
    )
    hits = read_hits([log])
    assert len(hits) == 12 and hits[-1] == Hit(t + 40, "Me-Realm-US", "", "Falling", 900, mine=True)
    assert [h.spell for h in hits if h.amount == 10] == ["Spell 5"]   # read from the line's end
    last = hits_before(hits, t + 26.3, "Tank-Realm-US")
    assert [(h.spell, h.amount, h.killing) for h in last] == [
        ("Spell 2", 203, False), ("Spell 2", 204, False), ("Spell 2", 205, False),
        ("Spell 3", 5000, True), ("Melee", 50, False)]
    assert last[3].source == "Venom Leech" and not hits[7].killing   # copies: the read ones stay
    # Without overkill anywhere, the last hit is the one; the logger is found without a name
    assert [(h.spell, h.killing) for h in hits_before(hits, t + 40.01)] == [("Falling", True)]
    assert hits_before(hits, t + 100, "Tank-Realm-US") == []
    # Reading only around the deaths gives the same hits for them
    near = read_hits([log], [t + 26.3])
    assert hits_before(near, t + 26.3, "Tank-Realm-US") == last and len(near) < len(hits)
    assert read_hits([log], []) == []
    run = Run("Dungeon", t, t + 60, "+2", deaths=[Death("Tank-Realm-US", t + 26.3)])
    add_death_hits([run], [log])
    assert run.deaths[0].hits == last


def test_a_logs_first_line_says_its_version_and_advanced_logging(tmp_path):
    def log(name, line):
        path = tmp_path / name
        path.write_text(line + "\n10/8/2026 19:00:01.000-7  ZONE_CHANGE,1,\"Zone\",0\n")
        return path
    head = "10/8/2026 19:00:00.000-7  COMBAT_LOG_VERSION,{},ADVANCED_LOG_ENABLED,{},BUILD_VERSION,12.1.5,PROJECT_ID,1"
    fine, basic, new = (log("a.txt", head.format(22, 1)), log("b.txt", head.format(22, 0)),
                        log("c.txt", head.format(23, 1)))
    assert log_header(fine) == (22, True) and log_header(basic) == (22, False)
    assert log_header(log("d.txt", "10/8/2026 19:00:00.000-7  ZONE_CHANGE,1,\"Zone\",0")) == (None, None)
    assert log_header(tmp_path / "missing.txt") == (None, None)
    assert log_notes([fine]) == {}
    assert log_notes([fine, basic, new]) == {"log_basic": True, "log_version": 23}
    assert log_notes([log("e.txt", head.format(9, 1))]) == {}   # an older client's: not new


def test_a_death_moment_keeps_who_died():
    from linux_wow_recorder.combatlog import find_moments
    events = [zone(0, 0, "Mulgore", 0), unit_died(100, "Player-1-ME", "0x511")]
    [moment] = find_moments(events, ["death"])
    assert [(d.name, d.time) for d in moment.deaths] == [(events[1][2][5], T0 + 100)]


def test_log_names_that_arent_dates_are_skipped(tmp_path):
    from linux_wow_recorder.combatlog import _hit, combat_logs_between, log_opened
    bad = tmp_path / "WoWCombatLog-139926_250000.txt"   # month 13
    bad.write_text("")
    assert log_opened(bad) is None
    assert combat_logs_between(tmp_path, 0, 2e9) == []
    assert _hit(0.0, "SWING_DAMAGE", []) is None


def test_unknown_area_is_renamed_when_the_real_name_follows():
    # WoW Forever starts its log in "UNKNOWN AREA" and names the instance 2 s later (12-04).
    runs = find_runs([
        zone(0, 2999, "UNKNOWN AREA", 1),
        zone(2, 2999, "Ruins of Lordaeron", 1),
        boss(100),
        zone(900, 0, "Undercity", 0),
    ])
    assert [r.name for r in runs] == ["Ruins of Lordaeron"]


def test_back_to_back_runs_of_the_same_dungeon_split():
    # Two Wailing Caverns runs 35 min apart with open-world zone changes on the same continent
    # (inst=1) in between (11-22 WoW Forever log) must stay two runs, not one 3-hour run.
    runs = find_runs([
        zone(0, 43, "Wailing Caverns", 1),
        (T0 + 100, "ENCOUNTER_START", ["585", "Lady Anacondra", "1", "5", "43"]),
        (T0 + 130, "ENCOUNTER_END", ["585", "Lady Anacondra", "1", "5", "1", "30000"]),
        zone(900, 1, "The Barrens", 0),
        zone(1600, 1, "Mulgore", 0),         # same continent inst=1, >10 min after leaving
        zone(2100, 1, "The Barrens", 0),
        zone(3000, 43, "Wailing Caverns", 1),
        (T0 + 3100, "ENCOUNTER_START", ["585", "Lady Anacondra", "1", "5", "43"]),
        (T0 + 3130, "ENCOUNTER_END", ["585", "Lady Anacondra", "1", "5", "1", "30000"]),
        zone(4000, 1, "The Barrens", 0),
    ])
    assert [(r.name, r.start - T0, r.end - T0, len(r.encounters)) for r in runs] == [
        ("Wailing Caverns", 0, 900, 1),
        ("Wailing Caverns", 3000, 4000, 1),
    ]

    # Even with no open-world zone changes at all between leaving and re-entering >10 min later.
    runs = find_runs([
        zone(0, 43, "Wailing Caverns", 1),
        (T0 + 100, "ENCOUNTER_START", ["585", "Lady Anacondra", "1", "5", "43"]),
        (T0 + 130, "ENCOUNTER_END", ["585", "Lady Anacondra", "1", "5", "1", "30000"]),
        zone(900, 1, "The Barrens", 0),
        zone(1700, 43, "Wailing Caverns", 1),
        (T0 + 1800, "ENCOUNTER_START", ["585", "Lady Anacondra", "1", "5", "43"]),
        (T0 + 1830, "ENCOUNTER_END", ["585", "Lady Anacondra", "1", "5", "1", "30000"]),
        zone(2400, 1, "The Barrens", 0),
    ])
    assert [(r.start - T0, r.end - T0) for r in runs] == [(0, 900), (1700, 2400)]

    # Fast reset (<10 min): stepping out, resetting, re-entering and pulling an already-killed boss.
    runs = find_runs([
        zone(0, 43, "Wailing Caverns", 1),
        (T0 + 100, "ENCOUNTER_START", ["585", "Lady Anacondra", "1", "5", "43"]),
        (T0 + 130, "ENCOUNTER_END", ["585", "Lady Anacondra", "1", "5", "1", "30000"]),
        zone(900, 1, "The Barrens", 0),
        zone(1020, 43, "Wailing Caverns", 1),
        died(1050, "Player-1-AAA", "Tank-Realm-US"),
        (T0 + 1100, "ENCOUNTER_START", ["585", "Lady Anacondra", "1", "5", "43"]),
        (T0 + 1130, "ENCOUNTER_END", ["585", "Lady Anacondra", "1", "5", "1", "30000"]),
        zone(1800, 1, "The Barrens", 0),
    ])
    assert [(r.start - T0, r.end - T0, len(r.deaths)) for r in runs] == [
        (0, 900, 0), (1020, 1800, 1)]


def test_dungeon_entered_without_instance_zone_change():
    # Deadmines in WoW Forever (11-20): exterior cave logs ZONE_CHANGE,0,"The Deadmines",0 and
    # no ZONE_CHANGE for inst=36 fires on crossing the portal; ENCOUNTER_START opens the visit.
    runs = find_runs([
        zone(0, 0, "Stranglethorn Vale", 0),
        zone(50, 0, "The Deadmines", 0),
        (T0 + 100, "ENCOUNTER_START", ["2741", "Rhahk'Zor", "1", "5", "36"]),
        (T0 + 150, "ENCOUNTER_END", ["2741", "Rhahk'Zor", "1", "5", "1", "50000"]),
        (T0 + 400, "ENCOUNTER_START", ["2747", "Edwin VanCleef", "1", "5", "36"]),
        (T0 + 450, "ENCOUNTER_END", ["2747", "Edwin VanCleef", "1", "5", "1", "50000"]),
        zone(600, 1, "The Barrens", 0),
    ])
    assert [(r.name, r.label, r.start - T0, r.end - T0, len(r.encounters)) for r in runs] == [
        ("The Deadmines", "Normal", 100, 600, 2)]

    # Logging started mid-dungeon with no prior ZONE_CHANGE falls back to "Dungeon".
    runs = find_runs([
        (T0 + 100, "ENCOUNTER_START", ["2741", "Rhahk'Zor", "1", "5", "36"]),
        (T0 + 150, "ENCOUNTER_END", ["2741", "Rhahk'Zor", "1", "5", "1", "50000"]),
        zone(500, 1, "The Barrens", 0),
    ])
    assert [(r.name, r.label) for r in runs] == [("Dungeon", "Normal")]


def test_auto_shot_and_wand_shoot_are_skipped_and_outsider_kicks_ignored(tmp_path):
    log = tmp_path / "WoWCombatLog-111926_120000.txt"
    t = parse_log_time("10/8/2026 19:03:00.000-7")
    outsider_kick = (
        '10/8/2026 19:03:10.000-7  SPELL_INTERRUPT,Player-1-X,"Stranger-Realm-US",0x518,0x0,'
        'Creature-0-1-2-3-100-A,"Caster",0xa48,0x0,47528,"Mind Freeze",0x10,1,"Earth Bolt",4\n'
    )
    log.write_text(
        cast_line(1.0, "SPELL_CAST_START", 75, "Auto Shot")
        + cast_line(1.2, "SPELL_CAST_START", 19434, "Aimed Shot")
        + cast_line(1.4, "SPELL_CAST_SUCCESS", 75, "Auto Shot")
        + cast_line(2.4, "SPELL_CAST_START", 75, "Auto Shot")       # must not mark Aimed Shot stopped
        + cast_line(2.8, "SPELL_CAST_SUCCESS", 19434, "Aimed Shot")
        + cast_line(2.8, "SPELL_CAST_SUCCESS", 75, "Auto Shot")
        + cast_line(4.0, "SPELL_CAST_START", 5019, "Shoot")
        + cast_line(4.5, "SPELL_CAST_SUCCESS", 5019, "Shoot")
        + mob_line(9.0, "SPELL_CAST_START", 1, "Earth Bolt")
        + outsider_kick
    )
    assert read_casts([log]) == [
        Cast(t + 2.8, 19434, "Aimed Shot", "Me-Realm-US", 1.6, mine=True),
        EnemyCast(t + 9.0, 1, "Earth Bolt", "Caster", result="stopped"),
    ]


def test_moments_merge_overlapping_elite_fights_split_rares_and_skip_unknown_area():
    # Dying during an elite fight (11-19 Warlord Krom'zar) is one clip, not two overlapping clips.
    events = [
        zone(0, 1, "UNKNOWN AREA", 0),
        zone(3, 1, "The Barrens", 0),
        zone(50, 1, "UNKNOWN AREA", 0),
        unit_died(106, "Player-1-A", "0x511"),
    ]
    elites = [
        (T0 + 207, "Warlord Krom'zar", "elite", T0 + 100),   # started before the death, ended 101 s later
        (T0 + 500, "Sister Rathtalon", "rareelite", T0 + 470),
        (T0 + 700, "Kazzak", "worldboss", T0 + 650),
    ]
    runs = find_moments(events, ["death", "rare", "normal_elite"], elites=elites)
    assert [(r.name, r.label, r.start - T0, r.end - T0) for r in runs] == [
        ("Death + Elite: Warlord Krom'zar", "The Barrens", 100, 207),
        ("Rare elite: Sister Rathtalon", "The Barrens", 470, 500),
        ("World boss: Kazzak", "The Barrens", 650, 700),
    ]
    # Rare-only skips regular elites while keeping rares, rare elites and world bosses.
    rare_only = find_moments(events, ["rare"], elites=elites)
    assert [r.name for r in rare_only] == ["Rare elite: Sister Rathtalon", "World boss: Kazzak"]
    # Elite-only skips rares.
    elite_only = find_moments(events, ["normal_elite"], elites=elites)
    assert [r.name for r in elite_only] == ["Elite: Warlord Krom'zar"]


def test_logs_are_read_a_line_at_a_time(tmp_path, caplog):
    from linux_wow_recorder import combatlog
    log = tmp_path / "log.txt"
    log.write_bytes(b'10/8/2026 19:03:12.345  AAA,"x, y",1\r\n10/8/2026 19:03:13.345  BBB,2\n'
                    b'10/8/2026 19:03:14.345  AAA,"\xff",3\n')
    rows = [(e, f) for _, e, f in combatlog._grep_events([log], "AAA")]
    assert rows == [("AAA", ["x, y", "1"]), ("AAA", ["\ufffd", "3"])]
    reader = combatlog._grep_events([log], "AAA")
    next(reader)
    reader.close()                      # stopping early is fine, and says nothing
    assert list(combatlog._grep_events([log], "CCC")) == [] and not caplog.records
    assert list(combatlog._grep_events([tmp_path / "gone.txt"], "AAA")) == []
    assert "Couldn't read" in caplog.text


def test_the_addons_notes_are_moments():
    from linux_wow_recorder.addon import Note
    notes = [Note(T0 + 100, "duel", T0 + 60, "Duel won against Bob"),
             Note(T0 + 1000, "mark", T0 + 1000, "Saved moment"),
             Note(T0 + 2000, "mount", T0 + 2000, "New mount: Invincible"),
             Note(T0 + 3000, "mark", T0 + 3000, "Saved moment")]   # in a run: on its timeline
    runs = find_moments([], ["duel"], runs=[(T0 + 2900, T0 + 3500)], notes=notes)
    assert [(r.name, r.start - T0, r.end - T0) for r in runs] == [
        ("Duel won against Bob", 60, 100), ("Saved moment", 1000, 1000)]
