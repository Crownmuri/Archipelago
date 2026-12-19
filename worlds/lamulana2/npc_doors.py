"""NPC door entrance shuffle (option npc_entrances).

NPC doors (ShopGateScript) never change scene: they fade out and open the NPC's
talk/shop dialog over the current field, and leaving puts you back at the door.
The model used here:

- Every NPC door SPOT is an entrance (ExitType.NpcDoor) in its World.json area.
- Every NPC ROOM is a dead-end region holding that NPC's locations. A room is a
  one-sided target: it is consumed by exactly one entrance and has no exit of
  its own (leaving the dialog returns you to wherever you entered from, which is
  already reachable).
- Vanilla: each door spot leads to its own room. ER (entrances.py) then hands
  every room to some room-capable entrance (an NPC door spot, or a gate in the
  mixed modes) and pairs the remaining entrances normally.

Data lives in data/NpcDoors.json. With the option off nothing here runs and the
World.json locations stay where they are.
"""
from __future__ import annotations

import json
import importlib.resources as resources
from typing import Dict, List, Optional

from BaseClasses import Region

from .ids import AreaID, ExitID, LocationID, BASE_LOCATION_ID


# ============================================================
# Data
# ============================================================

def _load() -> dict:
    with resources.files(__package__ + ".data").joinpath("NpcDoors.json").open(
        "r", encoding="utf-8"
    ) as f:
        return json.load(f)


_RAW = _load()
NPC_DOORS: List[dict] = list(_RAW["Doors"])
NPC_ROOMS: Dict[str, dict] = {r["ID"]: r for r in _RAW["Rooms"]}
NPC_DOORS_BY_ROOM: Dict[str, dict] = {d["Room"]: d for d in NPC_DOORS}
NPC_POCKETS: Dict[str, dict] = {p["ID"]: p for p in _RAW.get("Pockets", ())}
for _d in NPC_DOORS:
    if _d.get("Pocket") and _d["Pocket"] not in NPC_POCKETS:
        raise KeyError(f"NpcDoors.json door {_d['ID']}: unknown pocket {_d['Pocket']!r}")


class NpcDoorID(int):
    """game_exit_id stand-in for an NPC door spot.

    The ER code keys exits by game_exit_id everywhere (sets, lookups, int()
    in the UT replay), so door spots need a unique, hashable, int-convertible id
    that can never collide with an ExitID (those stop below 100). str() gives
    the door's JSON ID, which is also its name in slot_data.
    """
    _BASE = 1000

    def __new__(cls, index: int, name: str):
        obj = super().__new__(cls, cls._BASE + index)
        obj.name = name
        return obj

    def __str__(self) -> str:
        return self.name

    __repr__ = __str__


NPC_DOOR_IDS: Dict[str, NpcDoorID] = {
    d["ID"]: NpcDoorID(i, d["ID"]) for i, d in enumerate(NPC_DOORS)
}

# Door spots whose pocket is a hard dead end.
# Hades technically can escape but requires 5+ items, not safe as starting gate.
DEAD_END_DOORS = frozenset({"MnemosyneDoor", "ThrymrDoor", "AlcyoneusDoor",
                            "AnubisDoor", "OsirisDoor", "HadesDoor"})
DEAD_END_DOOR_IDS = frozenset(NPC_DOOR_IDS[d] for d in DEAD_END_DOORS)

# Xelpud's talk writes flag (5,2), which affects 1 entrance and 4 doors in VoD.
# With NPC Doors shuffled, the NPCs become free to access but the locations stay gated.
# With VoD start, Xelpud and Nebur are not shuffled to allow for subweapon ammo and gates.
XELPUD_FLAG = "Talked to Xelpud"
XELPUD_ROOM = "Xelpud"
XELPUD_GATED_ROOMS: frozenset = frozenset()
XELPUD_GATED_EXITS = frozenset({ExitID.f01Right})
XELPUD_GATED_DOORS = frozenset({"NeburDoor", "ModroDoor", "SidroDoor",
                                "AlsedanaGiltoriyoDoor"})

# Talk events: NPCs whose conversation unlocks something elsewhere.
# (room ID, event/flag name, LocationID, logic). Each is an event location in
# that NPC's room holding a logic-flag item of the same name.
TALK_EVENTS = [
    (XELPUD_ROOM, XELPUD_FLAG, LocationID.XelpudTalk, "True"),
    ("Hades", "Talked to Hades", LocationID.HadesTalk, "True"),
    ("Freyr", "Talked to Frey", LocationID.FreyrTalk, "True"),
    ("Voluspa", "Talked to Voluspa", LocationID.VoluspaTalk, "True"),
    # Handing Freya's Pendant to Freyr enables the fairy spawns.
    ("Freyr", "Freya's Pendant Delivered", LocationID.PendantDelivered,
     "Has(Freya's Pendant)"),
    # Aten-Ra's ankh only spawns after Horus -> Aten-Ra A -> Horus -> Aten-Ra B.
    # All three rooms stay enterable, so the order reduces to reaching each.
    ("HorusRa", "Talked to Horus", LocationID.HorusTalk, "True"),
    ("AtenRaA", "Talked to Aten-Ra A", LocationID.AtenRaATalk, "True"),
    ("AtenRaB", "Talked to Aten-Ra B", LocationID.AtenRaBTalk, "True"),
    ("Anubis", "Talked to Anubis", LocationID.AnubisTalk, "True"),
    ("Sinmara", "Light Scythe Delivered", LocationID.LightScytheDelivered, "Has(Light Scythe)"),
    ("Eros", "Talked to Eros", LocationID.ErosTalk, "True"),
    ("Brokkr", "Talked to Brokkr", LocationID.BrokkrTalk, "True"),
    ("Eitri", "Talked to Eitri", LocationID.EitriTalk, "True"),
    ("Shennong", "Talked to Shennong", LocationID.ShennongTalk, "True"),
]

# World.json rules outside the NPC rooms that stand in for "can talk to NPC X"
# through a proxy (an item, or CanReach of the NPC's vanilla area). With
# npc_entrances the NPC may be behind any door, so the proxy is swapped for the
# talk event, in every logic tier. Edits: ("sub", old, new) replaces text and
# must match; ("and", clause) appends "and <clause>".
### ITEMS
TALK_LOGIC_EDITS = {
    "Kujata": [("and", "Has(Talked to Frey) and Has(Talked to Voluspa)")],
    "Frey Ship": [("and", "Has(Talked to Brokkr) and Has(Talked to Eitri)")],
    "Anchor Chest": [("sub", "CanReach(DF Main)", "Has(Talked to Brokkr) and Has(Talked to Eitri)")],
    "Aten Ra": [("and", "Has(Talked to Horus) and Has(Talked to Aten-Ra A) and Has(Talked to Aten-Ra B)")],
    "Maats Feather Chest": [("sub", "CanReach(AC Tablet)", "Has(Talked to Shennong)")],
    "Surtr": [("and", "Has(Light Scythe Delivered)")],
    "Sakit Puzzle": [("sub", "Has(Enga Musica)", "Has(Talked to Hades)")],
    "[EPG F-3] Glossary After Talking to Sakit": [("sub", "Has(Enga Musica)", "Has(Talked to Hades)")],
    "[DLC] Four Trials Reward Chest": [("sub", "CanReach(HL)", "Has(Talked to Eros)")],

}
### FAIRIES
_PENDANT = "Has(Freya's Pendant Delivered)"
_FAIRY_UNLOCK = f"Has(Fairy Guild Pass) and {_PENDANT}"
EXTRA_ROOM_LOCATIONS = {
    "FairyLieutenant": [("Money Fairy", _FAIRY_UNLOCK)],
    "FairyGeneral": [("Weapon Fairy", _FAIRY_UNLOCK)],
    "FairyCorporal": [("Key Fairy", _FAIRY_UNLOCK)],
}
### ENTRANCES
TALK_EXIT_EDITS = {
    # exits, by entrance name (World.json Name, else "<Area>-><Area>")
    "Mausoleum of Giants Left Door (A-5)": [("sub", "CanReach(Annwfn Main)", "Has(Talked to Frey)")],
    "MausoleumofGiantsRubble->MausoleumofGiants": [("sub", "CanReach(AnnwfnMain)", "Has(Talked to Frey)")],
}


def _edit_logic(text: str, edits, what: str, required: bool) -> str:
    for kind, *args in edits:
        if kind == "sub":
            old, new = args
            if old not in text:
                if required:
                    raise ValueError(f"npc_entrances logic edit: {old!r} not in {what}: {text!r}")
                continue
            text = text.replace(old, new)
        else:
            text = f"({text}) and {args[0]}"
    return text

ROOM_TOKEN_PREFIX = "room:"

# Village of Departure start only: these door spots never shuffle. They stay
# wired to their own room and are left out of npc_door_map (the client treats a
# missing door as vanilla).
# Xelpud: his talk opens the tents + ruins door, so keep him at the start.
# Nebur: the VoD starting shop (Weights + starting ammo are locked into it).
_VOD_START_FORCED_DOORS = {"XelpudDoor": "Xelpud", "NeburDoor": "Nebur"}


def forced_vanilla_doors(world) -> Dict[str, str]:
    """{door ID: room ID} pinned vanilla for this world (empty unless VoD start)."""
    if getattr(world, "starting_area", None) == AreaID.VoD:
        return _VOD_START_FORCED_DOORS
    return {}


def pocket_region_name(spec: dict) -> str:
    return f"NPC Pocket: {spec['Name']}"


def room_region_name(room_id: str) -> str:
    return f"NPC Room: {NPC_ROOMS[room_id]['Name']}"


def npc_enabled(world) -> bool:
    return bool(getattr(world.options, "npc_entrances", False))


# ============================================================
# Region / entrance / location construction (create_regions)
# ============================================================

def move_location_to_room(world, loc, region: Region, logic: str,
                          tricky: Optional[str] = None, hard: Optional[str] = None) -> None:
    """Re-home a World.json location into an NPC room or pocket.

    The NpcDoors.json logic REPLACES the World.json logic at every tier: the
    door-reach part moved onto the door spot (which carries its own tricky
    variant), so only the NPC's own conditions are left here. Pocket
    locations may give their own TrickyLogic / HardLogic tiers.
    """
    loc._base_logic_string = logic
    loc._tricky_logic_string = tricky
    loc._minimal_logic_string = hard
    opt = getattr(world.options, "logic_difficulty", None)
    level = int(opt.value if hasattr(opt, "value") else (opt or 0))
    loc.apply_logic_difficulty(level)
    loc.gate_region = region
    loc.npc_room_region = region


def _apply_pocket_enemy_spawns(world, all_locations: dict) -> None:
    """Pocket "EnemyGlossary": [{ID, Logic, TrickyLogic?, Replaces?}].

    An enemy that can be fought inside a pocket gets that pocket as an extra
    spawn area (CanReach(<pocket ID>), resolved by logic_tree's pocket
    fallback). "Replaces" drops a World.json spawn area that the pocket stands
    in for. The enemy's EnemyGlossary.json entry is recomposed with the same
    rules as the static one, so the location's tiers stay consistent.
    """
    from .locations import (ENEMY_GLOSSARY_ENTRIES, ENEMY_GLOSSARY_LOCATION_IDS,
                            _compose_enemy_glossary_logic, _has_tricky_spawn)
    extra: Dict[str, dict] = {}
    for spec in NPC_POCKETS.values():
        for eg in spec.get("EnemyGlossary", ()):
            key = eg["ID"]
            if key not in ENEMY_GLOSSARY_ENTRIES:
                raise KeyError(f"NpcDoors.json pocket {spec['ID']}: unknown enemy glossary {key!r}")
            entry = extra.setdefault(key, {**ENEMY_GLOSSARY_ENTRIES[key],
                                           "SpawnAreas": list(ENEMY_GLOSSARY_ENTRIES[key]["SpawnAreas"])})
            if eg.get("Replaces"):
                before = len(entry["SpawnAreas"])
                entry["SpawnAreas"] = [s for s in entry["SpawnAreas"]
                                       if (s if isinstance(s, str) else s["Area"]) != eg["Replaces"]]
                if len(entry["SpawnAreas"]) == before:
                    raise KeyError(f"NpcDoors.json pocket {spec['ID']}: {key} has no spawn area {eg['Replaces']!r}")
            spawn = {"Area": spec["ID"], "Logic": eg.get("Logic", entry.get("KillLogic", "True"))}
            if eg.get("TrickyLogic"):
                spawn["TrickyLogic"] = eg["TrickyLogic"]
            entry["SpawnAreas"].append(spawn)
    for key, entry in extra.items():
        loc = all_locations.get(ENEMY_GLOSSARY_LOCATION_IDS.get(key))
        if loc is None:          # enemy glossanity off: the location doesn't exist
            continue
        loc._base_logic_string = _compose_enemy_glossary_logic(entry)
        loc._tricky_logic_string = (_compose_enemy_glossary_logic(entry, tricky=True)
                                    if _has_tricky_spawn(entry) else None)
        opt = getattr(world.options, "logic_difficulty", None)
        level = int(opt.value if hasattr(opt, "value") else (opt or 0))
        loc.apply_logic_difficulty(level)


def create_npc_regions(world, regions: Dict[AreaID, Region], all_locations: dict):
    """Build the NPC rooms, door spots and moved locations.

    Returns the talk event locations (TALK_EVENTS); the caller registers them
    with the world's location table so _place_logic_flags seats their flags.
    """
    from .regions import LM2Entrance, LM2ExitDef, ExitType
    from .locations import LM2Location, LM2LocationDef, LocationType

    mw = world.multiworld
    room_regions: Dict[str, Region] = {}
    for room_id in NPC_ROOMS:
        region = Region(room_region_name(room_id), world.player, mw)
        region.npc_room_id = room_id
        mw.regions.append(region)
        room_regions[room_id] = region
    world.npc_room_regions = room_regions

    # ── Locations: out of their World.json area, into the room ────────
    # NpcDoors.json uses World.json names; LM2Location.name may be the AP
    # display name, so resolve through the def table to the LocationID.
    from .locations import LOCATION_DEFS_BY_NAME
    # A location may be listed in several rooms (same NPC behind two door
    # spots, e.g. Nekhbet / Nekhbet (Flipped)): reachable from ANY of them.
    listed: Dict[str, List[tuple]] = {}
    for room_id, room in NPC_ROOMS.items():
        for entry in room["Locations"]:
            logic = entry.get("Logic", "True")
            if room_id in XELPUD_GATED_ROOMS:
                logic = f"({logic}) and Has({XELPUD_FLAG})"
            listed.setdefault(entry["Name"], []).append((room_id, logic))
        for name, logic in EXTRA_ROOM_LOCATIONS.get(room_id, ()):
            listed.setdefault(name, []).append((room_id, logic))

    for name, homes in listed.items():
        loc_def = LOCATION_DEFS_BY_NAME.get(name)
        loc = all_locations.get(loc_def.game_id) if loc_def else None
        if loc is None:
            raise KeyError(f"NpcDoors.json room {homes[0][0]}: unknown location {name!r}")
        if len(homes) == 1:
            room_id, logic = homes[0]
            move_location_to_room(world, loc, room_regions[room_id], logic)
            continue
        # Shared: one region entered from each listed room, each entrance
        # carrying that room's logic; the location itself is unconditional.
        from BaseClasses import Entrance
        from .logic.logic_tokens import LogicTokeniser
        from .logic.logic_tree import LogicTree
        shared = Region("NPC Shared: " + " / ".join(NPC_ROOMS[r]["Name"] for r, _ in homes),
                        world.player, mw)
        mw.regions.append(shared)
        for room_id, logic in homes:
            src = room_regions[room_id]
            ent = Entrance(world.player, f"{src.name} -> {name}", src)
            ent._logic_tree = LogicTree.parse(LogicTokeniser(logic).tokenise())  # UT /explain
            ent.access_rule = ent._logic_tree.compile(world)
            src.exits.append(ent)
            ent.connect(shared)
        move_location_to_room(world, loc, shared, "True")

    # ── Proxy logic swapped for talk events ───────────────────────────
    level_opt = getattr(world.options, "logic_difficulty", None)
    level = int(level_opt.value if hasattr(level_opt, "value") else (level_opt or 0))
    for loc_name, edits in TALK_LOGIC_EDITS.items():
        loc_def = LOCATION_DEFS_BY_NAME.get(loc_name)
        loc = all_locations.get(loc_def.game_id) if loc_def else None
        if loc is None:
            raise KeyError(f"TALK_LOGIC_EDITS: unknown location {loc_name!r}")
        for attr in ("_base_logic_string", "_tricky_logic_string", "_minimal_logic_string"):
            text = getattr(loc, attr)
            if text:
                setattr(loc, attr, _edit_logic(text, edits, f"{loc_name} {attr}",
                                               required=(attr == "_base_logic_string")))
        loc.apply_logic_difficulty(level)

    exits_by_name = {ex.name: ex for region in regions.values() for ex in region.exits}
    for ex_name, edits in TALK_EXIT_EDITS.items():
        ex = exits_by_name.get(ex_name)
        if ex is None:
            raise KeyError(f"TALK_EXIT_EDITS: unknown exit {ex_name!r}")
        # The entrance keeps only its tier-selected string; edit that.
        ex._original_logic = _edit_logic(ex._original_logic, edits, ex_name, required=True)
        ex.append_logic_string("")   # re-tokenise + recompile

    # ── Talk events ───────────────────────────────────────────────────
    talk_events = []
    for room_id, flag, loc_id, ev_logic in TALK_EVENTS:
        ev_def = LM2LocationDef(
            name=flag,
            game_id=loc_id,
            location_type=LocationType.Dialogue,
            logic=ev_logic,
            tricky_logic=None,
            minimal_logic=None,
            parent_area=AreaID[NPC_DOORS_BY_ROOM[room_id]["AreaID"]],
            ap_id=BASE_LOCATION_ID + loc_id.value,
        )
        ev = LM2Location(world, ev_def)
        ev.address = None
        ev.gate_region = room_regions[room_id]
        ev.npc_room_region = room_regions[room_id]
        talk_events.append(ev)

    # ── Pockets: door spots behind an obstacle inside their area ──────
    # Without npc_entrances nothing can arrive at a door spot, so the
    # obstacle is just part of the NPC's location logic (World.json). With
    # it, a paired entrance lands you AT the spot, behind the obstacle: the
    # spot sits in a pocket region (NpcDoors.json "Pockets", shared by every
    # door naming it), entered through its Entries and left through its Exits
    # (none = stranded but for the door; "... or CanWarp" = safe to strand).
    # The region borrows its area's AreaID (game_area_id) for ER bookkeeping;
    # exits out of it gate on the region itself (LM2Entrance.gate_region).
    # From/To name an AreaID or another pocket (e.g. Hades inside EPGLeft).
    pockets: Dict[str, Region] = {}
    for spec in NPC_POCKETS.values():
        pocket = Region(pocket_region_name(spec), world.player, mw)
        pocket.game_area_id = AreaID[spec["AreaID"]]
        mw.regions.append(pocket)
        pockets[spec["ID"]] = pocket

    def _node(name: str) -> Region:
        return pockets.get(name) or regions[AreaID[name]]

    pocket_set = set(map(id, pockets.values()))
    for spec in NPC_POCKETS.values():
        pocket = pockets[spec["ID"]]
        area_id = pocket.game_area_id
        edges = ([(_node(e["From"]), pocket, e) for e in spec.get("Entries", ())]
                 + [(pocket, _node(e["To"]), e) for e in spec.get("Exits", ())])
        for src, dst, e in edges:
            name = f"{src.name} -> {dst.name}"
            ent = LM2Entrance(world.player, name, src, LM2ExitDef(
                name=name, game_id=None,
                parent_area=getattr(src, "game_area_id", area_id),
                connecting_area=getattr(dst, "game_area_id", area_id),
                logic=e.get("Logic", "True"), tricky_logic=e.get("TrickyLogic"),
                minimal_logic=None, exit_type=ExitType.Internal))
            if id(src) in pocket_set:
                ent.gate_region = src
            ent.access_rule = ent.can_access
            src.exits.append(ent)
            ent.connect(dst)
        for entry in spec.get("Locations", ()):
            loc_def = LOCATION_DEFS_BY_NAME.get(entry["Name"])
            loc = all_locations.get(loc_def.game_id) if loc_def else None
            if loc is None:
                raise KeyError(f"NpcDoors.json pocket {spec['ID']}: unknown location {entry['Name']!r}")
            move_location_to_room(world, loc, pocket, entry.get("Logic", "True"),
                                  entry.get("TrickyLogic"), entry.get("HardLogic"))
    world.npc_pocket_regions = pockets
    _apply_pocket_enemy_spawns(world, all_locations)

    # ── Door spots (vanilla: each leads into its own room) ────────────
    world.npc_door_entrances = {}
    for door in NPC_DOORS:
        area_id = AreaID[door["AreaID"]]
        pocket = pockets.get(door.get("Pocket"))
        parent = pocket or regions[area_id]
        exit_def = LM2ExitDef(
            name=door["Name"],
            game_id=NPC_DOOR_IDS[door["ID"]],
            parent_area=area_id,
            connecting_area=None,
            logic=door.get("Logic", "True"),
            tricky_logic=door.get("TrickyLogic"),
            minimal_logic=None,
            exit_type=ExitType.NpcDoor,
        )
        ent = LM2Entrance(world.player, door["Name"], parent, exit_def)
        ent.npc_door_id = door["ID"]
        if pocket is not None:
            ent.gate_region = pocket
        if door["ID"] in XELPUD_GATED_DOORS:
            ent.append_logic_string(f"and Has({XELPUD_FLAG})")
        ent.access_rule = ent.can_access
        parent.exits.append(ent)
        ent.connect(room_regions[door["Room"]])
        world.npc_door_entrances[door["ID"]] = ent

    # ── The ruins door also waits on Xelpud ───────────────────────────
    for region in regions.values():
        for ex in region.exits:
            if getattr(ex, "game_exit_id", None) in XELPUD_GATED_EXITS:
                ex.append_logic_string(f"and Has({XELPUD_FLAG})")

    return talk_events


# ============================================================
# ER helpers
# ============================================================

def is_npc_door(e) -> bool:
    return getattr(e, "npc_door_id", None) is not None


def is_room_capable(e) -> bool:
    """Can this entrance lead into an NPC room?

    Only "press up" entrances: NPC door spots and gates. A room behind a walk-
    through door or a ladder would need the client to intercept a scene change,
    so those stay entrance-to-entrance. Inaccessible gates (no usable outward
    direction) and arrival-only exits would strand the room, so they're out too.
    """
    from .regions import ExitType
    from .entrances import INACCESSIBLE_EXITS, ARRIVAL_ONLY_EXITS
    t = getattr(e, "exit_type", None)
    if t is ExitType.NpcDoor:
        return True
    if t is not ExitType.Gate:
        return False
    eid = getattr(e, "game_exit_id", None)
    return eid not in INACCESSIBLE_EXITS and eid not in ARRIVAL_ONLY_EXITS


def _pairable_types():
    from .regions import ExitType
    return (ExitType.Gate, ExitType.NpcDoor, ExitType.LeftDoor,
            ExitType.RightDoor, ExitType.UpLadder, ExitType.DownLadder,
            ExitType.OneWay, ExitType.Pyramid, ExitType.Start, ExitType.Altar)


def npc_compatible(a, b) -> bool:
    """May a and b be connected? A door spot may pair with gates, other door
    spots, walk-through doors, ladders and unique transitions (Start/Pyramid/
    Altar/OneWay) -- every transition the client rewrites as an AnchorGateZ
    (user, 2026-12-14: unique transitions were excluded for no recorded
    reason). Soul gates, elevators, corridors etc. stay out. Pairs without a
    door spot are unaffected. (Rooms are restricted separately, by
    is_room_capable: a room behind a drop would need the client to intercept
    a scene change.)"""
    from .regions import ExitType
    if not (is_npc_door(a) or is_npc_door(b)):
        return True
    ok = _pairable_types()
    return (getattr(a, "exit_type", None) in ok
            and getattr(b, "exit_type", None) in ok)


def entrance_token(e) -> str:
    """slot_data name of an entrance: door ID for door spots, else ExitID name."""
    door = getattr(e, "npc_door_id", None)
    if door is not None:
        return door
    eid = e.game_exit_id
    return eid.name if hasattr(eid, "name") else str(eid)


def room_token(region: Region) -> str:
    return ROOM_TOKEN_PREFIX + region.npc_room_id


def token_label(world, token: str) -> str:
    """Human-readable spoiler label for a door-map token."""
    if token.startswith(ROOM_TOKEN_PREFIX):
        room_id = token[len(ROOM_TOKEN_PREFIX):]
        return room_region_name(room_id) if room_id in NPC_ROOMS else token
    ent = resolve_entrance(world, token)
    return ent.name if ent is not None else token


def resolve_entrance(world, token: str):
    ent = getattr(world, "npc_door_entrances", {}).get(token)
    if ent is not None:
        return ent
    try:
        eid = ExitID[token]
    except KeyError:
        return None
    for region in world.multiworld.get_regions(world.player):
        for ex in region.exits:
            if getattr(ex, "game_exit_id", None) == eid and not is_npc_door(ex):
                return ex
    return None
