"""
Tests for auto-catching in Gen 1/2: what `handle_encounter()` decides with `auto_catch` in
battle.yml, and which ball the bot throws. These do not need a ROM: the game state, emulator and
memory are replaced by stand-ins.

Run with: python -m unittest tests.test_auto_catch
"""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from modules.config.schemas_v1 import Battle, Logging
from modules.context import context
from modules.encounter import EncounterValue, handle_encounter
from modules.memory import GameState
from modules.modes import BattleAction


def make_encounter(value: EncounterValue):
    pokemon = SimpleNamespace(
        species=SimpleNamespace(name="Cyndaquil"),
        species_name_for_stats="Cyndaquil",
        is_shiny=value is EncounterValue.Shiny,
    )
    return SimpleNamespace(
        pokemon=pokemon, value=value, is_repeat=False, battle_action=None, catch_filters_result=None, type=None
    )


class TestHandleEncounter(unittest.TestCase):
    def setUp(self):
        self.manual_calls = 0
        self.config = SimpleNamespace(
            battle=Battle(),
            logging=Logging(create_save_state_for_shiny=False),
            reload_file=mock.Mock(),
        )

        def set_manual_mode(*, notify=True, reason=None):
            self.manual_calls += 1
            self.last_notify = notify

        patches = [
            mock.patch.object(context, "config", self.config),
            mock.patch.object(context, "testing", False),
            mock.patch.object(context, "set_manual_mode", set_manual_mode),
            mock.patch("modules.encounter.get_game_state", return_value=GameState.BATTLE),
            mock.patch("modules.gui.desktop_notification.desktop_notification"),
            mock.patch("modules.encounter.log_encounter"),
            mock.patch("modules.encounter._save_pokemon_file"),
            mock.patch("modules.encounter.get_sprites_path", return_value=Path(".")),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def test_pending_targets_pause_instead_of_fighting_or_fleeing(self):
        for value in (EncounterValue.Shiny, EncounterValue.CustomFilterMatch):
            restored = make_encounter(value)
            restored.is_repeat = True
            with mock.patch("modules.gui.desktop_notification.desktop_notification") as alert:
                action = handle_encounter(restored, enable_auto_battle=True)
                self.assertEqual(action, BattleAction.CustomAction)
                alert.assert_not_called()
                self.assertFalse(self.last_notify)
        self.assertEqual(self.manual_calls, 2)

    def test_only_confirmed_roaming_battles_trigger_the_new_rule(self):
        from modules.battle_state import EncounterType
        from modules.encounter import judge_encounter
        from modules.roms import ROMLanguage

        self.config.catch_block = SimpleNamespace(block_list=[])
        rom = SimpleNamespace(game_title="PM_CRYSTAL", is_crystal=True, language=ROMLanguage.English, revision=1)
        with mock.patch.object(context, "profile", SimpleNamespace(rom=rom)):
            for species, name in ((243, "Raikou"), (244, "Entei")):
                mon = SimpleNamespace(
                    species_id=species, species=SimpleNamespace(name=name), species_name_for_stats=name, is_shiny=False
                )
                for kind in (EncounterType.Land, EncounterType.Gift, EncounterType.Static):
                    self.assertEqual(judge_encounter(mon, False, kind), EncounterValue.Trash)
                self.assertEqual(judge_encounter(mon, False, EncounterType.Roamer), EncounterValue.Roamer)
                self.config.catch_block.block_list = [name]
                self.assertEqual(judge_encounter(mon, "filter", EncounterType.Roamer), EncounterValue.RoamerOnBlockList)
                mon.is_shiny = True
                self.assertEqual(judge_encounter(mon, False, EncounterType.Roamer), EncounterValue.ShinyOnBlockList)
                self.config.catch_block.block_list = []
                self.assertEqual(judge_encounter(mon, False, EncounterType.Roamer), EncounterValue.Shiny)
            mon.is_shiny = False
            mon.species_id = 245
            self.assertEqual(judge_encounter(mon, False, EncounterType.Roamer), EncounterValue.Trash)

    def test_roamer_game_revision_and_species_matrix(self):
        from modules.battle_state import EncounterType
        from modules.encounter import is_verified_roamer
        from modules.roms import ROM, ROMLanguage

        for title, revision, allowed in (
            ("PM_CRYSTAL", 0, (243, 244)),
            ("PM_CRYSTAL", 1, (243, 244)),
            ("PM_CRYSTAL", 2, ()),
            ("POKEMON_GLD", 0, (243, 244, 245)),
            ("POKEMON_SLV", 0, (243, 244, 245)),
            ("POKEMON_GLD", 1, ()),
            ("POKEMON_SLV", 1, ()),
            ("POKEMON RED", 0, ()),
        ):
            for language in (ROMLanguage.English, ROMLanguage.Japanese):
                rom = ROM(Path("."), title, title, "", language, "", revision)
                with mock.patch.object(context, "profile", SimpleNamespace(rom=rom)):
                    for species in (242, 243, 244, 245, 246):
                        with self.subTest(title=title, revision=revision, language=language, species=species):
                            mon = SimpleNamespace(species_id=species)
                            self.assertEqual(
                                is_verified_roamer(mon, EncounterType.Roamer),
                                language is ROMLanguage.English and species in allowed,
                            )
                            self.assertFalse(is_verified_roamer(mon, EncounterType.Static))

    def test_scripted_suicune_does_not_trigger_roaming_rule(self):
        from modules.battle_state import EncounterType
        from modules.pokemon_gen2 import get_gen2_encounter_type

        with mock.patch("modules.memory.read_symbol", side_effect=[b"\x01", b"\x0c"]):
            self.assertIs(get_gen2_encounter_type(), EncounterType.Static)

    def test_roamer_catch_first_export_block_and_restoration(self):
        from modules.battle_state import EncounterType

        encounter = make_encounter(EncounterValue.Roamer)
        encounter.type = EncounterType.Roamer
        encounter.export_filename = None
        encounter.pokemon.species_id = 243
        with (
            mock.patch("modules.encounter.is_verified_roamer", return_value=True),
            mock.patch("modules.encounter._save_pokemon_file", return_value="roamer.pk2") as export,
            mock.patch.object(context, "stats") as stats,
        ):
            stats.has_seen_roamer.return_value = False
            self.assertEqual(handle_encounter(encounter), BattleAction.Catch)
            self.assertEqual(encounter.export_filename, "roamer.pk2")
            encounter.export_filename = None
            stats.has_seen_roamer.return_value = True
            self.assertEqual(handle_encounter(encounter), BattleAction.Catch)
            encounter.is_repeat = True
            self.assertEqual(handle_encounter(encounter), BattleAction.CustomAction)
            encounter.is_repeat = False
            encounter.value = EncounterValue.RoamerOnBlockList
            self.assertEqual(handle_encounter(encounter), BattleAction.RunAway)
            export.assert_called_once()

    def test_auto_catch_catches_a_shiny(self):
        self.assertEqual(handle_encounter(make_encounter(EncounterValue.Shiny)), BattleAction.Catch)
        self.assertEqual(self.manual_calls, 0)
        self.config.reload_file.assert_called_with("battle")

    def test_without_auto_catch_the_bot_stops(self):
        self.config.battle = Battle(auto_catch=False)
        self.assertEqual(handle_encounter(make_encounter(EncounterValue.Shiny)), BattleAction.CustomAction)
        self.assertEqual(self.manual_calls, 1)

    def test_modes_that_reset_always_stop(self):
        action = handle_encounter(make_encounter(EncounterValue.Shiny), disable_auto_catch=True)
        self.assertEqual(action, BattleAction.CustomAction)
        self.assertEqual(self.manual_calls, 1)

    def test_a_change_to_the_file_counts_at_the_next_shiny(self):
        def reload(attr):
            self.config.battle = Battle(auto_catch=False)

        self.config.reload_file.side_effect = reload
        self.assertEqual(handle_encounter(make_encounter(EncounterValue.Shiny)), BattleAction.CustomAction)

    def test_other_pokemon_are_run_from(self):
        self.assertEqual(handle_encounter(make_encounter(EncounterValue.Trash)), BattleAction.RunAway)
        self.config.reload_file.assert_not_called()


class TestBallChoice(unittest.TestCase):
    def balls(self, is_gen1: bool, items: list[tuple[int, int]]):
        from modules.modes.gen2 import _catch

        data = b"".join(bytes(item) for item in items)
        memory = {
            ("wNumBagItems" if is_gen1 else "wNumBalls"): bytes([len(items)]),
            ("wBagItems" if is_gen1 else "wBalls"): data,
        }

        def read_symbol(name, size=1):
            return (memory[name] + bytes(size))[:size]

        with (
            mock.patch.object(type(context), "rom", SimpleNamespace(is_gen1=is_gen1)),
            mock.patch.object(_catch, "read_symbol", read_symbol),
        ):
            return [(position, item) for position, item, _ in _catch.get_balls()]

    def test_scrolling_crystal_pack_can_hide_cancel(self):
        from modules.modes.gen2 import _catch

        header = bytes.fromhex("28292a2b2c2d2e2f303132333435363738393a3b")
        with (
            mock.patch.object(type(context), "rom", SimpleNamespace(is_crystal=True)),
            mock.patch.object(_catch, "get_battle_menu_cursor", return_value=None) as cursor,
            mock.patch.object(_catch, "get_tilemap", return_value=[header]) as tiles,
            mock.patch.object(_catch, "find_text_on_screen", return_value=None) as text,
        ):
            self.assertTrue(_catch._is_item_list_open())
            cursor.return_value = "FIGHT"
            self.assertFalse(_catch._is_item_list_open())
            cursor.return_value = None
            tiles.return_value = [bytes(20)]
            self.assertFalse(_catch._is_item_list_open())
            text.return_value = (8, 10)
            self.assertTrue(_catch._is_item_list_open())

    def test_gen2_best_ball_first_and_never_a_master_ball(self):
        # Master Ball, Poké Ball, Ultra Ball (empty), Great Ball, Level Ball
        items = [(0x01, 1), (0x05, 9), (0x02, 0), (0x04, 3), (0x9F, 1)]
        self.assertEqual(self.balls(False, items), [(3, 0x04), (1, 0x05), (4, 0x9F)])

    def test_gen1_balls_among_other_items(self):
        # Potion, Poké Ball, Master Ball, Ultra Ball, Town Map
        items = [(0x14, 2), (0x04, 5), (0x01, 1), (0x02, 2), (0x05, 1)]
        self.assertEqual(self.balls(True, items), [(3, 0x02), (1, 0x04)])

    def test_no_balls(self):
        self.assertEqual(self.balls(False, [(0x01, 1)]), [])


if __name__ == "__main__":
    unittest.main()
