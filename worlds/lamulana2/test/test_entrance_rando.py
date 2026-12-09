from .bases import LM2TestBase


class TestHorizontalEntrances(LM2TestBase):
    options = {
        "horizontal_entrances": True,
    }


class TestVerticalEntrances(LM2TestBase):
    options = {
        "vertical_entrances": True,
    }


class TestGateEntrances(LM2TestBase):
    options = {
        "gate_entrances": True,
    }


class TestAllEntranceTypes(LM2TestBase):
    options = {
        "horizontal_entrances": True,
        "vertical_entrances": True,
        "gate_entrances": True,
        "unique_transitions": True,
        "soul_gate_entrances": True,
    }


class TestFullRandomEntrances(LM2TestBase):
    options = {
        "full_random_entrances": True,
    }


class TestFullRandomWithLoopPrevention(LM2TestBase):
    options = {
        "full_random_entrances": True,
        "prevent_area_loops": True,
    }


class TestInsanityEntrances(LM2TestBase):
    """Decoupled ER: one-way assignments over the mixed pool."""
    options = {
        "horizontal_entrances": True,
        "vertical_entrances": True,
        "gate_entrances": True,
        "unique_transitions": True,
        "full_random_entrances": "insanity",
    }

    def test_assignment_is_one_way_permutation(self):
        from ..entrances import ARRIVAL_ONLY_EXITS
        pairs = self.world._er_pairs
        srcs = [p.from_exit for p in pairs]
        dsts = [p.to_exit for p in pairs]
        self.assertEqual(len(srcs), len(set(srcs)), "an exit has two destinations")
        self.assertEqual(len(dsts), len(set(dsts)), "an arrival is used twice")
        self.assertFalse(set(srcs) & ARRIVAL_ONLY_EXITS,
                         "arrival-only exit used as a source")
        self.assertFalse(any(p.from_exit == p.to_exit for p in pairs))

    def test_slot_data_flags_decoupled(self):
        self.assertEqual(self.world.fill_slot_data()["decoupled_entrances"], 1)

    def test_warp_to_start_in_logic(self):
        from ..logic.player_state import PlayerStateAdapter
        adapter = PlayerStateAdapter(self.multiworld.state, self.player,
                                     self.multiworld, self.world.options)
        self.assertTrue(adapter._can_warp())
        adapter.escape_check = True
        self.assertFalse(adapter._can_warp())


class TestInsanityWithSoulGatesAndDLC(LM2TestBase):
    options = {
        "horizontal_entrances": True,
        "vertical_entrances": True,
        "gate_entrances": True,
        "unique_transitions": True,
        "soul_gate_entrances": True,
        "oannesanity": True,
        "include_dlc_entrances": True,
        "random_grail": "shuffled",
        "full_random_entrances": "insanity",
    }


class TestInsanityWithoutPoolsFallsBack(LM2TestBase):
    options = {"full_random_entrances": "insanity"}

    def test_falls_back_to_standard(self):
        self.assertFalse(self.world.options.full_random_entrances.decoupled)
        self.assertEqual(self.world.fill_slot_data()["decoupled_entrances"], 0)


class TestERWithNonDefaultOptions(LM2TestBase):
    """Test ER combined with options that might interact with entrance logic."""
    options = {
        "horizontal_entrances": True,
        "vertical_entrances": True,
        "gate_entrances": True,
        "random_grail": "shuffled",
        "random_fdc": "shuffled",
        "random_scanner": "shuffled",
        "guardian_specific_ankhs": True,
    }


class TestRequireFDCWithER(LM2TestBase):
    """
    Oannesanity + shuffled DLC/unique transitions + RequireFDC + RequireTotem.

    Exercises fix_fdc_logic_post_er: both gates describe the area you
    ARRIVE in, so they have to land on the exits that actually reach a backside
    area / a Tower of Oannes checkpoint room once ER has moved the doors, not on
    whatever led there in an unshuffled seed.
    """
    options = {
        "oannesanity": True,
        "include_dlc_entrances": True,
        "unique_transitions": True,
        "gate_entrances": True,
        "require_fdc": True,
        "require_totem": True,
    }

    def _live_exits(self):
        for exit_ in self.multiworld.get_entrances(self.player):
            logic = getattr(exit_, "_original_logic", None)
            dest = exit_.connected_region
            if logic is None or dest is None:
                continue
            yield exit_, logic, dest, exit_.destination_area

    def test_checkpoint_gate_follows_live_destination(self):
        from ..randomizer import LM2RandomizerCore

        checkpoints = LM2RandomizerCore.OANNES_CHECKPOINT_AREAS
        gate = "Totem Pole"

        for exit_, logic, dest, dest_area in self._live_exits():
            expected = (bool(self.world.options.require_totem)
                        and dest_area in checkpoints)
            with self.subTest(exit=exit_.name):
                self.assertEqual(
                    expected, gate in logic,
                    f"{exit_.name} -> {dest.name}: gate present={gate in logic}, "
                    f"expected={expected}",
                )

    def test_backside_gate_follows_live_destination(self):
        """C# FixFDCLogic: non-internal exits into a backside area need FDC."""
        from ..regions import AREA_DEFS, ExitType
        from ..randomizer import LM2RandomizerCore

        checkpoints = LM2RandomizerCore.OANNES_CHECKPOINT_AREAS
        gate = "Future Development Company"

        # A couple of World.json exits name FDC in their own logic (the EPG
        # internal exit routes through a backside warp). Those are not stamps,
        # so exempt them rather than counting them as one. Exit names are
        # globally unique, so the name alone identifies the definition.
        native = {
            ed.name
            for area_def in AREA_DEFS.values()
            for ed in area_def.exits
            if any(gate in (s or "")
                   for s in (ed.logic, ed.tricky_logic, ed.minimal_logic))
        }

        require_fdc = bool(self.world.options.require_fdc)
        require_totem = bool(self.world.options.require_totem)

        for exit_, logic, dest, dest_area in self._live_exits():
            if exit_.name in native:
                continue
            area_def = AREA_DEFS.get(dest_area)
            expected = require_fdc and ((
                exit_.exit_type != ExitType.Internal
                and area_def is not None
                and area_def.is_backside
            ) or (require_totem and dest_area in checkpoints))
            with self.subTest(exit=exit_.name):
                self.assertEqual(
                    expected, gate in logic,
                    f"{exit_.name} -> {dest.name}: gate present={gate in logic}, "
                    f"expected={expected}",
                )


class TestRequireFDCWithoutTotemWithER(TestRequireFDCWithER):
    """Backside FDC gate only: the checkpoint rooms carry no Totem Pole gate."""
    options = {**TestRequireFDCWithER.options, "require_totem": False}

    def test_totem_pole_not_progression(self):
        from BaseClasses import ItemClassification

        item = self.world.create_item("Totem Pole")
        self.assertFalse(item.classification & ItemClassification.progression)


class TestRequireTotemWithoutFDCWithER(TestRequireFDCWithER):
    """Checkpoint gate only: Hand Scanner + Totem Pole, no stamped FDC."""
    options = {**TestRequireFDCWithER.options, "require_fdc": False}
