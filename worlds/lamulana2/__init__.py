from __future__ import annotations

# =============================================================================
# Debug logging toggle
# Set DEBUG = True to enable verbose logging during AP generation.
# Leave False for public/alpha builds to suppress [ER], [DEBUG], etc. output.
# =============================================================================
DEBUG = False

def _log(*args, **kwargs):
    if DEBUG:
        print(*args, **kwargs)

import logging
import os
import zipfile
from typing import Dict, List, Tuple

from BaseClasses import ItemClassification, LocationProgressType
from worlds.AutoWorld import World, WebWorld

from .options import (LM2Options, StartingArea, StartingWeapon, ShopPlacement,
                      RandomSoulGateValue, FullRandomEntrances, option_groups)
from .ids import ItemID, LocationID, BASE_ITEM_ID, BASE_LOCATION_ID, ITEM_MAP, GUARDIAN_ANKHS_ITEMS, LOGIC_FLAG_LOCATION_IDS, POT_FLAG_MAP, GLOSSARY_FLAG_MAP, GLOSSARY_ITEM_IDS, DLC_LOCATION_IDS, GUARDIAN_DEFEAT_LOCATION_IDS, GUARDIAN_SOUL_NAMES, COSTUME_LOCATION_IDS, DLC_AREA_IDS, POT_POOL_BY_LOC, GLOSSARY_POOLS_BY_ID, potsanity_pools_enabled, glossanity_pools_enabled, glossary_is_shuffled, MISSABLE_LOCATION_IDS
from .items import (
    create_item, build_item_pool, apply_starting_inventory,
    ITEM_DEFS, AP_FILLER, AP_TRAPS, FILLER_DISTRIBUTION,
    build_pot_filler_pool, build_item_name_groups, _PROGUSEFUL_NAMES
)
from .locations import (
    LM2Location, AreaID, create_locations, LOCATION_DEFS, LocationType,
    LM2LocationDef, AP_LOCATION_DEFS, build_location_name_groups
)
from .regions import create_regions
from .rules import set_rules
from .randomizer import LM2RandomizerCore
from .seed import write_seed_file, write_ap_seed_file

GAME_NAME = "La-Mulana 2"


# =============================================================================
# Web World (optional, minimal)
# =============================================================================

class LaMulana2WebWorld(WebWorld):
    game = GAME_NAME
    theme = "ruins"
    tutorials = []
    option_groups = option_groups


# =============================================================================
# Starting Area / Weapon resolution tables
# =============================================================================

_STARTING_AREA_MAP: Dict[int, AreaID] = {
    StartingArea.option_village_of_departure: AreaID.VoD,
    StartingArea.option_roots_of_yggdrasil: AreaID.RoY,
    StartingArea.option_annwfn: AreaID.AnnwfnMain,
    StartingArea.option_immortal_battlefield: AreaID.IBMain,
    StartingArea.option_icefire_treetop: AreaID.ITLeft,
    StartingArea.option_divine_fortress: AreaID.DFMain,
    StartingArea.option_shrine_of_the_frost_giants: AreaID.SotFGGrail,
    StartingArea.option_gate_of_the_dead: AreaID.GotD,
    StartingArea.option_takamagahara_shrine: AreaID.TSLeft,
    StartingArea.option_heavens_labyrinth: AreaID.HL,
    StartingArea.option_valhalla: AreaID.ValhallaMain,
    StartingArea.option_dark_star_lords_mausoleum: AreaID.DSLMMain,
    StartingArea.option_ancient_chaos: AreaID.ACTablet,
    StartingArea.option_hall_of_malice: AreaID.HoMTop,
    StartingArea.option_eternal_prison_gloom: AreaID.EPG,
    StartingArea.option_eternal_prison_doom: AreaID.EPDHel,  # EPD grail (f15RHoly)
}

# Annwfn and Immortal Battlefield don't have any escape without ER and original shops.
# Gate of the Dead Wedjat gate requires PuzzleFinished(White Pedestals).
# Original shop placement pins Pepper in VoD, outside the pocket.
# Other Soul Gates require 3/5 guardian kills when only 2 are accessible.
# Two ways to escape:
#   * any kind of regular entrance shuffle (ladders/gates/doors)
#   * strict soul gate entrance shuffle excluding the 9 gate

_POCKET_STARTING_AREAS = frozenset({
    StartingArea.option_annwfn,
    StartingArea.option_immortal_battlefield,
})

_STARTING_AREA_PREREQS: Dict[int, Tuple[str, ...]] = {
    StartingArea.option_icefire_treetop: ("vertical_entrances",),
    StartingArea.option_divine_fortress: ("gate_entrances",),
    StartingArea.option_shrine_of_the_frost_giants: ("gate_entrances",),
    StartingArea.option_gate_of_the_dead: ("gate_entrances",),
    StartingArea.option_takamagahara_shrine: ("gate_entrances",),
    StartingArea.option_heavens_labyrinth: ("gate_entrances",),
    StartingArea.option_valhalla: ("gate_entrances",),
    StartingArea.option_dark_star_lords_mausoleum: ("gate_entrances",),
    StartingArea.option_ancient_chaos: ("gate_entrances",),
    StartingArea.option_hall_of_malice: ("gate_entrances",),
}

_STARTING_WEAPON_MAP: Dict[int, ItemID] = {
    StartingWeapon.option_leather_whip: ItemID.Whip1,
    StartingWeapon.option_knife: ItemID.Knife,
    StartingWeapon.option_rapier: ItemID.Rapier,
    StartingWeapon.option_axe: ItemID.Axe,
    StartingWeapon.option_katana: ItemID.Katana,
    StartingWeapon.option_shuriken: ItemID.Shuriken,
    StartingWeapon.option_rolling_shuriken: ItemID.RollingShuriken,
    StartingWeapon.option_earth_spear: ItemID.EarthSpear,
    StartingWeapon.option_flare: ItemID.Flare,
    StartingWeapon.option_caltrops: ItemID.Caltrops,
    StartingWeapon.option_chakram: ItemID.Chakram,
    StartingWeapon.option_bomb: ItemID.Bomb,
    StartingWeapon.option_pistol: ItemID.Pistol,
    StartingWeapon.option_claydoll_suit: ItemID.ClaydollSuit,
}

# =============================================================================
# Local Filler (potsanity / glossanity) distribution helper
# =============================================================================


# How much of sphere one the local filler share may never take. Sphere one is
# small and does not grow with the world (a gate-entrance start offers ~12
# reachable locations), so the reserve is what keeps the progression fill able
# to seed itself. See _lock_into_own_locations.
_LOCAL_FILL_SPHERE_ONE_RESERVE_FRACTION = 0.5
_LOCAL_FILL_SPHERE_ONE_RESERVE_MIN = 4

# =============================================================================
# Main World
# =============================================================================

class LaMulana2World(World):
    game = GAME_NAME
    web = LaMulana2WebWorld()
    options_dataclass = LM2Options
    topology_present = True

    # Universal Tracker: allow tracking without the player's YAML.
    # All generation-affecting options are echoed into slot_data["options"]
    # and read back in generate_early().
    ut_can_gen_without_yaml = True

    @staticmethod
    def interpret_slot_data(slot_data: dict) -> dict:
        # Returning the slot_data tells Universal Tracker to do a full
        # regeneration with multiworld.re_gen_passthrough[GAME_NAME] = slot_data.
        # We need that path because LM2's entrance randomization mutates
        # both region connections and entrance logic strings — easier to
        # bypass randomization than to reverse it after the fact.
        return slot_data

    # -------------------------------------------------------------------------
    # AP ID maps (pure AP-facing)
    # -------------------------------------------------------------------------

    item_name_to_id: Dict[str, int] = {
        item_def.name: item_def.ap_id
        for item_def in ITEM_DEFS
    }
    item_name_to_id.update({
        name: BASE_ITEM_ID + item_id.value
        for name, item_id in ITEM_MAP.items()
    })
    # Pin progressives to their base IDs explicitly
    item_name_to_id["Progressive Whip"]    = BASE_ITEM_ID + ItemID.Whip1.value
    item_name_to_id["Progressive Shield"]  = BASE_ITEM_ID + ItemID.Shield1.value
    item_name_to_id["Progressive Beherit"] = BASE_ITEM_ID + ItemID.ProgressiveBeherit1.value
    item_name_to_id["Beherit"] = BASE_ITEM_ID + ItemID.Beherit.value

    # Pin multi-ID same-label families to a single AP ID.
    item_name_to_id["Ankh Jewel"] = BASE_ITEM_ID + ItemID.AnkhJewel.value
    item_name_to_id["Crystal Skull"] = BASE_ITEM_ID + ItemID.CrystalSkull.value
    item_name_to_id["Sacred Orb"] = BASE_ITEM_ID + ItemID.SacredOrb.value
    item_name_to_id["Sacred Orb (Bonus)"] = BASE_ITEM_ID + ItemID.SacredOrbBonus.value
    item_name_to_id["Kosugi Research Papers"] = BASE_ITEM_ID + ItemID.Research.value
    # Maps are not collapsed at this point.

    for _ankh_item_id, _ankh_specific_name in GUARDIAN_ANKHS_ITEMS.items():
        item_name_to_id[_ankh_specific_name] = BASE_ITEM_ID + _ankh_item_id.value

    # Register Coin/Weight filler items so the AP server can display their names
    for _filler_name, _filler_id in AP_FILLER:
        item_name_to_id[_filler_name] = BASE_ITEM_ID + _filler_id.value
    for _trap_name, _trap_id, _ in AP_TRAPS:
        item_name_to_id[_trap_name] = BASE_ITEM_ID + _trap_id.value

    location_name_to_id: Dict[str, int] = {
        AP_LOCATION_DEFS.get(loc_id, loc_def.name): loc_def.ap_id
        for loc_id, loc_def in LOCATION_DEFS.items()
        if loc_id not in LOGIC_FLAG_LOCATION_IDS
    }
    location_name_to_id.update({
        "[RANDO] Starting Shop 1": BASE_LOCATION_ID + LocationID.StartingShop1.value,
        "[RANDO] Starting Shop 2": BASE_LOCATION_ID + LocationID.StartingShop2.value,
        "[RANDO] Starting Shop 3": BASE_LOCATION_ID + LocationID.StartingShop3.value,
    })

    item_name_groups: Dict[str, set] = build_item_name_groups()
    location_name_groups: Dict[str, set] = build_location_name_groups()

    # -------------------------------------------------------------------------
    # Lifecycle
    # -------------------------------------------------------------------------

    def _max_cursed_chests(self) -> int:
        """Dynamic number of Chest-type locations eligible to be cursed for this world."""
        total = 86
        if self.options.costumesanity:
            total += 4
        if self.options.oannesanity:
            total += 1
        if self.options.costumesanity and self.options.oannesanity:
            total += 1
        return total

    def generate_early(self) -> None:
        """
        Called before any item or location creation.
        Resolve options that affect world structure.
        """
        super().generate_early()

        # Plando of a collapsed family ("Sacred Orb", "Crystal Skull (RoY)")
        # must name the pool's item, or it mints a duplicate instance.
        from .items import remap_plando_to_pool_names
        remap_plando_to_pool_names(self)

        ut_data = self._ut_passthrough()
        if ut_data is not None:
            # Universal Tracker regen: restore every option from slot_data
            # so anything downstream that reads self.options matches the
            # server. Uses Option.from_any to round-trip values produced by
            # Options.as_dict (which serializes to the option's "any" form).
            opts_dict = ut_data.get("options") or {}
            for key, value in opts_dict.items():
                current_opt = getattr(self.options, key, None)
                if current_opt is None:
                    continue
                try:
                    setattr(self.options, key, current_opt.from_any(value))
                except Exception:
                    pass
            # Use the resolved starting area/weapon from slot_data instead of
            # re-rolling — _choose_starting_area can use multiworld.random,
            # which would diverge from the server's RNG state.
            try:
                self.starting_area = AreaID(int(ut_data["starting_area"]))
            except (KeyError, ValueError, TypeError):
                self.starting_area = self._choose_starting_area()
            try:
                self.starting_weapon = ItemID(int(ut_data["starting_weapon"]))
            except (KeyError, ValueError, TypeError):
                self.starting_weapon = self._choose_starting_weapon()
        else:
            # Resolve starting area
            self.starting_area = self._choose_starting_area()

            # Resolve starting weapon
            self.starting_weapon = self._choose_starting_weapon()

        # DLC entrances may only be shuffled when Oannesanity is enabled.
        # Without Oannesanity the DLC areas contain no reachable locations
        # (see the DLC_AREA_IDS skip in create_items / build_location_pool),
        # so folding their entrances into the ER pool produces dead regions
        # and unsolvable seeds. Force the option off when the prerequisite
        # is missing rather than generate a broken world.
        if self.options.include_dlc_entrances and not self.options.oannesanity:
            logging.warning(
                f"[La-Mulana 2] {self.player_name}: 'Include DLC Entrances' requires "
                f"Oannesanity, which is disabled. Disabling DLC entrance shuffling."
            )
            self.options.include_dlc_entrances.value = 0

        # Insanity decouples the structural pools; with none enabled there is
        # nothing to decouple, and leaving it on would still flip CanWarp
        # (Warp to Start in logic) for a seed with vanilla entrances.
        if self.options.full_random_entrances.decoupled and not self._any_structural_er():
            logging.warning(
                f"[La-Mulana 2] {self.player_name}: 'Full Random Entrances: insanity' "
                f"needs at least one entrance pool enabled. Falling back to standard."
            )
            self.options.full_random_entrances.value = FullRandomEntrances.option_standard

        # Guardian Souls replace the kill count on soul gates. Without
        # random_dissonance the Corridor of Blood still needs the vanilla
        # guardian kills (Anu + the boss-held dissonance), so the option only
        # applies with random_dissonance on.
        if self.options.shuffle_guardian_souls and not self.options.random_dissonance:
            logging.warning(
                f"[La-Mulana 2] {self.player_name}: 'Shuffle Guardian Souls' requires "
                f"Random Dissonance, which is disabled. Disabling Guardian Souls."
            )
            self.options.shuffle_guardian_souls.value = 0

        # 'Standard' soul gate values mean "every gate keeps its vanilla cost",
        # which stops being achievable the moment the gates are shuffled.
        if (self.options.soul_gate_entrances
                and self.options.random_soul_gate_value
                == RandomSoulGateValue.option_standard):
            logging.warning(
                f"[La-Mulana 2] {self.player_name}: 'Random Soul Gate Value' is "
                f"set to standard, but shuffling the soul gate entrances re-pairs "
                f"the gates, so cannot guarantee vanilla cost. Set to 'shuffled'"
            )
            self.options.random_soul_gate_value.value = (
                RandomSoulGateValue.option_shuffled)

        # shop_placement=original pins the FDC to its vanilla slot, Bargain Duck
        # Shop 3 -- which sits in ValhallaMain, a backside area. require_fdc
        # gates backside areas behind the FDC, so the item would require itself
        # and strand everything behind it (measured: 54 locations unreachable
        # while holding every item in the game). Exempting just that area is not
        # enough either, because ER routes the approach through other backside
        # areas. So original shops and the backside requirement are mutually
        # exclusive; the shops win, since that is the option that pins the item.
        if (self.options.shop_placement == ShopPlacement.option_original
                and self.options.require_fdc):
            logging.warning(
                f"[La-Mulana 2] {self.player_name}: 'Shop Placement' is set to "
                f"original, which pins the Future Development Company inside a "
                f"backside area. Disabling 'Future Development Company in Logic'."
            )
            self.options.require_fdc.value = 0

        # Cursed Chests may target any Chest-type location, and the number of
        # those grows with Costumesanity / Oannesanity. The option's static
        # range_end is the absolute maximum (all sanities on); clamp the value
        # down to what this world actually contains so the request is honoured
        # exactly and slot_data reflects the real count.
        max_cursed = self._max_cursed_chests()
        if self.options.cursed_chests.value > max_cursed:
            logging.warning(
                f"[La-Mulana 2] {self.player_name}: 'Cursed Chests' "
                f"({self.options.cursed_chests.value}) exceeds the {max_cursed} chest "
                f"locations available with the current options; clamping to {max_cursed}."
            )
            self.options.cursed_chests.value = max_cursed

        # Add starting weapon to precollected items
        starting_weapon_name = self._get_weapon_name(self.starting_weapon)
        if starting_weapon_name:
            self.multiworld.push_precollected(
                create_item(self, starting_weapon_name)
            )

        apply_starting_inventory(self)

        # Resolve the victory condition (validates prereqs + clamps the
        # glossary-hunt count). Deterministic from options, so the UT regen
        # path re-derives the same result from restored options.
        self._resolve_goal()

        # The glossary_hunt goal begins with the Ruins Encyclopedia already in inventory.
        # _resolve_goal downgrades to beat_the_game when no glossanity category is enabled.
        from .options import Goal
        if self.goal == Goal.option_glossary_hunt:
            ruins_enc = create_item(self, "Ruins Encyclopedia")
            ruins_enc.classification = ItemClassification.progression
            self.multiworld.push_precollected(ruins_enc)

    def create_regions(self) -> None:
        regions = create_regions(self)
        self.regions_by_area_id = regions
        all_locations = create_locations(self)

        if self.starting_area != AreaID.VoD:
            all_locations.update(self._get_starting_shop_locations())

        # npc_entrances: NPC rooms + door spots, and re-home the NPC locations
        # into their rooms (npc_doors.py). Off: nothing changes.
        from .npc_doors import npc_enabled, create_npc_regions
        npc_events = (create_npc_regions(self, regions, all_locations)
                      if npc_enabled(self) else [])

        included_locations = {}

        for key, loc in all_locations.items():
            if not self._should_include_location(loc):
                continue

            region = getattr(loc, "npc_room_region", None) or regions[loc.parent_area]
            region.locations.append(loc)
            loc.parent_region = region

            # Missable one-time glossary spawns must never hold progression —
            # if the check despawns, the seed would be uncompletable.
            if loc.game_location_id in MISSABLE_LOCATION_IDS:
                loc.progress_type = LocationProgressType.EXCLUDED

            included_locations[key] = loc

        for npc_event in npc_events:
            npc_event.npc_room_region.locations.append(npc_event)
            npc_event.parent_region = npc_event.npc_room_region
            included_locations[npc_event.game_location_id] = npc_event

        self.locations = included_locations

    def create_item(self, name: str):
        # AP base hook used by plando_items (and create_filler).
        # Delegate to the module-level factory in items.py.
        return create_item(self, name)

    def create_items(self) -> None:
        """
        Create the item pool.
        Called by AP after create_regions, before setting rules.
        """
        self._debug_dump_settings()

        # Build the base item pool
        pool = build_item_pool(self)

        # Only as many Glossary ROMs as the goal actually needs stay
        # progression; the rest are filler.
        self._demote_surplus_glossary(pool)

        # Add pot filler items for whichever potsanity pools are enabled.
        pot_pool = (build_pot_filler_pool(self)
                    if potsanity_pools_enabled(self.options) else [])
        pool += pot_pool

        self._local_pot_items = self._take_local_share(
            pot_pool, self.options.local_potsanity_percentage.value)

        if self._local_pot_items:
            held = set(map(id, self._local_pot_items))
            pool = [i for i in pool if id(i) not in held]
            _log(f"[LOCAL] held back {len(self._local_pot_items)} pot item(s)")

        # Glossary ROMs are uniquely named, so when they are filler their
        # locality can be declared by name instead of pre-placed -- nothing
        # leaves the pool and AP's own fill keeps them home.
        self._name_local_glossary_share(pool)

        # Add items to multiworld's item pool
        self.multiworld.itempool += pool

    def _demote_surplus_glossary(self, pool: list) -> None:
        """Leave only as many Glossary ROMs progression as the goal needs.

        `has_group("Glossary", ...)` counts prog_items, so a filler ROM does not
        count toward the goal in AP logic -- which is exactly the point: the goal
        needs `glossary_hunt_count` of them, and every ROM beyond that was only
        making the fill's job harder. The surplus is whatever the count leaves
        over, and is empty when the count is the full available total.
        """
        from .options import Goal

        if getattr(self, "goal", None) != Goal.option_glossary_hunt:
            return  # ROMs are already filler for every other goal

        gloss_codes = {BASE_ITEM_ID + int(g) for g in GLOSSARY_ITEM_IDS}
        roms = [i for i in pool if i.code in gloss_codes]
        if not roms:
            return

        required = int(getattr(self, "glossary_hunt_count", 0))
        keep = min(len(roms), required)

        # Shuffle so it is not always the same entries that matter.
        order = list(roms)
        self.random.shuffle(order)
        for item in order[keep:]:
            item.classification = ItemClassification.filler

        demoted = len(order) - keep
        if demoted:
            _log(f"[GLOSSARY] {keep} of {len(roms)} ROM(s) kept progression for "
                 f"a goal of {required}; {demoted} demoted to filler")

    def _name_local_glossary_share(self, pool: list) -> None:
        """Name the share of glossary to be in local_items,
        and let the generic locality rules plus the ordinary fill do the rest. 
        Nothing is removed from the pool, so the progression fill
        keeps every slot it needs.

        Not usable in two cases, both handled in _place_local_sanity_items:
        - solo game (no local_items in a single world seed AP)
        - glossary_hunt (ROMs are progressive MacGuffins)
        """
        from .options import Goal

        if self.multiworld.players == 1:
            return
        if getattr(self, "goal", Goal.option_beat_the_game) == Goal.option_glossary_hunt:
            return

        pct = self.options.local_glossanity_percentage.value
        if pct <= 0:
            return

        gloss_codes = {BASE_ITEM_ID + int(g) for g in GLOSSARY_ITEM_IDS}
        share = self._take_local_share(
            [i for i in pool if i.code in gloss_codes], pct)
        if share:
            self.options.local_items.value.update(i.name for i in share)
            _log(f"[LOCAL] named {len(share)} glossary item(s) local")

    def _take_local_share(self, items: list, percentage: int) -> list:
        """Randomly pick `percentage`% of `items` to keep in our own world."""
        if not items or percentage <= 0:
            return []
        count = min(len(items), round(len(items) * percentage / 100))
        return self.random.sample(items, count) if count else []

    def set_rules(self) -> None:
        """
        Set access rules for locations and completion condition.
        This is THE critical method that makes AP understand LM2's logic.
        """
        # First, do any special pre-placements
        self.randomizer = LM2RandomizerCore(self)
        self.randomizer.setup_preplaced_items()

        # Set access rules using our logic trees
        set_rules(self)

    def pre_fill(self) -> None:
        mw = self.multiworld
        player = self.player

        # ── Post-ER logic + mantras ───────────────────────────────────
        # connect_entrances already ran _finalize_layout when it had a layout
        # to judge, so that a mantra seating failure could reroll ER instead of
        # aborting generation. This is the fallback for the paths that never
        # reach it: no entrance randomization at all, and the Universal Tracker
        # replay. There is nothing to reroll on those, so a seating failure
        # here really is terminal.
        if not getattr(self, "_post_er_applied", False):
            if not self._finalize_layout():
                # Nothing to reroll on this path, so the message has to name the
                # actual cause -- a shop stranding reported as a mantra failure
                # sends anyone debugging it to the wrong pass entirely.
                reason = getattr(self, "_finalize_reject_reason", None)
                if reason:
                    raise RuntimeError(
                        f"Generation failed with no entrance randomization to "
                        f"reroll: {reason}. Enable an entrance or soul gate "
                        f"shuffle, or change shop_placement."
                    )
                raise RuntimeError(
                    "Mantra placement (only_murals) could not find a reachable "
                    "mural for every mantra on this entrance layout."
                )

        # Safety net: every path has to end with the deferred shop items placed.
        # The Universal Tracker replay bypasses _finalize_layout, and nothing
        # downstream tolerates a shop slot that is still waiting for its item.
        # Returns immediately when there is nothing pending.
        self.randomizer.place_shop_items_post_er()

        # ── Orphaned locations ────────────────────────────────────────
        # ER may hand back a layout with a few locations permanently cut off
        # (allowed for minimal/items accessibility — see custom_structural_er).
        # Mark them EXCLUDED so the fill only ever drops filler there: AP's
        # accessibility sweep skips filler-holding locations, and progression
        # balancing shouldn't count slots nobody can open.
        self._mark_unreachable_excluded("post-ER")

        # ── POST-RULES DIAGNOSTIC ─────────────────────────────────────
        try:
            from .entrances import _build_omniscient_state
            from BaseClasses import CollectionState as CS
            state = _build_omniscient_state(self)
            if hasattr(state, 'stale'):
                state.stale[player] = True

            # Check location-level with omniscient state
            unreachable = []
            for loc in mw.get_locations(player):
                if loc.parent_region is None:
                    continue
                try:
                    if hasattr(loc, 'can_reach') and not loc.can_reach(state):
                        unreachable.append(loc.name)
                except Exception:
                    unreachable.append(loc.name)

            # Count sphere-0 (precollected only) — unfilled slots
            s0 = CS(mw)
            for it in mw.precollected_items[player]:
                s0.collect(it)
            if hasattr(s0, 'stale'):
                s0.stale[player] = True
            sphere0_total = 0
            sphere0_unfilled = 0
            for loc in mw.get_locations(player):
                if loc.parent_region is None:
                    continue
                try:
                    if hasattr(loc, 'can_reach') and loc.can_reach(s0):
                        sphere0_total += 1
                        if loc.item is None:
                            sphere0_unfilled += 1
                except Exception:
                    pass

            total = sum(1 for _ in mw.get_locations(player))
            if unreachable:
                _log(f"[ER-DIAG] POST-RULES: {len(unreachable)} locations FAIL "
                      f"omniscient check: {unreachable[:10]}")
            _log(f"[ER-DIAG] POST-RULES: {total} locs total, "
                  f"sphere-0: {sphere0_total} accessible / {sphere0_unfilled} unfilled")
        except Exception as e:
            _log(f"[ER-DIAG] diagnostic failed: {e}")

        # ── Local sanity filler ───────────────────────────────────────
        # Lock the held-back potsanity/glossanity share into our own pots and
        # glossary spots. Runs after ER and mantras so the location set is
        # final, and before the top-up below so the counts stay balanced.
        self._place_local_sanity_items()

        # ── Item/location balancing ───────────────────────────────────
        # Count fillable locations for this player
        # Top up filler by counting LM2 locations and LM2 items.
        all_locations = [
            loc for loc in mw.get_locations(player)
            if loc.player == player
        ]

        # Locations already holding one of OUR items (locked items + events).
        own_placed = [
            loc for loc in all_locations
            if loc.item is not None and loc.item.player == player
        ]

        # Our items still waiting in the pool.
        items = [
            item for item in mw.itempool
            if item.player == player
        ]

        missing = len(all_locations) - len(own_placed) - len(items)

        if missing > 0:
            # trap_percentage applies to this top-up only (see build_topup_filler).
            from .items import build_topup_filler
            for _ in range(missing):
                mw.itempool.append(build_topup_filler(self))

    def _mark_unreachable_excluded(self, tag: str) -> int:
        """Mark every unreachable, still-empty location as EXCLUDED.

        Keeps the fill from dropping progression somewhere nobody can open, and
        keeps progression balancing from counting those slots. EXCLUDED still
        accepts filler, which is what AP's accessibility sweep skips over.
        """
        orphans = getattr(self, "_structural_unreachable", None)
        if not orphans:
            return 0

        excluded = 0
        for loc in self.multiworld.get_locations(self.player):
            if loc.address is None or loc.name not in orphans:
                continue
            if loc.item is not None:
                continue  # already pre-filled; nothing left to exclude
            if loc.progress_type == LocationProgressType.EXCLUDED:
                continue
            loc.progress_type = LocationProgressType.EXCLUDED
            excluded += 1
        if excluded:
            _log(f"[ER] Marked {excluded} unreachable location(s) EXCLUDED ({tag})")
        return excluded

    def _place_local_sanity_items(self) -> None:
        """Place the shares that cannot be declared by name.

        * the potsanity share -- pot filler shares item names across many
          copies ("3 Bombs" x17), so local_items cannot express "64% of them"
          the way it can for the uniquely-named glossary ROMs.
        * the glossanity share under the glossary_hunt goal, where the ROMs
          are progression. Those go down the fill_restrictive path below,
          which sweeps for reachability; returning that many progression
          items to the pool instead measurably tightens the main fill.

        A solo seed with any other goal does no pre-placement at all.
        """
        from .options import Goal

        pot_items = getattr(self, "_local_pot_items", [])
        self._local_pot_items = []
        if pot_items:
            self._lock_into_own_locations(pot_items, "pot")

        gloss_pct = self.options.local_glossanity_percentage.value
        if (gloss_pct > 0
                and getattr(self, "goal", Goal.option_beat_the_game)
                == Goal.option_glossary_hunt):
            mw = self.multiworld
            gloss_codes = {BASE_ITEM_ID + int(g) for g in GLOSSARY_ITEM_IDS}
            candidates = [i for i in mw.itempool
                          if i.player == self.player and i.code in gloss_codes]
            gloss_items = self._take_local_share(candidates, gloss_pct)
            if gloss_items:
                held = set(map(id, gloss_items))
                mw.itempool[:] = [i for i in mw.itempool if id(i) not in held]
                self._lock_into_own_locations(gloss_items, "glossary")

    def _viable_local_spots(self, label: str, needed: int) -> list:
        """Free locations a pre-placed local share may use.

        Keeps part of sphere one out of reach of the filler share. That share
        is sampled uniformly over every free slot, so it scales with the world
        -- but sphere one does not. 
        """
        from BaseClasses import CollectionState

        mw = self.multiworld
        spots = [loc for loc in mw.get_locations(self.player)
                 if loc.address is not None and loc.item is None]

        start_state = CollectionState(mw)
        sphere_one = [loc for loc in spots if loc.can_reach(start_state)]
        reserved = set()
        if sphere_one:
            keep = min(len(sphere_one),
                       max(_LOCAL_FILL_SPHERE_ONE_RESERVE_MIN,
                           int(len(sphere_one)
                               * _LOCAL_FILL_SPHERE_ONE_RESERVE_FRACTION)))
            reserved = set(self.random.sample(sphere_one, keep))

        priority = self.options.priority_locations.value
        viable = [loc for loc in spots
                  if loc not in reserved and loc.name not in priority]

        if len(viable) < needed:
            # The share still has to go somewhere. Give back the unrestricted
            # list and let the overflow path trim whatever does not fit.
            _log(f"[LOCAL] {label}: only {len(viable)} viable spot(s) for "
                  f"{needed} item(s), ignoring the sphere-one reserve")
            return spots

        return viable

    def _lock_into_own_locations(self, items: list, label: str) -> None:
        mw = self.multiworld
        free = [loc for loc in mw.get_locations(self.player)
                if loc.address is not None and loc.item is None]
        # Only the filler branch needs the sphere-one reserve. The progression
        # branch below hands its items to fill_restrictive, and holding early
        # slots back from that pass measurably costs more than it saves.
        spots = (free if any(i.advancement for i in items)
                 else self._viable_local_spots(label, len(items)))

        if len(spots) < len(items):
            # One filler is built per included location, so there is always room
            # — but never place more than there is. The remainder goes back into
            # the pool to keep the item/location counts balanced.
            items, overflow = items[:len(spots)], items[len(spots):]
            mw.itempool.extend(overflow)
            _log(f"[LOCAL] {len(overflow)} {label} item(s) had no free spot")

        if any(i.advancement for i in items):
            # Glossary ROMs are progression under the glossary_hunt goal, so
            # they have to land somewhere actually reachable. fill_restrictive
            # sweeps for us; whatever it can't place safely returns to the pool.
            from Fill import fill_restrictive, sweep_from_pool
            state = sweep_from_pool(mw.state, list(mw.itempool))
            self.random.shuffle(spots)
            remaining = list(items)
            fill_restrictive(mw, state, spots, remaining, single_player_placement=True,
                             lock=True, allow_partial=True, name=f"LM2 local {label}")
            if remaining:
                mw.itempool.extend(remaining)
            placed = len(items) - len(remaining)
        else:
            for loc, item in zip(self.random.sample(spots, len(items)), items):
                loc.place_locked_item(item)
            placed = len(items)

        _log(f"[LOCAL] locked {placed}/{len(items)} {label} item(s) into own world")

    def connect_entrances(self) -> None:
        """
        AP lifecycle hook: called after create_regions/create_items, before set_rules.

        Structural ER and soul gate ER are run together in an outer retry loop.
        If soul gates cannot find a valid configuration for a given structural
        layout (some layouts are fundamentally incompatible), the entire
        structural layout is regenerated and both are retried.

        With mantra_placement=only_murals the same loop also has to own the
        post-ER logic passes and the mantra fill (_finalize_layout). Mantras
        can only be seated at murals, so some layouts have no valid seating at
        all -- and once we are past connect_entrances there is no way to ask
        for a different one, which is why that used to abort generation.
        Judging it here makes an unseatable layout just another reason to
        reroll.
        """
        self._post_er_applied = False
        ut_data = self._ut_passthrough()
        if ut_data is not None:
            # Universal Tracker regen: skip randomization, replay server's
            # exact layout from slot_data.
            self._apply_ut_layout(ut_data)
            self._apply_ut_post_er_logic(ut_data)
            return
        if self._is_ut_fake_gen():
            # UT's initial fake gen, before it has slot_data. The regen will
            # come next with the real layout; randomizing here just wastes
            # time and risks failing the retry budget.
            return

        opts = self.options
        # npc_entrances runs through the structural pass too. It is kept out of
        # _any_structural_er() on purpose: that also decides whether a pocket
        # starting area can be escaped, and NPC rooms are dead ends that never
        # reconnect a pocket.
        from .npc_doors import npc_enabled
        any_structural = self._any_structural_er() or npc_enabled(self)
        # Value-only soul gate pass: vanilla pairings, but values may
        # still need rewriting (random_soul_gate_value, include_nine_soul_gates,
        # or the random_dissonance Spiral Boat cost).
        sg_value_only = (not opts.soul_gate_entrances) and (
            opts.random_soul_gate_value
            or opts.include_nine_soul_gates
            or opts.random_dissonance
        )
        any_er = (any_structural
                   or opts.soul_gate_entrances
                   or sg_value_only)

        if not any_er:
            return

        OUTER_MAX = 10  # structural layout retries

        # Baseline for rollback: every logic string as it stands after
        # set_rules, before any ER or post-ER pass has stamped anything.
        # Restored at the top of each attempt so a rejected layout's soul gate
        # / FDC / AnkhCount clauses can't leak into the next one.
        from .entrances import (snapshot_logic_state, restore_logic_state,
                                snapshot_soul_gate_connections,
                                restore_soul_gate_connections)
        logic_baseline = snapshot_logic_state(self)
        # Soul gates sit outside the structural ER candidate pool, so a rejected
        # attempt leaves them wired to whatever the last SoulGateRandomizer did
        # and the next one adopts that as its "vanilla". restore_logic_state
        # only rewinds logic strings, not connections.
        soul_gate_baseline = snapshot_soul_gate_connections(self)

        for outer in range(OUTER_MAX):
            restore_logic_state(self, logic_baseline)
            restore_soul_gate_connections(self, soul_gate_baseline)

            # ── Structural ER ─────────────────────────────────────────────
            if any_structural:
                from .entrances import custom_structural_er
                try:
                    custom_structural_er(self)
                except RuntimeError as e:
                    if outer < OUTER_MAX - 1:
                        _log(f"[ER] Outer retry {outer + 1}: {e}")
                        continue
                    raise

            # ── Soul gate ER ──────────────────────────────────────────────
            if opts.soul_gate_entrances or sg_value_only:
                import random as _random
                from .entrances import SoulGateRandomizer, _validate_starting_cluster

                # Derive the per-attempt stream from this world's own Random.
                # multiworld.seed is shared by every slot in the room, so
                # Random(multiworld.seed + outer) handed every La-Mulana 2
                # player the identical soul gate draw.
                rng = _random.Random(self.random.getrandbits(64))

                all_entrances = [
                    e for region in self.multiworld.get_regions(self.player)
                    for e in region.exits
                    if hasattr(e, 'game_exit_id')
                ]
                sgr = SoulGateRandomizer(rng, all_entrances, self)
                if sgr.randomize():
                    # Soul gates inject GuardianKills(N) logic which can shrink
                    # the reachable sphere-0.  Revalidate the starting cluster
                    # to ensure it's still viable after soul gate placement.
                    cluster_ok, cluster_msg = _validate_starting_cluster(self)
                    if not cluster_ok:
                        _log(f"[ER] Outer retry {outer + 1}: starting cluster "
                              f"collapsed after soul gates ({cluster_msg}), "
                              f"regenerating...")
                        continue

                    self._sg_pairs = sgr.soul_gate_pairs

                    # Stamp the post-ER logic and seat the mantras. Only a
                    # only_murals seating failure can reject here.
                    if not self._finalize_layout():
                        _log(f"[ER] Outer retry {outer + 1}: no mural seating "
                              f"for every mantra on this layout, regenerating...")
                        continue

                    return  # success — layout is final and fully stamped
                else:
                    # Soul gates exhausted retries on this structural layout.
                    # Retry with a new structural layout (only meaningful
                    # when structural ER is in play; value-only failures
                    # don't depend on the structural layout).
                    if not any_structural:
                        raise RuntimeError(
                            "Soul gate value-only randomization failed.")
                    if outer < OUTER_MAX - 1:
                        _log(f"[ER] Outer retry {outer + 1}: structural layout "
                              f"incompatible with soul gates, regenerating...")
                    continue
            else:
                # No soul gates — structural ER alone decides the layout.
                if not self._finalize_layout():
                    _log(f"[ER] Outer retry {outer + 1}: no mural seating for "
                          f"every mantra on this layout, regenerating...")
                    continue
                return

        raise RuntimeError(
            f"Entrance randomization failed after {OUTER_MAX} full retries "
            f"(structural + soul gates + mantra seating)."
        )

    def _stranded_shop_progression(self) -> List[str]:
        """Shop slots holding progression this layout cannot reach.

        Only pre-placed shop items are judged: the pool is still unplaced here,
        so _sweep_reachability holds all of it and answers purely about the
        layout. Mantras are seated after this point and are checked separately.
        """
        from .entrances import _sweep_reachability
        pinned = [loc for loc in self.multiworld.get_locations(self.player)
                  if loc.address is not None and loc.item is not None
                  and loc.item.player == self.player
                  and loc.item.classification == ItemClassification.progression
                  and "Shop" in loc.name]
        if not pinned:
            return []
        dead = set(_sweep_reachability(self)[0])
        return [loc.name for loc in pinned if loc.name in dead]


    def _original_ankh_behind_nine(self) -> "str | None":
        """Validate the shop-pinned Ankh Jewels accessibility.

        `shop_placement: original` pins two Ankh Jewels into the Hiner shop,
        which sits in the Gate of Guidance and is logic-gated on Gate of Illusion,
        so both gates have to be reachable before a nine gate. Don't sweep them.

        Only rejects when EVERY pinned jewel is stranded.
        """
        from BaseClasses import CollectionState

        pinned = [loc for loc in self.multiworld.get_locations(self.player)
                  if loc.address is not None and loc.item is not None
                  and loc.item.player == self.player
                  and "Ankh Jewel" in loc.item.name]
        if not pinned:
            return None

        state = CollectionState(self.multiworld)
        for item in self.multiworld.precollected_items[self.player]:
            state.collect(item, True)
        for item in self.multiworld.itempool:
            if item.player == self.player:
                state.collect(item, True)
        if hasattr(state, "stale"):
            state.stale[self.player] = True

        pinned_set = set(pinned)
        seen: set = set()
        while True:
            sphere = [loc for loc in self.multiworld.get_locations(self.player)
                      if loc not in seen and loc.can_reach(state)]
            if not sphere:
                break
            for loc in sphere:
                seen.add(loc)
                if loc.item is not None and loc not in pinned_set:
                    state.collect(loc.item, True, loc)
            if hasattr(state, "stale"):
                state.stale[self.player] = True

        stranded = [loc.name for loc in pinned if loc not in seen]
        if len(stranded) == len(pinned):
            return ", ".join(stranded)
        return None

    def _finalize_layout(self) -> bool:
        """Stamp every pass that needs the final entrance graph, then seat the
        only_murals mantras.

        Returns False when the mantras cannot all be seated, which tells
        connect_entrances to reroll the layout. Everything stamped here is
        undone by restore_logic_state at the top of the next attempt, and
        place_mantras_post_er unwinds its own partial placements, so a
        rejected attempt leaves no trace.

        Order matches C# (MainViewModel: FixAnkhLogic() then FixFDCLogic(),
        both after PlaceEntrances()).
        """
        # Cleared per attempt so a rejection reason from an earlier layout
        # cannot leak into this one's error message.
        self._finalize_reject_reason = None

        # The UT replay already stamped the logic passes below from slot_data
        # (_apply_ut_post_er_logic).
        ut_stamped = getattr(self, "_ut_logic_applied", False)

        # Guardian ankh requirements: soul gates only carry their real
        # GuardianKills(N) once the gate values are assigned.
        if not ut_stamped:
            self.randomizer.fix_ankh_logic_post_er()

        # RequireFDC / RequireTotem gates: both the backside gate and the Tower
        # of Oannes checkpoint describe the area you arrive in, so they can only be
        # stamped once each exit's live destination is known. This has to
        # precede the mantra fill -- it can gate the approach to a backside
        # mural, and a seating decided without it would not survive.
        if not ut_stamped:
            self.randomizer.fix_fdc_logic_post_er()

        # Randomized shop contents, deferred out of set_rules so they are
        # assigned against the final entrance graph with reachability checks
        # (C# PlaceItems -> PlaceShopItems -> RandomiseWithChecks, which runs
        # after PlaceEntrances and the ankh/FDC fixes). Has to precede the
        # expensive-slot pick below, which reads each slot's item to skip
        # ammo and filler.
        self.randomizer.place_shop_items_post_er()

        # A pinned shop item can be stranded by the layout. `shop_placement:
        # original` puts two Ankh Jewels in the Gate of Guidance shop, one of
        # them behind GuardianKills(3); if either is unobtainable the cumulative
        # AnkhCount can never be met and the guardians behind it never open.
        # That surfaces much later, from Main.py, as "Could not access required
        # locations" -- so catch it here, while a layout can still be rerolled.
        budget = self._original_ankh_behind_nine()
        if budget:
            self._finalize_reject_reason = (
                f"every shop-pinned Ankh Jewel is behind guardian kills those "
                f"same jewels are needed to buy: {budget}"
            )
            _log(f"[ER] {self._finalize_reject_reason}, regenerating...")
            self.randomizer.unplace_shop_items_post_er()
            return False

        stranded = self._stranded_shop_progression()
        if stranded:
            self._finalize_reject_reason = (
                "shop placement pinned progression into locations this layout "
                f"cannot reach: {', '.join(stranded)}"
            )
            _log(f"[ER] {self._finalize_reject_reason}, regenerating...")
            self.randomizer.unplace_shop_items_post_er()
            return False

        # Expensive shop slot: the gate names CanReach(DSLMMain), so it can
        # only be judged once the entrance graph is final. Picks the slot and
        # stamps the logic; the price lands in _adjust_shop_prices() after fill.
        if not ut_stamped:
            self.randomizer.pick_expensive_shop_slot_post_er()

        # Indirect conditions: must follow every pass that appends to an
        # entrance's logic. AP evaluates entrance rules from inside
        # update_reachable_regions, so a rule calling CanReach(X) reads a
        # half-built reachable set; without registering X the connection is
        # never retried once X opens up and the sweep under-reports. The
        # registry is set-keyed, so repeating this across attempts is free.
        from .entrances import register_indirect_conditions
        _n_indirect = register_indirect_conditions(self)
        _log(f"[ER] Registered {_n_indirect} indirect conditions")

        if not self.randomizer.place_mantras_post_er():
            self.randomizer.unplace_shop_items_post_er()
            return False

        # Seating the mantras can seal the world: they leave the item pool, so
        # every CanChant gate now has to be earned at the mural holding it, and
        # a seating where those murals gate each other collapses the reachable set.
        from .entrances import _sweep_reachability
        placeable = [loc for loc in self.multiworld.get_locations(self.player)
                     if loc.address is not None]
        if placeable:
            dead = set(_sweep_reachability(self)[0])
            dead_frac = sum(1 for loc in placeable if loc.name in dead) / len(placeable)
            # 40% matches the partition tolerance the structural ER already allows.
            if dead_frac > 0.40:
                _log(f"[ER] Mantra seating left {dead_frac:.0%} of locations "
                      f"unreachable, regenerating...")
                self.randomizer.unplace_mantras_post_er()
                self.randomizer.unplace_shop_items_post_er()
                return False

        self._post_er_applied = True
        return True

    def generate_basic(self) -> None:
        """
        Called after set_rules, before AP's fill algorithm.
        This is where we can do final setup before AP fills items.
        """
        # Nothing needed here - AP will handle the fill
        pass

    def fill_hook(self, progitempool, usefulitempool, filleritempool,
                  fill_locations) -> None:
        """Order the glossary MacGuffins to the back of the progression pool.
        No-op for every other goal, where the ROMs are filler and never reach
        the progression pool.
        """
        gloss_codes = {BASE_ITEM_ID + int(g) for g in GLOSSARY_ITEM_IDS}
        mine = [item for item in progitempool
                if item.player == self.player and item.code in gloss_codes]
        if not mine:
            return
        held = set(map(id, mine))
        progitempool[:] = [item for item in progitempool
                           if id(item) not in held] + mine

    def post_fill(self) -> None:
        """
        Called after AP has filled all items.
        Do any post-processing here.
        """
        # Fix filler items with proper location type
        self.randomizer._fix_empty_locations()

        # Make certain items proguseful for supported trackers and clients.
        # (useful flag on a progression item does not change fill logic)
        # Ankh Jewels get the label normally; with shuffle_guardian_souls the
        # souls are what open the soul gates, so they take it instead.
        souls = bool(self.options.shuffle_guardian_souls)
        for item in self.multiworld.get_items():
            if not (item.player == self.player and item.advancement):
                continue
            if souls:
                key_item = item.name in GUARDIAN_SOUL_NAMES
            else:
                key_item = item.name.startswith("Ankh Jewel")
            if item.name in _PROGUSEFUL_NAMES or key_item:
                item.classification |= ItemClassification.useful

    def pre_output(self) -> None:
        # balance_multiworld_progression (Main.py) runs between post_fill
        # and pre_output and may swap items between players' locations.
        # Anything that snapshots loc.item must run here, after balancing,
        # but pre_output is still synchronous — mutations to loc.item are
        # visible to write_multidata in the thread pool that follows.
        if self.randomizer.shop_entries:
            self.randomizer._adjust_shop_prices()

        self.randomizer.precompute_filler_ids()

    def fill_slot_data(self) -> dict:
        """
        Return data to be sent to the client.
        This is used by the game client to apply the randomization.
        With the standalone BepInEx mod, this replaces the seed.lm2r file entirely.
        """
        # Collect shop entries (location, item, price multiplier)
        shop_entries = []
        for entry in self.randomizer.shop_entries:
            shop_entries.append({
                "location": int(entry.location_id),
                "item": int(entry.item_id),
                "price": entry.price_multiplier
            })

        # Full item placements (location -> item mapping)
        item_placements = [
            {"location": int(loc_id), "item": int(item_id)}
            for loc_id, item_id in self.randomizer.get_item_placements()
        ]

        # Shop placements with prices
        shop_placements = [
            {"location": int(loc_id), "item": int(item_id), "price": price}
            for loc_id, item_id, price in self.randomizer.get_shop_placements()
        ]

        # Display name per LocationID — same data as the lm2ap labels
        # section, sent here so the online path can also override the
        # vanilla BoxName (e.g. show "Ankh Jewel (Vritra)" instead of
        # the generic "Ankh Jewel").
        # Prefer the descriptive ITEM_MAP label (so e.g. a Map item
        # carries "Map (Roots of Yggdrasil)" rather than the generic
        # AP name "Map"); fall back to loc.item.name for foreign items
        # and anything not registered in ITEM_MAP.
        slot_location_labels: Dict[str, str] = {
            str(loc_id): name for loc_id, name in self._location_labels().items()
        }

        return {
            # Client warns on connect when the mod is older than this.
            "world_version": self.world_version.as_simple_string(),
            # Existing fields
            "starting_area": int(self.starting_area),
            "starting_weapon": int(self.starting_weapon),
            "goal": int(getattr(self, "goal", 0)),
            "glossary_hunt_count": int(getattr(self, "glossary_hunt_count", 0)),
            "starting_items": [int(item_id) for item_id in self.randomizer.get_starting_items()],
            "cursed_locations": [int(loc_id) for loc_id in self.randomizer.cursed_locations],
            "item_placements": item_placements,
            "shop_placements": shop_placements,
            "shop_entries": shop_entries,
            "entrance_pairs": self.randomizer.get_entrance_pairs(),
            "decoupled_entrances": int(self.options.full_random_entrances.decoupled),
            "npc_entrances": bool(self.options.npc_entrances),
            "npc_door_map": dict(getattr(self, "_npc_door_map", None) or {}),
            "soul_gate_pairs": self.randomizer.get_soul_gate_pairs(),

            # Seed header settings
            "random_dissonance": int(self.options.random_dissonance),
            "random_research": int(self.options.random_research),
            "required_guardians": int(self.options.required_guardians),
            "required_skulls": int(self.options.required_skulls),
            "remove_it_statue": int(self.options.remove_icefire_treetop_statue),
            "echidna": int(self.options.echidna_difficulty),
            "auto_scan_tablets": int(self.options.auto_scan),
            "greedy_charon": int(self.options.greedy_charon),
            "persistent_inventory": int(self.options.persistent_inventory),
            "logic_difficulty": int(self.options.logic_difficulty),
            "game_difficulty": int(self.options.game_difficulty),
            "costume_clip": int(self.options.costume_clip),
            "costumesanity": int(self.options.costumesanity),
            "dlc_item_logic": int(self.options.dlc_item_logic),
            "life_sigil_to_awaken_hom": int(self.options.life_sigil_to_awaken_hom),
            "auto_place_skull": int(self.options.auto_skulls),
            "starting_money": int(self.options.starting_money),
            "starting_weights": int(self.options.starting_weights),
            "item_chest_color": int(self.options.item_chest_color),
            "filler_chest_color": int(self.options.filler_chest_color),
            "ap_chest_color": int(self.options.ap_chest_color),

            # Client-side defaults (in-game title-screen buttons can override).
            # Missing key: indicators default ON, infinite ammo OFF.
            "unchecked_pot_indicators": int(self.options.unchecked_pot_indicators),
            "unchecked_glossary_indicators": int(self.options.unchecked_glossary_indicators),
            "infinite_starting_ammo": int(self.options.infinite_starting_ammo),

            # AP unique settings
            "guardian_specific_ankhs": int(self.options.guardian_specific_ankhs),
            # Guardian Souls: soul gates count souls received (ItemID 610-618)
            # instead of kills; a confirmed kill also sends its defeat check
            # (LocationID 314-322, see GUARDIAN_DEFEAT_LOCATIONS).
            "shuffle_guardian_souls": int(self.options.shuffle_guardian_souls),

            # Potsanity (partitioned) — mod just needs "active"; the pot_flag_map
            # is restricted to the pots whose pool is enabled.
            "potsanity": int(bool(potsanity_pools_enabled(self.options))),
            "pot_flag_map": {str(k): v for k, v in self._enabled_pot_flag_map().items()},

            # Glossanity (partitioned) — only the PLACED locations are live AP checks.
            # The flag map is restricted to entries whose category is enabled.
            "glossanity": int(bool(glossanity_pools_enabled(self.options))),
            "glossary_flag_map": {str(k): v for k, v in self._enabled_glossary_flag_map().items()},

            # Per-location display names — see comment above the dict build.
            "location_labels": slot_location_labels,

            # AP settings
            "death_link": int(self.options.death_link),
            "knockback_link": int(self.options.knockback_link),

            # Universal Tracker: full option dump so UT can re-run generation
            # without the player's YAML (ut_can_gen_without_yaml = True).
            # Read back in generate_early() via re_gen_passthrough.
            "options": self.options.as_dict(
                "accessibility",
                "goal", "glossary_hunt_count",
                "starting_area", "starting_weapon",
                "random_grail", "random_scanner", "random_codices", "random_fdc",
                "random_ring", "random_shell_horn", "random_maps_software",
                "mantra_placement", "shop_placement",
                "random_research", "remove_research", "replace_research_with_orbs", "remove_maps",
                "required_skulls", "remove_excess_skulls", "random_dissonance",
                "potsanity_low_value", "potsanity_high_value", "potsanity_shuriken",
                "potsanity_rolling_shuriken", "potsanity_earth_spear", "potsanity_flare",
                "potsanity_caltrops", "potsanity_chakram", "potsanity_bomb",
                "glossanity_freestanding", "glossanity_scannable",
                "glossanity_npc", "glossanity_enemy", "oannesanity", "costumesanity",
                "required_guardians", "shuffle_guardian_souls", "guardian_specific_ankhs", "logic_difficulty",
                "game_difficulty",
                "echidna_difficulty", "costume_clip", "require_fdc", "require_totem",
                "dlc_item_logic", "life_sigil_to_awaken_hom",
                "remove_icefire_treetop_statue", "random_cursed_chests", "cursed_chests",
                "horizontal_entrances", "vertical_entrances", "gate_entrances",
                "unique_transitions", "full_random_entrances", "prevent_area_loops",
                "include_dlc_entrances", "npc_entrances",
                "soul_gate_entrances", "include_nine_soul_gates", "random_soul_gate_value",
                "random_soul_gate_value_pool",
                "auto_scan", "auto_skulls", "greedy_charon", "persistent_inventory",
                "starting_money", "starting_weights",
                "item_chest_color", "filler_chest_color", "ap_chest_color",
                "unchecked_pot_indicators", "unchecked_glossary_indicators",
                "infinite_starting_ammo",
                "write_seed_file", "death_link", "knockback_link",
            ),
        }

    def write_spoiler(self, spoiler_handle):
        """Write spoiler log information."""
        spoiler_data = self.get_spoiler_log_data()
        
        # Write header
        spoiler_handle.write(f"\nLa-Mulana 2 Randomizer Spoiler Log\n")
        spoiler_handle.write(f"=" * 80 + "\n")
        spoiler_handle.write(f"Seed: {spoiler_data['seed']}\n")
        spoiler_handle.write(f"Player: {spoiler_data['player']}\n\n")
        
        # Write settings
        spoiler_handle.write(f"Settings:\n")
        spoiler_handle.write(f"-" * 40 + "\n")
        spoiler_handle.write(f"Starting Area: {spoiler_data['starting_area']}\n")
        spoiler_handle.write(f"Starting Weapon: {spoiler_data['starting_weapon']}\n")
        spoiler_handle.write(f"Starting Items: {', '.join(spoiler_data['starting_items']) if spoiler_data['starting_items'] else 'None'}\n\n")
        
        # Write cursed locations
        if spoiler_data['cursed_locations']:
            spoiler_handle.write(f"Cursed Locations ({len(spoiler_data['cursed_locations'])}):\n")
            spoiler_handle.write(f"-" * 40 + "\n")
            for loc in sorted(spoiler_data['cursed_locations']):
                spoiler_handle.write(f"  {loc}\n")
            spoiler_handle.write("\n")
        
        # Write entrances  
        exit_name: Dict[int, str] = {}
        for e in self.multiworld.get_entrances(self.player):
            if hasattr(e, "game_exit_id"):
                try:
                    exit_name[int(e.game_exit_id)] = e.name
                except Exception:
                    pass

        def _exit_label(x: int) -> str:
            return exit_name.get(int(x), f"Exit {int(x)}")

        # ----------------------------------------------------------------------
        # Entrances (original-rando style)
        # ----------------------------------------------------------------------
        if spoiler_data["entrances"]:
            if self.options.full_random_entrances.decoupled:
                spoiler_handle.write('Entrances (decoupled, one-way: "from": "arrives at"):\n')
            else:
                spoiler_handle.write('Entrances:\n')
            spoiler_handle.write('-' * 40 + '\n')

            # spoiler_data["entrances"] is List[Tuple[int,int]]
            pairs = sorted(spoiler_data["entrances"], key=lambda p: (_exit_label(p[0]), _exit_label(p[1])))

            for a, b in pairs:
                spoiler_handle.write(f'  "{_exit_label(a)}": "{_exit_label(b)}"\n')
            spoiler_handle.write("\n")

        # ----------------------------------------------------------------------
        # NPC doors (npc_entrances): one line per direction
        # ----------------------------------------------------------------------
        npc_map = getattr(self, "_npc_door_map", None) or {}
        if npc_map:
            from .npc_doors import token_label
            spoiler_handle.write('NPC Doors ("from": "arrives at"):\n')
            spoiler_handle.write('-' * 40 + '\n')
            lines = sorted((token_label(self, a), token_label(self, b))
                           for a, b in npc_map.items())
            for a, b in lines:
                spoiler_handle.write(f'  "{a}": "{b}"\n')
            spoiler_handle.write("\n")

        # ----------------------------------------------------------------------
        # Soul Gates (grouped by soul amount, original-rando style)
        # ----------------------------------------------------------------------
        if spoiler_data["soul_gates"]:
            spoiler_handle.write('Soul Gates:\n')
            spoiler_handle.write('-' * 40 + '\n')

            # spoiler_data["soul_gates"] is List[Tuple[int,int,int]] -> (gate1, gate2, souls)
            by_cost: Dict[int, List[Tuple[int, int]]] = {}
            for g1, g2, cost in spoiler_data["soul_gates"]:
                by_cost.setdefault(int(cost), []).append((int(g1), int(g2)))

            for cost in sorted(by_cost.keys()):
                spoiler_handle.write(f'  "{cost}":\n')
                # Print both directions like the original JSON mapping
                for g1, g2 in sorted(by_cost[cost], key=lambda p: (_exit_label(p[0]), _exit_label(p[1]))):
                    spoiler_handle.write(f'    "{_exit_label(g1)}": "{_exit_label(g2)}"\n')
                    spoiler_handle.write(f'    "{_exit_label(g2)}": "{_exit_label(g1)}"\n')
            spoiler_handle.write("\n")

        # Write all locations
        spoiler_handle.write(f"\nAll Locations:\n")
        spoiler_handle.write(f"=" * 80 + "\n")
        
        all_locations = []
        for loc in self.multiworld.get_locations(self.player):
            if loc.item and loc.item.player == self.player and hasattr(loc, 'game_location_id'):
                all_locations.append((loc.game_location_id.value, loc.name, loc.item.name))
        
        # Sort by LocationID
        all_locations.sort(key=lambda x: x[0])
        
        for _, loc_name, item_name in all_locations:
            spoiler_handle.write(f"{loc_name:40} -> {item_name}\n")

    def get_spoiler_log_data(self) -> dict:
        """Collect spoiler log data."""
        return {
            "seed": self.multiworld.seed,
            "player": self.player,
            "starting_area": self.starting_area.name if hasattr(self.starting_area, 'name') else str(self.starting_area),
            "starting_weapon": self._get_weapon_name(self.starting_weapon),
            "starting_items": [item.name for item in self.multiworld.precollected_items[self.player]],
            "cursed_locations": [loc.name for loc in self.multiworld.get_locations(self.player) if hasattr(loc, 'game_location_id') and loc.game_location_id in self.randomizer.cursed_locations],
            "entrances": self.randomizer.get_entrance_pairs(),
            "soul_gates": self.randomizer.get_soul_gate_pairs()
        }
    
    # -------------------------------------------------------------------------

    def generate_output(self, output_directory: str) -> None:
        if self._is_ut_fake_gen():
            return

        if self.options.write_seed_file:
            import os
            import json
            import zipfile
            import tempfile
            import Utils

            mw = self.multiworld
            player = self.player

            manifest = {
            "game": "La-Mulana 2",
            "player": player,
            "patch_file_ending": ".zip"
            }

            output_path = os.path.join(
                output_directory,
                f"AP-{mw.seed_name}-P{player}-{mw.get_file_safe_player_name(player)}_{Utils.__version__}.zip"
            )

            item_placements = self.randomizer.get_item_placements()

            with tempfile.TemporaryDirectory() as tmpdir:
                lm2r_path = os.path.join(tmpdir, "seed.lm2r")
                lm2ap_path = os.path.join(tmpdir, "seed.lm2ap")

                # Legacy LM2 randomizer seed (chests/shops/entrances/soul gates).
                # Pot placements are stripped inside write_seed_file so the
                # original-rando mod can still parse this file.
                write_seed_file(
                    path=lm2r_path,
                    starting_weapon=self.randomizer.starting_weapon,
                    starting_area=self.randomizer.starting_area,
                    settings=self.options,
                    starting_items=self.randomizer.get_starting_items(),
                    item_placements=item_placements,
                    shop_placements=self.randomizer.get_shop_placements(),
                    cursed_locations=self.randomizer.get_cursed_locations(),
                    entrance_pairs=self.randomizer.get_entrance_pairs(),
                    soul_gate_pairs=self.randomizer.get_soul_gate_pairs(),
                )

                # AP-extended companion: AP-only settings, pot placements,
                # and pot LocationID -> in-game potFlagNo map. Pot data is
                # only meaningful when potsanity is enabled, but settings
                # are always worth carrying for solo replay.
                # Same helpers fill_slot_data uses, so an offline replay of a
                # seed sees exactly what the online client is handed.
                write_ap_seed_file(
                    path=lm2ap_path,
                    settings=self.options,
                    item_placements=item_placements,
                    pot_flag_map=self._enabled_pot_flag_map(),
                    glossary_flag_map=self._enabled_glossary_flag_map(),
                    location_labels=self._location_labels(),
                    goal=int(getattr(self, "goal", 0)),
                    glossary_hunt_count=int(getattr(self, "glossary_hunt_count", 0)),
                    own_placeholder_items=self.randomizer.get_own_placeholder_items(),
                )

                # Package both seed files plus manifest into the AP zip
                with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED, True, 9) as output_zip:
                    output_zip.write(lm2r_path, arcname="seed.lm2r")
                    output_zip.write(lm2ap_path, arcname="seed.lm2ap")
                    output_zip.writestr(
                        "archipelago.json",
                        json.dumps(manifest).encode("utf-8")
                    )

    # =============================================================================
    # Helpers
    # =============================================================================

    def _enabled_pot_flag_map(self) -> Dict[int, int]:
        """LocationID -> in-game potFlagNo, restricted to enabled potsanity pools."""
        enabled = potsanity_pools_enabled(self.options)
        return {
            int(k): int(v) for k, v in POT_FLAG_MAP.items()
            if POT_POOL_BY_LOC.get(k) in enabled
        }

    def _enabled_glossary_flag_map(self) -> Dict[int, int]:
        """LocationID -> sheet-20 book flagNo, restricted to enabled glossanity categories."""
        return {
            int(k): int(v) for k, v in GLOSSARY_FLAG_MAP.items()
            if k in GLOSSARY_ITEM_IDS and glossary_is_shuffled(self.options, k)
        }

    def _location_labels(self) -> Dict[int, str]:
        """
        Display name per LocationID — captures every filled location (own +
        foreign) so the C# mod can label items in offline mode and so
        guardian-specific Ankh names survive in place of the vanilla BoxName.

        See _label_for_location for the ITEM_MAP-first / loc.item.name
        fallback rationale.
        """
        labels: Dict[int, str] = {}
        for loc in self.multiworld.get_filled_locations(self.player):
            if not hasattr(loc, "game_location_id"):
                continue
            if loc.item is None:
                continue
            labels[int(loc.game_location_id)] = self._label_for_location(loc)
        return labels

    def _label_for_location(self, loc) -> str:
        """
        Player-facing label for the item at this location.

        The item's AP name. Own items all come from items.make_item, which
        gives the name and code that belong together (area-specific Maps,
        guardian-specific Ankh Jewels, collapsed "Sacred Orb"), so this is
        exactly what the server prints online -- offline (where these labels
        are the only naming source) reads the same. Foreign items carry their
        own world's name. test_item_shape guards the name/code agreement.
        """
        return loc.item.name

    def _should_include_location(self, loc) -> bool:
        """Determine if a location should be included in the pool."""

        if self.starting_area == AreaID.VoD and "Starting Shop" in loc.name:
            return False

        # Skip pot locations whose content pool's potsanity toggle is off
        if loc.location_type == LocationType.Pot:
            pool = POT_POOL_BY_LOC.get(loc.game_location_id)
            if pool is None or not getattr(self.options, f"potsanity_{pool}"):
                return False

        # Skip glossary locations whose category's glossanity toggle is off
        if loc.location_type == LocationType.Glossary:
            cat = GLOSSARY_POOLS_BY_ID.get(int(loc.game_location_id))
            if cat is None or not getattr(self.options, f"glossanity_{cat}"):
                return False

        # Skip DLC locations unless the player opts in
        if loc.game_location_id in DLC_LOCATION_IDS and not self.options.oannesanity:
            return False

        # Skip every location in a DLC region (Spring in the Sky / Tower of
        # Oannes / Bailey / Eden) unless oannesanity — covers DLC minibosses
        # (logic-flag events) and any chest/glossary in those areas. Without
        # the DLC there is no reachable path into these regions.
        if loc.parent_area in DLC_AREA_IDS and not self.options.oannesanity:
            return False

        # Guardian "Obliterated" checks only exist with shuffle_guardian_souls
        # (one per soul in the pool).
        if (loc.game_location_id in GUARDIAN_DEFEAT_LOCATION_IDS
                and not self.options.shuffle_guardian_souls):
            return False

        # Skip costume closets unless costumesanity is on. (Fish Suit is also in
        # DLC_LOCATION_IDS above, so it additionally requires oannesanity.)
        if loc.game_location_id in COSTUME_LOCATION_IDS and not self.options.costumesanity:
            return False

        return True

    def _get_starting_shop_locations(self):
        """Create and return starting shop locations specific to this player's starting area."""
        shops = {}
        starting_shop_names = ["[RANDO] Starting Shop 1", "[RANDO] Starting Shop 2", "[RANDO] Starting Shop 3"]
        starting_shop_ids = [LocationID.StartingShop1, LocationID.StartingShop2, LocationID.StartingShop3]
        
        for name, loc_id in zip(starting_shop_names, starting_shop_ids):
            ap_id = BASE_LOCATION_ID + loc_id.value
            
            loc_def = LM2LocationDef(
                name=name,
                game_id=loc_id,
                location_type=LocationType.Shop,
                logic="True",
                tricky_logic=None,
                minimal_logic=None,
                parent_area=self.starting_area,
                ap_id=ap_id,
            )
            
            shops[loc_id] = LM2Location(self, loc_def)
            
        return shops

    # =============================================================================
    # Universal Tracker helpers
    # =============================================================================

    def explain_rule(self, dest_name: str, state):
        """/explain <location, region or entrance>
        Shows the La-Mulana 2 logic behind it: each rule is green when met and
        red when not, with [have/need] counts for count rules. Locations also
        list the area gate and every way into their parent region."""
        from .explain import explain_rule
        return explain_rule(self, dest_name, state)

    def explain_path(self, entrance, state):
        from .explain import explain_path
        return explain_path(self, entrance, state)

    def explain_spot(self, location, state):
        from .explain import explain_spot
        return explain_spot(self, location, state)

    def _ut_passthrough(self) -> "dict | None":
        rgp = getattr(self.multiworld, "re_gen_passthrough", None)
        if not rgp:
            return None
        return rgp.get(self.game)

    def _is_ut_fake_gen(self) -> bool:
        return getattr(self.multiworld, "generation_is_fake", False)

    def _apply_ut_layout(self, slot_data: dict) -> None:
        """Apply server-provided entrance + soul-gate layout (UT regen path).

        Bypasses the randomized custom_structural_er / SoulGateRandomizer flow:
        we already know the exact pairings from slot_data, so we just replay
        them onto the freshly-created (vanilla-connected) regions.
        """
        from .ids import ExitID
        from .entrances import (
            EntrancePair, SoulGatePair, SoulGateRandomizer,
        )

        all_entrances = [
            e for region in self.multiworld.get_regions(self.player)
            for e in region.exits
            if hasattr(e, "game_exit_id")
        ]
        entrances_by_id = {int(e.game_exit_id): e for e in all_entrances}

        # ── Structural entrance pairs ─────────────────────────────────
        # Coupled: _er_pairs holds ONE tuple per logical pair and both
        # directions are rewired here (mirrors entrances._apply_pairings).
        # Decoupled (Insanity): each tuple is one-way, only the source moves.
        decoupled = bool(slot_data.get("decoupled_entrances", 0))
        er_pairs_raw = slot_data.get("entrance_pairs") or []
        applied_er: list = []
        for raw in er_pairs_raw:
            try:
                from_id = int(raw[0])
                to_id = int(raw[1])
            except (TypeError, ValueError, IndexError):
                continue
            e_from = entrances_by_id.get(from_id)
            e_to = entrances_by_id.get(to_id)
            if e_from is None or e_to is None:
                continue
            # Disconnect from current (vanilla) targets first.
            for e in ((e_from,) if decoupled else (e_from, e_to)):
                if e.connected_region is not None:
                    try:
                        e.connected_region.entrances.remove(e)
                    except ValueError:
                        pass
                    e.connected_region = None
            e_from.connect(e_to.parent_region)
            if not decoupled:
                e_to.connect(e_from.parent_region)
            applied_er.append(EntrancePair(
                from_exit=e_from.game_exit_id,
                to_exit=e_to.game_exit_id,
            ))
        self._er_pairs = applied_er

        # ── NPC door map (npc_entrances) ──────────────────────────────
        # Already one-way and already lists both directions of coupled pairs,
        # so every entry is replayed as-is.
        npc_map = slot_data.get("npc_door_map") or {}
        if npc_map and getattr(self, "npc_room_regions", None):
            from .npc_doors import resolve_entrance, ROOM_TOKEN_PREFIX
            for src_tok, dst_tok in npc_map.items():
                src = resolve_entrance(self, src_tok)
                if src is None:
                    continue
                if dst_tok.startswith(ROOM_TOKEN_PREFIX):
                    dst_region = self.npc_room_regions.get(
                        dst_tok[len(ROOM_TOKEN_PREFIX):])
                else:
                    dst = resolve_entrance(self, dst_tok)
                    dst_region = dst.parent_region if dst is not None else None
                if dst_region is None:
                    continue
                src.disconnect()
                src.connect(dst_region)
            self._npc_door_map = dict(npc_map)

        # ── Soul gate pairs ───────────────────────────────────────────
        # Two distinct server behaviours, replayed differently:
        #
        #  * Structural (soul_gate_entrances ON): gates were physically
        #    re-paired, so we must swap regions and re-inject cross-gate
        #    logic via _apply_gate_pair — same as the speculative path.
        #
        #  * Value-only (soul_gate_entrances OFF, but random_dissonance /
        #    random_soul_gate_value / include_nine): gates keep their
        #    vanilla destinations and vanilla logic from World.json; the
        #    server only rewrote the GuardianKills(N) literal. Calling
        #    _apply_gate_pair here would wrongly swap regions and append
        #    duplicate / partner clauses, so we override the literal only.
        sg_pairs_raw = slot_data.get("soul_gate_pairs") or []
        sgr = SoulGateRandomizer(rng=None, entrances=all_entrances, world=self)
        structural_sg = bool(self.options.soul_gate_entrances)
        applied_sg: list = []
        for raw in sg_pairs_raw:
            try:
                gate1_id = int(raw[0])
                gate2_id = int(raw[1])
                soul_amount = int(raw[2])
            except (TypeError, ValueError, IndexError):
                continue
            gate1 = entrances_by_id.get(gate1_id)
            gate2 = entrances_by_id.get(gate2_id)
            if gate1 is None or gate2 is None:
                continue
            if structural_sg:
                # Match the server's force_override condition (entrances.py:2482).
                is_nine_pair = (
                    gate1.game_exit_id == ExitID.f03GateN9
                    or gate2.game_exit_id == ExitID.f03GateN9
                )
                force_override = bool(self.options.random_dissonance) and is_nine_pair
                sgr._apply_gate_pair(
                    gate1, gate2, soul_amount,
                    swap_regions=True,
                    force_override=force_override,
                )
            else:
                # Value-only: gates already sit on their vanilla pairing
                # with vanilla logic; just rewrite the kill cost. Net logic
                # is equivalent to the server's (Setting(Random Soul Gates)
                # is False here, so the vanilla "or Setting(...)" branch is
                # dead and the GuardianKills literal alone governs access).
                sgr._override_guardian_kills(gate1, soul_amount)
                sgr._override_guardian_kills(gate2, soul_amount)
            applied_sg.append(SoulGatePair(
                gate1=gate1.game_exit_id,
                gate2=gate2.game_exit_id,
                soul_amount=soul_amount,
            ))
        self._sg_pairs = applied_sg

    def _apply_ut_post_er_logic(self, slot_data: dict) -> None:
        """Stamp the post-ER logic passes onto the replayed UT layout.

        A real generation stamps these in _finalize_layout, which the UT regen
        only reaches through pre_fill -- and UT stops after generate_basic, so
        without this its graph misses the RequireFDC / RequireTotem gates
        and the ankh grouping, and shows those checks in logic too early.

        Only the logic stamps are replayed. Shop and mantra placement are left
        out: UT reads received items from the server, not from locations. The
        expensive shop slot is a random pick, so it is read back from
        slot_data instead of re-rolled.
        """
        self.randomizer.fix_ankh_logic_post_er()
        self.randomizer.fix_fdc_logic_post_er()

        expensive_mult = self.randomizer.EXPENSIVE_SHOP_PRICE // 10
        for entry in slot_data.get("shop_entries") or []:
            if entry.get("price") != expensive_mult:
                continue
            try:
                loc_id = LocationID(int(entry["location"]))
            except (KeyError, TypeError, ValueError):
                continue
            loc = self.randomizer.locations.get(loc_id)
            if loc is not None:
                loc.append_logic_string(self.randomizer.EXPENSIVE_SHOP_LOGIC)
                self.randomizer.expensive_shop_location = loc_id

        from .entrances import register_indirect_conditions
        register_indirect_conditions(self)

        # pre_fill must not stamp these a second time if UT ever runs it.
        self._ut_logic_applied = True

    def _available_glossary_count(self) -> int:
        """Number of Glossary ROM entries that will actually be shuffled, given
        the enabled Glossanity categories (and Oannesanity for DLC glossary),
        so the glossary-hunt count can be clamped to something achievable."""
        return sum(1 for gid in GLOSSARY_ITEM_IDS
                   if glossary_is_shuffled(self.options, gid))

    def _resolve_goal(self) -> None:
        """Resolve and validate the goal option.

        Sets self.goal (int, possibly downgraded to beat_the_game) and
        self.glossary_hunt_count (int, clamped to the achievable glossary
        count; 0 when the goal isn't glossary_hunt). Both are echoed into
        slot_data so the client knows which victory condition to send.
        """
        from .options import Goal
        goal = self.options.goal.value
        self.glossary_hunt_count = 0

        if goal == Goal.option_beat_the_dlc and not self.options.oannesanity:
            logging.warning(
                f"[La-Mulana 2] {self.player_name}: goal 'beat_the_dlc' requires "
                f"Oannesanity, which is disabled. Falling back to 'beat_the_game'."
            )
            goal = Goal.option_beat_the_game
        elif goal == Goal.option_glossary_hunt:
            available = self._available_glossary_count()
            if available <= 0:
                logging.warning(
                    f"[La-Mulana 2] {self.player_name}: goal 'glossary_hunt' requires "
                    f"at least one Glossanity category, but none are enabled. "
                    f"Falling back to 'beat_the_game'."
                )
                goal = Goal.option_beat_the_game
            else:
                requested = self.options.glossary_hunt_count.value
                self.glossary_hunt_count = min(requested, available)
                if self.glossary_hunt_count < requested:
                    logging.warning(
                        f"[La-Mulana 2] {self.player_name}: glossary_hunt_count "
                        f"{requested} exceeds the {available} Glossary entries "
                        f"shuffled by the enabled Glossanity options. "
                        f"Lowered to {self.glossary_hunt_count}."
                    )

        self.goal = goal

    def _any_structural_er(self) -> bool:
        """True when some pool of ordinary exits is being shuffled."""
        opts = self.options
        return bool(opts.horizontal_entrances
                    or opts.vertical_entrances
                    or opts.gate_entrances
                    or opts.unique_transitions)

    def _starting_area_block_reason(self, area_value: int) -> "str | None":
        """Why this starting area cannot be used, or None if it can."""
        prereqs = _STARTING_AREA_PREREQS.get(area_value, ())
        if not all(getattr(self.options, name).value for name in prereqs):
            return "requires entrance options that are disabled"

        if area_value in _POCKET_STARTING_AREAS and not self._any_structural_er():
            if self.options.soul_gate_entrances:
                # The shuffle reconnects the pocket reliably -- but only while
                # the [9] gates stay out of the pool.
                if self.options.include_nine_soul_gates:
                    return ("cannot be escaped reliably when the soul gate "
                            "shuffle includes the [9] gates")
            elif self.options.shop_placement == ShopPlacement.option_original:
                # No shuffle at all, and original shops pin Pepper outside the pocket. 
                return ("cannot be escaped with original shop placement and no "
                        "entrance or soul gate randomization")

        return None

    def _starting_area_prereqs_met(self, area_value: int) -> bool:
        return self._starting_area_block_reason(area_value) is None

    def _choose_starting_area(self) -> AreaID:
        """Resolve the chosen starting area, re-rolling uniformly across valid
        areas if the picked one's entrance prerequisites aren't satisfied."""
        chosen = self.options.starting_area.value
        reason = self._starting_area_block_reason(chosen)
        if reason is None:
            return _STARTING_AREA_MAP[chosen]

        chosen_name = StartingArea.name_lookup[chosen]
        valid = [v for v in _STARTING_AREA_MAP if self._starting_area_prereqs_met(v)]
        if valid:
            rerolled = self.random.choice(valid)
            logging.warning(
                f"[La-Mulana 2] {self.player_name}: starting area '{chosen_name}' "
                f"{reason}. Re-rolled to '{StartingArea.name_lookup[rerolled]}'."
            )
            return _STARTING_AREA_MAP[rerolled]

        logging.warning(
            f"[La-Mulana 2] {self.player_name}: no valid starting area available with the "
            f"current entrance options. Falling back to Village of Departure."
        )
        return AreaID.VoD

    # -------------------------------------------------------------------------

    def _choose_starting_weapon(self) -> ItemID:
        """Resolve the chosen starting weapon."""
        return _STARTING_WEAPON_MAP[self.options.starting_weapon.value]

    def _get_weapon_name(self, weapon_id: ItemID) -> str:
        """Get the name of a weapon from its ID."""
        weapon_map = {
            ItemID.Whip1: "Progressive Whip",
            ItemID.Knife: "Knife",
            ItemID.Rapier: "Rapier",
            ItemID.Axe: "Axe",
            ItemID.Katana: "Katana",
            ItemID.Shuriken: "Shuriken",
            ItemID.RollingShuriken: "Rolling Shuriken",
            ItemID.EarthSpear: "Earth Spear",
            ItemID.Flare: "Flare Gun",
            ItemID.Caltrops: "Caltrops",
            ItemID.Chakram: "Chakram",
            ItemID.Bomb: "Bomb",
            ItemID.Pistol: "Pistol",
            ItemID.ClaydollSuit: "Claydoll Suit",
        }
        return weapon_map.get(weapon_id, "Progressive Whip")

    def get_filler_item_name(self) -> str:
        """
        Called by AP when it needs to generate a filler item for this world.
        We use our FILLER_DISTRIBUTION to ensure that even 'extra' items 
        added by the server follow our intended rarity (e.g. rare 100 Coins).
        """
        # Create a weighted list of names to pick from
        # e.g. ["1 Coin", "1 Coin", "10 Coins", "10 Coins", "10 Coins" ...]
        weights = [name for name, count in FILLER_DISTRIBUTION for _ in range(count)]
        
        # self.random is the seed-synced random provided by AutoWorld
        return self.random.choice(weights)

    def _debug_dump_settings(self):
        opts = self.options

        def opt(name):
            return getattr(opts, name).value if hasattr(getattr(opts, name), "value") else getattr(opts, name)

        _log("\n========== LM2 AP DEBUG: SEED SETTINGS ==========")

        # --- Starting Info ---
        _log("[START]")
        _log(f"  Starting Area: {getattr(self, 'starting_area', 'UNKNOWN')}")
        _log(f"  Starting Weapon: {getattr(self, 'starting_weapon', 'UNKNOWN')}")

        # If you track starting inventory explicitly
        starting_items = getattr(self, "starting_items", [])
        if starting_items:
            _log(f"  Starting Items: {[item.name for item in starting_items]}")
        else:
            _log("  Starting Items: None/Not yet assigned")

        # --- Core Options ---
        _log("\n[CORE OPTIONS]")
        _log(f"  Accessibility: {opt('accessibility')}")
        _log(f"  Progression Balancing: {opt('progression_balancing')}")
        _log(f"  Logic Difficulty: {opt('logic_difficulty')}")
        _log(f"  Game Difficulty: {opt('game_difficulty')}")
        _log(f"  Guardian Specific Ankhs: {opt('guardian_specific_ankhs')}")

        # --- Shops ---
        _log("\n[SHOPS]")
        _log(f"  Shop Placement: {opt('shop_placement')}")

        # --- Mantras ---
        _log("\n[MANTRAS]")
        _log(f"  Mantra Placement: {opt('mantra_placement')}")

        # --- Item Pool ---
        _log("\n[ITEM POOL]")
        _log(f"  Random Research: {opt('random_research')}")
        _log(f"  Remove Research: {opt('remove_research')}")
        _log(f"  Research to Sacred Orbs: {opt('replace_research_with_orbs')}")
        _log(f"  Remove Maps: {opt('remove_maps')}")
        _log(f"  Random Dissonance: {opt('random_dissonance')}")
        _log(f"  Required Guardians: {opt('required_guardians')}")
        _log(f"  Shuffle Guardian Souls: {opt('shuffle_guardian_souls')}")
        _log(f"  Required Skulls: {opt('required_skulls')}")

        # --- Entrance Randomization ---
        _log("\n[ENTRANCE RANDOMIZER]")
        _log(f"  Horizontal Entrances: {opt('horizontal_entrances')}")
        _log(f"  Vertical Entrances: {opt('vertical_entrances')}")
        _log(f"  Gate Entrances: {opt('gate_entrances')}")
        _log(f"  Unique Transitions: {opt('unique_transitions')}")
        _log(f"  Soul Gate Entrances: {opt('soul_gate_entrances')}")
        _log(f"  Include 9 Gates: {opt('include_nine_soul_gates')}")
        _log(f"  Random Soul Gate Values: {opts.random_soul_gate_value.current_key}")
        _log(f"  Random Soul Gate Value Pool: {opts.random_soul_gate_value_pool.current_key}")
        _log(f"  Full Random Entrances: {opt('full_random_entrances')}")
        _log(f"  Prevent Area Loops: {opt('prevent_area_loops')}")

        # --- QoL ---
        _log("\n[QOL]")
        _log(f"  Auto Scan: {opt('auto_scan')}")
        _log(f"  Auto Skulls: {opt('auto_skulls')}")
        _log(f"  Greedy Charon: {opt('greedy_charon')}")
        _log(f"  Persistent Inventory: {opt('persistent_inventory')}")
        _log(f"  Starting Money: {opt('starting_money')}")
        _log(f"  Starting Weights: {opt('starting_weights')}")

        _log("================================================\n")