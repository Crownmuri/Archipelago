"""
Universal Tracker /explain support.

LM2 access rules are compiled closures (see logic_tree.LogicNode.compile), so
UT has nothing to introspect. Instead the world exposes UT's optional hooks
(explain_rule / explain_path / explain_spot, wired in __init__.py), and this
module renders the World.json logic tree behind a location or entrance as
JSON message parts: every leaf rule is coloured green (met) or red (not met)
against the tracker's current state, with item counts for count rules.

Anything carrying a ``_logic_tree`` (LM2Location, LM2Entrance, the shared NPC
room entrances) is explainable; anything else returns [] so UT falls back to
its default output.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Optional

from .logic.logic_data import BEHERIT_NAMES, SHIELD_LEVELS, WHIP_LEVELS
from .logic.logic_tree import AndNode, LogicNode, OrNode, RuleNode, beherit_count

if TYPE_CHECKING:
    from BaseClasses import CollectionState, Entrance, Location, Region

JSONPart = Dict[str, Any]

_TRUE_COLOR = "green"
_FALSE_COLOR = "red"


def _bool_part(value: bool) -> JSONPart:
    return {"type": "color", "color": _TRUE_COLOR if value else _FALSE_COLOR,
            "text": str(bool(value))}


def _text(text: str) -> JSONPart:
    return {"type": "text", "text": text}


# ---------- leaf evaluation ----------

def _eval_rule(node: RuleNode, world, state, cache: Dict[int, bool]) -> bool:
    key = id(node)
    if key not in cache:
        try:
            cache[key] = bool(node.compile(world)(state))
        except Exception:
            # A rule that can't be evaluated outside generation shouldn't take
            # the whole explanation down with it.
            cache[key] = False
    return cache[key]


def _count_hint(node: RuleNode, world, state) -> str:
    """'[have/need]' for count-style rules, '' otherwise."""
    name, args = node.name, node.args
    player = world.player
    try:
        if name == "OrbCount":
            return f" [{state.count('Sacred Orb', player)}/{int(args[0])}]"
        if name == "SkullCount":
            return f" [{state.count('Crystal Skull', player)}/{int(args[0])}]"
        if name == "Dissonance":
            need = int(args[0]) if args else 0
            have = state.count("Dissonance", player)
            beh = beherit_count(state, player)
            return f" [{have}/{need}, Beherit {beh}/{need + 1}]"
        if name in ("AnkhCount", "GuardianKills"):
            from .logic.player_state import get_cached_adapter
            adapter = get_cached_adapter(state, player, world.multiworld, world.options)
            item = "Ankh Jewel" if name == "AnkhCount" else "Guardians"
            have = adapter._collected_items.get(item, 0)
            return f" [{have}/{int(args[0])}]"
        if name == "Has" and args:
            item = args[0]
            if item in WHIP_LEVELS:
                return f" [Progressive Whip {state.count('Progressive Whip', player)}/{WHIP_LEVELS[item]}]"
            if item in SHIELD_LEVELS:
                return f" [Progressive Shield {state.count('Progressive Shield', player)}/{SHIELD_LEVELS[item]}]"
            if item in BEHERIT_NAMES:
                return f" [Beherit {beherit_count(state, player)}/1]"
    except Exception:
        pass
    return ""


# ---------- tree rendering ----------

def _flatten(node: LogicNode, kind: type) -> List[LogicNode]:
    """Collapse a left/right chain of the same operator into one operand list."""
    if isinstance(node, kind):
        return _flatten(node.left, kind) + _flatten(node.right, kind)
    return [node]


def _evaluate(node: LogicNode, world, state, cache: Dict[int, bool]) -> bool:
    if isinstance(node, RuleNode):
        return _eval_rule(node, world, state, cache)
    if isinstance(node, AndNode):
        return all(_evaluate(n, world, state, cache) for n in _flatten(node, AndNode))
    if isinstance(node, OrNode):
        return any(_evaluate(n, world, state, cache) for n in _flatten(node, OrNode))
    return False


def _render(node: LogicNode, world, state, cache: Dict[int, bool],
            parenthesise: bool = False) -> List[JSONPart]:
    if isinstance(node, RuleNode):
        ok = _eval_rule(node, world, state, cache)
        return [{"type": "color", "color": _TRUE_COLOR if ok else _FALSE_COLOR,
                 "text": node.rule + _count_hint(node, world, state)}]

    kind = AndNode if isinstance(node, AndNode) else OrNode
    joiner = " and " if kind is AndNode else " or "
    parts: List[JSONPart] = []
    if parenthesise:
        parts.append(_text("("))
    for i, child in enumerate(_flatten(node, kind)):
        if i:
            parts.append(_text(joiner))
        # Always bracket a nested operator group so precedence is unambiguous.
        parts.extend(_render(child, world, state, cache,
                             parenthesise=not isinstance(child, RuleNode)))
    if parenthesise:
        parts.append(_text(")"))
    return parts


def explain_tree(tree: LogicNode, world, state) -> List[JSONPart]:
    return _render(tree, world, state, {})


# ---------- gate (parent-area) check ----------

def _gate_region(obj, world) -> "Optional[Region]":
    """The region LM2's can_access checks before the rule itself, if any."""
    gate = getattr(obj, "gate_region", None)
    if gate is not None:
        return gate
    if getattr(obj, "bypass_parent_gate", False):
        return None
    area = getattr(obj, "parent_area", None)
    if area is None:
        return None
    return (getattr(world, "regions_by_area_id", None) or {}).get(area)


def _gate_parts(obj, world, state) -> List[JSONPart]:
    region = _gate_region(obj, world)
    if region is None:
        return []
    return [_text("    Area "), {"type": "color", "color": "blue", "text": region.name},
            _text(" reachable: "), _bool_part(region.can_reach(state))]


# ---------- per-object explanations ----------

def _rule_line(obj, world, state) -> List[JSONPart]:
    tree = getattr(obj, "_logic_tree", None)
    if tree is None:
        return [_text("    Rule: "), _bool_part(obj.access_rule(state))]
    return [_text("    Rule: ")] + explain_tree(tree, world, state)


def explain_location(location: "Location", world, state) -> List[List[JSONPart]]:
    messages: List[List[JSONPart]] = [[
        {"type": "color", "color": "green", "text": location.name},
        _text(" accessible: "), _bool_part(location.can_reach(state)),
    ]]
    gate = _gate_parts(location, world, state)
    if gate:
        messages.append(gate)
    messages.append(_rule_line(location, world, state))
    if location.parent_region is not None:
        messages.extend(explain_region(location.parent_region, world, state))
    return messages


def explain_entrance_line(entrance: "Entrance", world, state, indent: str = "    ") -> List[List[JSONPart]]:
    src = entrance.parent_region
    head: List[JSONPart] = [_text(indent)]
    if src is not None:
        head += [{"type": "color", "color": "blue", "text": src.name},
                 _text(" ("), _bool_part(src.can_reach(state)), _text(")"), _text(" via ")]
    head += [{"type": "color", "color": "yellow", "text": entrance.name},
             _text(": "), _bool_part(entrance.can_reach(state))]
    lines = [head]
    gate = _gate_parts(entrance, world, state)
    # The gate is usually the entrance's own parent region; only worth showing
    # when it differs (NPC pockets, borrowed parent areas).
    if gate and _gate_region(entrance, world) is not src:
        lines.append([_text(indent)] + gate)
    tree = getattr(entrance, "_logic_tree", None)
    if tree is not None:
        lines.append([_text(indent + "    ")] + explain_tree(tree, world, state))
    return lines


def explain_region(region: "Region", world, state) -> List[List[JSONPart]]:
    messages: List[List[JSONPart]] = [[
        _text("Region "), {"type": "color", "color": "blue", "text": region.name},
        _text(" reachable: "), _bool_part(region.can_reach(state)),
    ]]
    entrances = [e for e in region.entrances if e.parent_region is not None]
    if not entrances:
        messages.append([_text("    (no entrances)")])
    for entrance in entrances:
        messages.extend(explain_entrance_line(entrance, world, state))
    return messages


# ---------- UT hook bodies ----------

def explain_rule(world, dest_name: str, state) -> List[List[JSONPart]]:
    from Utils import get_intended_text

    player = world.player
    mw = world.multiworld
    locations = {loc.name: loc for loc in mw.get_locations(player)}
    regions = {r.name: r for r in mw.get_regions(player)}
    entrances = {e.name: e for e in mw.get_entrances(player)}

    if not dest_name:
        return []
    result, usable, _ = get_intended_text(dest_name, set(locations) | set(regions) | set(entrances))
    if not usable:
        # Let UT print its own "did you mean" response.
        return []

    if result in locations:
        return explain_location(locations[result], world, state)
    if result in regions:
        return explain_region(regions[result], world, state)
    return explain_entrance_line(entrances[result], world, state, indent="")


def explain_path(world, entrance: "Entrance", state) -> List[JSONPart]:
    tree = getattr(entrance, "_logic_tree", None)
    if tree is None:
        return []
    return ([{"type": "color", "color": "blue", "text": entrance.name}, _text(":\n    ")]
            + explain_tree(tree, world, state))


def explain_spot(world, location: "Location", state) -> List[JSONPart]:
    tree = getattr(location, "_logic_tree", None)
    if tree is None:
        return []
    return ([_text("->"), {"type": "color", "color": "green", "text": location.name},
             _text(":\n    ")] + explain_tree(tree, world, state))
