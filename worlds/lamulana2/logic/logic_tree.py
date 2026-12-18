# logic/logic_tree.py
# Port of LogicTree.cs
from __future__ import annotations
import re
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Callable

import weakref

from .logic_tokens import Token, TokenType, LogicTokeniser
from .logic_data import (
    SETTING_OVERRIDES, EXPLICIT_SETTINGS,
    WHIP_LEVELS, SHIELD_LEVELS, BEHERIT_NAMES,
    WORLD_LEVEL_TALLY, WORLD_LEVEL_THRESHOLDS, WORLD_LEVEL_WATCHER_AREAS, world_level_steps,
)
from .logic_shunting_yard import LogicShuntingYard

if TYPE_CHECKING:
    from BaseClasses import CollectionState


class LogicTreeError(Exception):
    pass


# ---------- AST Nodes ----------

class LogicNode(ABC):
    @abstractmethod
    def evaluate(self, player_state) -> bool:
        pass

    @abstractmethod
    def compile(self, world) -> "Callable[[CollectionState], bool]":
        """
        Compile this node into a native Python closure.
        The closure takes an AP CollectionState and returns bool.
        Rules that are static w.r.t. options are pre-evaluated into constants.
        Rules requiring live collection data use state.has()/state.count() directly
        where possible, and fall back to a cached PlayerStateAdapter for the rest.
        """
        pass


# ---------- Module-level helpers for compile() ----------

def _make_adapter_rule(
    name: str,
    args: list[str],
    world,
) -> "Callable[[CollectionState], bool]":
    """
    Fallback: evaluate via a cached PlayerStateAdapter.
    The adapter is rebuilt only when the player's prog_items count changes,
    so it is constructed at most once per sphere step rather than once per check.
    """
    player = world.player
    multiworld_ref = weakref.ref(world.multiworld)
    options = world.options

    def rule(state: "CollectionState") -> bool:
        from .player_state import get_cached_adapter
        multiworld = multiworld_ref()
        if multiworld is None:
            return False
        adapter = get_cached_adapter(state, player, multiworld, options)
        return adapter.evaluate_rule(name, args)

    return rule


def _can_reach_compiled(area_name: str, world) -> "Callable[[CollectionState], bool]":
    """
    Compile a CanReach(area) rule into a direct region lookup.
    Lazily resolves the Region object on first call so it is safe to call
    during location construction (before regions_by_area_id is fully built).
    """
    from ..ids import AreaID

    normalized = re.sub(r'\s+', '', area_name)
    try:
        area_id = AreaID[normalized]
    except KeyError:
        return _can_reach_pocket_compiled(normalized, world)

    player = world.player
    # Use weakref to avoid preventing GC of the World/MultiWorld.
    # The region is lazily resolved and cached once found.
    world_ref = weakref.ref(world)
    _region_cache: list = [None]  # mutable cell to cache the resolved Region

    def rule(state: "CollectionState") -> bool:
        region = _region_cache[0]
        if region is None:
            w = world_ref()
            if w is None:
                return False
            regions_by_area = getattr(w, 'regions_by_area_id', None)
            if not regions_by_area or area_id not in regions_by_area:
                return False
            region = regions_by_area[area_id]
            _region_cache[0] = region
        return state.can_reach(region, "Region", player)

    return rule


def _can_reach_pocket_compiled(pocket_id: str, world) -> "Callable[[CollectionState], bool]":
    """
    CanReach(<NPC pocket ID>), e.g. CanReach(DSLMStars). Pockets are not AreaIDs
    and only exist with npc_entrances on (world.npc_pocket_regions, built in
    npc_doors.create_npc_regions); an unknown name stays False, as before.
    """
    player = world.player
    world_ref = weakref.ref(world)

    def rule(state: "CollectionState") -> bool:
        w = world_ref()
        region = (getattr(w, "npc_pocket_regions", None) or {}).get(pocket_id) if w else None
        return region is not None and state.can_reach(region, "Region", player)

    return rule


# ---------- RuleNode ----------

def beherit_count(state, player: int) -> int:
    return sum(state.count(n, player) for n in BEHERIT_NAMES)


class RuleNode(LogicNode):
    __slots__ = ("rule", "name", "args")

    def __init__(self, rule: str):
        self.rule = rule  # e.g. "Has(Mjolnir)"
        # Parse once. The rule string never changes, but evaluate() is driven
        # by the guardian flood-fill and used to re-run _parse_rule -- a
        # character scan plus split plus strips -- on every single call.
        self.name, self.args = self._parse_rule(rule)

    def evaluate(self, player_state) -> bool:
        return player_state.evaluate_rule(self.name, self.args)

    def compile(self, world) -> "Callable[[CollectionState], bool]":  # noqa: C901
        name, args = self.name, self.args
        player = world.player
        options = world.options

        # ── Static / option-only rules (pre-evaluated to a constant) ──────────

        if name == "True":
            return lambda state: True

        if name == "False":
            return lambda state: False

        if name == "Setting":
            setting_name = args[0] if args else ""
            # Delegate to a lightweight inline evaluation so we don't need
            # the full adapter just to read an option value.
            result = _eval_setting(setting_name, options)
            return lambda state, r=result: r

        if name == "Start":
            area_name = args[0] if args else ""
            from ..ids import AreaID
            norm = re.sub(r'\s+', '', area_name)
            try:
                target = AreaID[norm]
            except KeyError:
                return lambda state: False
            starting_area = getattr(world, 'starting_area', None)
            result = (starting_area == target)
            return lambda state, r=result: r

        if name == "Glitch":
            glitch_name = args[0] if args else ""
            if glitch_name == "Costume Clip":
                if not options.costume_clip:
                    return lambda state: False
                # Without Costumesanity the player always has costumes to clip with.
                if not options.costumesanity:
                    return lambda state: True
                # With Costumesanity, need to have found at least one wearable costume.
                from ..ids import COSTUME_CLIP_ITEMS
                return lambda state, cs=COSTUME_CLIP_ITEMS, p=player: (
                    any(state.has(c, p) for c in cs)
                )
            return lambda state: False

        if name == "HasMap":
            if options.remove_maps:
                return lambda state: True
            item = args[0] if args else ""
            return lambda state, i=item, p=player: state.has(i, p)

        if name == "HasResearch":
            if options.remove_research:
                return lambda state: True
            item = args[0] if args else ""
            return lambda state, i=item, p=player: state.has(i, p)

        # ── Direct state.has() / state.count() rules ──────────────────────────

        if name in ("Has", "IsDead", "PuzzleFinished"):
            item = args[0] if args else ""

            # DLC item (Fish Suit) traversal checks are gated by DLC Item Logic.
            # Only the Has() spelling is remapped; IsDead/PuzzleFinished and the
            # Costume Clip set use real possession.
            if name == "Has" and item == "Fish Suit":
                if not options.dlc_item_logic:
                    return lambda state: False
                # Obtainable only when it's actually a randomized item
                # (Oannesanity + Costumesanity); otherwise assumed from the start.
                if options.oannesanity and options.costumesanity:
                    return lambda state, p=player: state.has("Fish Suit", p)
                return lambda state: True

            if name == "Has" and item in BEHERIT_NAMES:
                return lambda state, p=player: beherit_count(state, p) >= 1

            # Progressive Whip
            if "Whip" in item:
                level = WHIP_LEVELS.get(item, 0)
                if level:
                    return lambda state, l=level, p=player: (
                        state.count("Progressive Whip", p) >= l
                    )

            # Progressive Shield
            shield_levels = SHIELD_LEVELS
            if item in shield_levels:
                level = shield_levels[item]
                return lambda state, l=level, p=player: (
                    state.count("Progressive Shield", p) >= l
                )

            # Ammo items require the starting-weapon ammo check in the adapter
            if item.endswith("Ammo"):
                return _make_adapter_rule(name, args, world)

            # Plain item
            return lambda state, i=item, p=player: state.has(i, p)

        if name == "OrbCount":
            n = int(args[0])
            return lambda state, required=n, p=player: (
                state.count("Sacred Orb", p) >= required
            )

        if name == "SkullCount":
            n = int(args[0])
            if options.remove_excess_skulls:
                cap = (
                    options.required_skulls.value
                    if hasattr(options.required_skulls, "value")
                    else int(options.required_skulls)
                )
                return lambda state, required=n, c=cap, p=player: (
                    min(state.count("Crystal Skull", p), c) >= required
                )
            return lambda state, required=n, p=player: (
                state.count("Crystal Skull", p) >= required
            )

        if name == "AnkhCount":
            n = int(args[0])
            # When guardian_specific_ankhs is OFF, generic pool counter suffices.
            if not getattr(options, "guardian_specific_ankhs", False):
                return lambda state, required=n, p=player: (
                    state.count("Ankh Jewel", p) >= required
                )
            # ON: softlock check just needs at least 1 — adapter handles it.
            return _make_adapter_rule(name, args, world)

        if name == "Dissonance":
            n = int(args[0]) if args else 0
            # C# parity: Dissonance count OR Progressive Beherit >= n+1
            return lambda state, required=n, p=player: (
                state.count("Dissonance", p) >= required
                or beherit_count(state, p) >= (required + 1)
            )

        if name == "CanChant":
            mantra = args[0] if args else ""
            return lambda state, m=mantra, p=player: (
                state.has("Djed Pillar", p)
                and state.has("Mantra", p)
                and state.has(m, p)
            )

        # ── Region reachability (no adapter needed) ───────────────────────────

        if name == "CanReach":
            area_name = args[0] if args else ""
            return _can_reach_compiled(area_name, world)

        if name == "WorldLevel":
            # G_Difficulty >= n; see WORLD_LEVEL_* in logic_data. Uses CanReach,
            # so an entrance rule using it needs indirect conditions registered.
            steps = world_level_steps(int(args[0]), int(options.game_difficulty))
            if steps is None:
                return lambda state: False
            if steps == 0:
                return lambda state: True
            required = WORLD_LEVEL_THRESHOLDS[steps - 1]
            watchers = [_can_reach_compiled(a, world) for a in WORLD_LEVEL_WATCHER_AREAS]
            return lambda state, r=required, w=watchers, p=player: (
                sum(state.count(i, p) * v for i, v in WORLD_LEVEL_TALLY.items()) >= r
                and any(reach(state) for reach in w)
            )

        if name == "CanSpinCorridor":
            # Has(Progressive Beherit) and Dissonance(1)
            return lambda state, p=player: (
                beherit_count(state, p) >= 1
                and (state.count("Dissonance", p) >= 1
                     or beherit_count(state, p) >= 2)
            )

        if name == "CanSealCorridor":
            # The corridor seals at any of the backside sealer rooms once all
            # six dissonance are held. The CanReach half is safe on entrance
            # rules (the SpiralGate exit) because register_indirect_conditions
            # re-queues the entrance when one of _CAN_SEAL_CORRIDOR_AREAS opens.
            # With random_dissonance the guardian count is NOT part of the seal:
            # RequiredGuardians lives on the Spiral Boat soul gate instead (see
            # SoulGateRandomizer), so Heimdall opens as soon as the dissonance
            # are in. Vanilla dissonance keeps the base game's Anu requirement.
            from ..entrances import _CAN_SEAL_CORRIDOR_AREAS
            reach_rules = [_can_reach_compiled(a, world)
                           for a in _CAN_SEAL_CORRIDOR_AREAS]
            need_anu = not options.random_dissonance
            return lambda state, p=player, rr=reach_rules, anu=need_anu: (
                (state.count("Dissonance", p) >= 6
                 or beherit_count(state, p) >= 7)
                and beherit_count(state, p) >= 1
                and (not anu or state.has("Anu", p))
                and any(r(state) for r in rr)
            )

        # ── Everything else → cached adapter ─────────────────────────────────

        return _make_adapter_rule(name, args, world)

    @staticmethod
    def _parse_rule(rule: str) -> tuple[str, list[str]]:
        """
        Parses 'RuleName(arg1,arg2,...)' with correct nested-paren handling.
        Fixes the original rstrip(')') bug that mangled 'Ankh Jewel (Fafnir)'.
        """
        if "(" not in rule:
            return rule, []

        paren_idx = rule.index("(")
        name = rule[:paren_idx]
        depth = 0
        content_start = paren_idx + 1
        content_end = len(rule)

        for i in range(paren_idx, len(rule)):
            c = rule[i]
            if c == "(":
                depth += 1
                if depth == 1:
                    content_start = i + 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    content_end = i
                    break

        content = rule[content_start:content_end].strip()
        if not content:
            return name, []
        return name, [arg.strip() for arg in content.split(",")]

    def __repr__(self):
        return f"Rule({self.rule})"


# ---------- AndNode ----------

class AndNode(LogicNode):
    def __init__(self, left: LogicNode, right: LogicNode):
        self.left = left
        self.right = right

    def evaluate(self, player_state) -> bool:
        return self.left.evaluate(player_state) and self.right.evaluate(player_state)

    def compile(self, world) -> "Callable[[CollectionState], bool]":
        left = self.left.compile(world)
        right = self.right.compile(world)
        return lambda state: left(state) and right(state)

    def __repr__(self):
        return f"And({self.left}, {self.right})"


# ---------- OrNode ----------

class OrNode(LogicNode):
    def __init__(self, left: LogicNode, right: LogicNode):
        self.left = left
        self.right = right

    def evaluate(self, player_state) -> bool:
        return self.left.evaluate(player_state) or self.right.evaluate(player_state)

    def compile(self, world) -> "Callable[[CollectionState], bool]":
        left = self.left.compile(world)
        right = self.right.compile(world)
        return lambda state: left(state) or right(state)

    def __repr__(self):
        return f"Or({self.left}, {self.right})"


# ---------- LogicTree Builder ----------

class LogicTree:
    """
    Faithful port of LogicTree.cs
    """

    @staticmethod
    def parse(expr: str | list[Token]) -> LogicNode:
        if isinstance(expr, str):
            tokens = LogicTokeniser(expr).tokenise()
        else:
            tokens = expr

        rpn = LogicShuntingYard(tokens).to_rpn()
        stack: list[LogicNode] = []

        for token in rpn:
            if token.type == TokenType.RULE:
                stack.append(RuleNode(token.value))
                continue

            if token.type in (TokenType.AND, TokenType.OR):
                if len(stack) < 2:
                    raise LogicTreeError("Invalid logic expression")

                right = stack.pop()
                left = stack.pop()

                if token.type == TokenType.AND:
                    stack.append(AndNode(left, right))
                else:
                    stack.append(OrNode(left, right))
                continue

            raise LogicTreeError(f"Unexpected token in RPN: {token.type}")

        if len(stack) != 1:
            raise LogicTreeError("Invalid logic expression")

        return stack[0]


# ---------- Setting evaluation helper (options-only, no state needed) ----------

def _eval_setting(setting_name: str, options) -> bool:
    """
    Mirrors the logic in PlayerStateAdapter._setting() but operates purely
    on options so the result can be pre-computed at compile time.
    """
    handler = EXPLICIT_SETTINGS.get(setting_name)
    if handler is not None:
        try:
            return bool(handler(options))
        except AttributeError:
            return False

    key = SETTING_OVERRIDES.get(
        setting_name,
        re.sub(r'(?<!^)(?=[A-Z])', '_', setting_name).lower(),
    )

    if not hasattr(options, key):
        return False

    value = getattr(options, key)
    raw = value.value if hasattr(value, "value") else value

    if key == "logic_difficulty":
        return raw == 2

    return bool(raw)