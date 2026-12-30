"""Berry trees and the Pidgey that Spin trains (Crystal.) None of these need a ROM."""

import itertools
import unittest
from types import SimpleNamespace
from unittest import mock

from modules import encounter
from modules.config.schemas_v1 import Rematch
from modules.encounter import EncounterValue
from modules.memory import GameState
from modules.modes._interface import BattleAction
from modules.modes.gen2 import _berries, _partner, _rematch
from modules.modes.gen2._berries import FRUIT_TREES, tree_has_fruit
from modules.modes.gen2._party import PartyMon

PICKED_TODAY = 1 << 4


def finished(*_, **__):
    yield


def mon(index, species=155, level=10, hp=30, status=0, is_egg=False):
    return PartyMon(index, species, level, hp, 30, status, (33, 0, 0, 0), (35, 0, 0, 0), is_egg)


class TestTrees(unittest.TestCase):
    def test_table(self):
        self.assertEqual([tree.tree_id for tree in FRUIT_TREES], list(range(1, 31)))
        self.assertEqual(len({(tree.map_key, tree.position) for tree in FRUIT_TREES}), 30)

    def test_only_trees_that_were_not_picked_today(self):
        # Trees 1 (bit 0) and 9 (bit 8) were picked.
        flags = bytes([0b1, 0b1, 0, 0])
        ripe = [tree.tree_id for tree in FRUIT_TREES if tree_has_fruit(tree, PICKED_TODAY, flags)]
        self.assertEqual(ripe, [number for number in range(1, 31) if number not in (1, 9)])

    def test_all_trees_bear_fruit_on_a_new_day(self):
        # The game only clears yesterday's flags once the player looks at a tree.
        self.assertTrue(all(tree_has_fruit(tree, 0, b"\xff" * 4) for tree in FRUIT_TREES))

    def test_a_full_bag_leaves_the_fruit(self):
        tree = FRUIT_TREES[0]
        with (
            mock.patch.object(_rematch, "travel_to", finished),
            mock.patch.object(_rematch, "map_name_for_key", return_value="Route29"),
            mock.patch.object(_rematch.RematchRound, "_log_event"),
            mock.patch.object(_berries, "talk_to_object", finished),
            mock.patch.object(_berries, "wait_until_player_can_move", finished),
            mock.patch.object(_berries, "map_name_for_key", return_value="Route29"),
            mock.patch.object(_berries, "context", mock.Mock()),
            mock.patch.object(_berries, "console", mock.Mock()),
            mock.patch.object(_berries, "trees_with_fruit", return_value=[tree]) as ripe,
        ):
            round_ = _rematch.RematchRound()
            with mock.patch.object(_rematch, "pick_fruit", _berries.pick_fruit):
                list(round_._pick(tree))
                self.assertIn((tree.name, "fruit"), round_.memory.skipped)
                round_.memory.skipped.clear()
                ripe.return_value = []
                list(round_._pick(tree))
                self.assertEqual(round_.memory.skipped, set())

    def test_ripe_trees_in_reach_are_tried_again_the_next_day(self):
        round_ = _rematch.RematchRound()
        near, far = FRUIT_TREES[0], FRUIT_TREES[1]
        round_._trees_in_reach = [near]
        with (
            mock.patch.object(_rematch, "trees_with_fruit", return_value=[near, far]),
            mock.patch.object(_rematch, "read_weekday", return_value=2) as weekday,
        ):
            self.assertEqual(round_.ripe_trees(), [near])
            round_.memory.skipped.add((near.name, "fruit"))
            self.assertEqual(round_.ripe_trees(), [])
            weekday.return_value = 3
            self.assertEqual(round_.ripe_trees(), [near])


class TestPartner(unittest.TestCase):
    def setUp(self):
        self.party = [mon(0), mon(1, species=16, level=3)]
        self.shiny = set()
        self.shiny_members = []
        self.balls = 20
        self.growing = 0
        self.context = SimpleNamespace(
            config=SimpleNamespace(rematch=Rematch(), battle=SimpleNamespace(avoided_pokemon=[]))
        )
        self.partner = _partner.Partner()
        self.partner._enabled = True
        self.partner._spot_map = (24, 3)
        self.wild_levels = {1: 4, 2: 4}
        self.time_of_day = 1
        self.handled = BattleAction.RunAway
        patches = {
            "get_party": lambda: self.party,
            "get_lead": lambda: self.party[0],
            "_shiny_indexes": lambda: self.shiny | {member.index for member in self.shiny_members},
            "count_poke_balls": lambda: self.balls,
            "is_usable_damaging_move": lambda move: move == 33,
            "handle_encounter": self.handle,
            "heal_in_pokemon_center": lambda: "heal",
            "swap_with_lead": self.swap,
            "console": mock.Mock(),
            "read_symbol": lambda name, size: bytes(
                [{"wTimeOfDay": self.time_of_day, "wCurPartyMon": self.growing}[name]]
            ),
            "get_wild_encounters_for_gb_map": lambda _: (
                SimpleNamespace(land_encounters=[SimpleNamespace(max_level=self.wild_levels[self.time_of_day])]),
                {},
            ),
            "context": self.context,
        }
        for name, value in patches.items():
            patch = mock.patch.object(_partner, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        usable = mock.patch.object(PartyMon, "has_usable_damaging_move", lambda _: True)
        usable.start()
        self.addCleanup(usable.stop)

    def handle(self, encounter, enable_auto_battle=False):
        if self.handled is BattleAction.RunAway and enable_auto_battle:
            return BattleAction.Fight
        return self.handled

    def swap(self, index):
        self.party[0], self.party[index] = self.party[index], self.party[0]
        for position, member in enumerate(self.party):
            member.index = position
        yield

    @staticmethod
    def wild(name="Pidgey", value=EncounterValue.Trash, level=3):
        return SimpleNamespace(value=value, pokemon=SimpleNamespace(level=level, species=SimpleNamespace(name=name)))

    def test_catches_the_first_pidgey_only(self):
        self.party = [mon(0)]
        self.assertIs(self.partner.on_wild_battle(self.wild()), BattleAction.Catch)
        self.assertIsNone(self.partner.on_wild_battle(self.wild("Sentret")))
        self.balls = 9
        self.assertIsNone(self.partner.on_wild_battle(self.wild()))

    def test_a_shiny_pidgey_is_not_the_partner(self):
        self.shiny = {1}
        self.assertIs(self.partner.on_wild_battle(self.wild()), BattleAction.Catch)
        self.assertIsNone(self.partner.next_step())

    def test_the_hunt_decides_about_shinies_and_avoided_pokemon(self):
        self.party = [mon(0)]
        for value in (EncounterValue.Shiny, EncounterValue.ShinyOnBlockList, EncounterValue.CustomFilterMatch):
            self.assertIsNone(self.partner.on_wild_battle(self.wild(value=value)))
        self.context.config.battle.avoided_pokemon = ["Pidgey"]
        self.assertIsNone(self.partner.on_wild_battle(self.wild()))

    def test_blocklisted_pokemon_are_not_attacked_in_training(self):
        # This goes through the real `handle_encounter()`, which the Training mode uses as well.
        list(self.partner.next_step())
        for value, expected in (
            (EncounterValue.Trash, BattleAction.Fight),
            (EncounterValue.ShinyOnBlockList, BattleAction.RunAway),
            (EncounterValue.RoamerOnBlockList, BattleAction.RunAway),
        ):
            info = mock.Mock(value=value, is_repeat=False, export_filename=None)
            info.pokemon.level = 3
            info.pokemon.species.name = "Sentret"
            context = mock.Mock()
            context.config.battle.avoided_pokemon = []
            context.config.logging.save_pk2.shiny = False
            with (
                mock.patch.object(_partner, "handle_encounter", encounter.handle_encounter),
                mock.patch.object(encounter, "context", context),
                mock.patch.object(encounter, "console", mock.Mock()),
                mock.patch.object(encounter, "get_game_state", return_value=GameState.BATTLE),
            ):
                self.assertIs(self.partner.on_wild_battle(info), expected)

    def test_only_the_pidgey_in_training_learns_moves_by_itself(self):
        self.assertFalse(self.partner.is_learning_a_move)
        list(self.partner.next_step())
        self.assertTrue(self.partner.is_learning_a_move)
        self.context.config.battle.avoided_pokemon = ["Pidgey"]
        self.assertFalse(self.partner.is_learning_a_move)
        self.context.config.battle.avoided_pokemon = []
        self.growing = 1
        self.assertFalse(self.partner.is_learning_a_move)

    def test_pidgey_leads_until_it_has_caught_up(self):
        self.assertIsNone(self.partner.on_wild_battle(self.wild("Sentret")))
        list(self.partner.next_step())
        self.assertEqual(self.party[0].species, 16)
        self.assertIsNone(self.partner.next_step())
        self.assertIs(self.partner.on_wild_battle(self.wild("Sentret")), BattleAction.Fight)
        self.party[0].level = 10
        list(self.partner.next_step())
        self.assertEqual(self.party[0].species, 155)
        self.assertIsNone(self.partner.next_step())

    def test_pidgey_stops_at_the_level_from_the_settings(self):
        self.context.config.rematch = Rematch(pidgey_level=5)
        list(self.partner.next_step())
        self.assertIs(self.partner.on_wild_battle(self.wild("Sentret")), BattleAction.Fight)
        self.party[0].level = 5
        # The hunt decides again (it runs away), although the starter is at level 10.
        self.assertIsNone(self.partner.on_wild_battle(self.wild("Sentret")))
        list(self.partner.next_step())
        self.assertEqual(self.party[0].species, 155)
        self.assertIsNone(self.partner.next_step())

    def test_a_pidgey_above_the_level_from_the_settings_is_not_trained(self):
        self.context.config.rematch = Rematch(pidgey_level=2)
        self.assertIsNone(self.partner.next_step())
        self.assertIsNone(self.partner.on_wild_battle(self.wild("Sentret")))

    def test_pidgey_is_not_trained_past_the_strongest(self):
        self.context.config.rematch = Rematch(pidgey_level=50)
        self.party[1].level = 10
        self.assertIsNone(self.partner.next_step())
        self.assertIsNone(self.partner.on_wild_battle(self.wild("Sentret")))

    def test_the_order_of_the_party_settles(self):
        for level in (4, 100):
            self.context.config.rematch = Rematch(pidgey_level=level)
            with self.subTest(pidgey_level=level):
                self.check_that_the_order_settles()

    def check_that_the_order_settles(self):
        # Every party of 2 to 4 with these members, including several Pidgey of the same level.
        kinds = [(155, 3), (155, 5), (16, 3), (16, 5), (17, 5)]
        for size in (2, 3, 4):
            for members in itertools.product(kinds, repeat=size):
                for shiny in (set(), {0}, {1}):
                    self.party = [mon(i, species=species, level=level) for i, (species, level) in enumerate(members)]
                    self.shiny_members = [self.party[i] for i in shiny]
                    self.partner._enabled = True
                    swaps = 0
                    while (step := self.partner.next_step()) is not None and swaps < 5:
                        list(step)
                        swaps += 1
                    self.assertLess(swaps, 3, (members, shiny))

    def test_two_pidgey_of_the_same_level_are_not_swapped(self):
        self.party = [mon(0, species=16, level=5), mon(1, species=16, level=5)]
        self.assertIsNone(self.partner.next_step())
        list(_partner.let_strongest_lead())
        self.assertEqual([member.index for member in self.party], [0, 1])

    def test_a_weak_pidgey_is_healed_first(self):
        self.party[1].current_hp = 14
        self.assertEqual(self.partner.next_step(), "heal")
        self.party[1].current_hp, self.party[1].status = 30, 8
        self.assertEqual(self.partner.next_step(), "heal")

    def test_the_starter_leads_the_round(self):
        list(self.partner.next_step())
        # Also when another mode makes the round.
        list(_partner.let_strongest_lead())
        self.assertEqual(self.party[0].species, 155)
        list(_partner.let_strongest_lead())
        self.assertEqual(self.party[0].species, 155)

    def test_no_training_where_wild_pokemon_are_too_strong(self):
        self.wild_levels = {1: 6}
        self.assertIsNone(self.partner.next_step())
        self.assertIsNone(self.partner.on_wild_battle(self.wild("Sentret")))

    def test_the_levels_are_read_again_when_the_time_of_day_changes(self):
        self.wild_levels = {1: 4, 2: 6}
        list(self.partner.next_step())
        self.assertEqual(self.party[0].species, 16)
        self.assertIsNone(self.partner.next_step())
        self.time_of_day = 2
        self.assertIsNone(self.partner.on_wild_battle(self.wild("Hoothoot")))
        list(self.partner.next_step())
        self.assertEqual(self.party[0].species, 155)
        self.time_of_day = 1
        list(self.partner.next_step())
        self.assertEqual(self.party[0].species, 16)

    def test_pidgey_does_not_fight_a_single_stronger_opponent(self):
        # Level 3, so up to level 5, even if the list of the map says that level 4 is the highest.
        list(self.partner.next_step())
        self.assertIs(self.partner.on_wild_battle(self.wild("Sentret", level=5)), BattleAction.Fight)
        self.assertIsNone(self.partner.on_wild_battle(self.wild("Sentret", level=6)))
        self.assertIsNone(self.partner.on_wild_battle(self.wild("Sentret", level=15)))

    def test_an_avoided_pidgey_in_the_party_is_not_trained(self):
        for species, avoided in ((16, "Pidgey"), (17, "Pidgey"), (17, "Pidgeotto")):
            self.party = [mon(0), mon(1, species=species, level=3)]
            self.context.config.battle.avoided_pokemon = [avoided]
            self.assertIsNone(self.partner.next_step())
            self.assertIsNone(self.partner.on_wild_battle(self.wild("Sentret")))
            # Not even if it leads already.
            self.party = [mon(0, species=species, level=3), mon(1)]
            self.assertIsNone(self.partner.next_step())
            self.assertIsNone(self.partner.on_wild_battle(self.wild("Sentret")))

    def test_only_when_rounds_are_on(self):
        for rounds_are_on, catch, expected in ((True, True, True), (False, True, False), (True, False, False)):
            self.context.config.rematch = Rematch(catch_pidgey=catch)
            self.partner.set_up((24, 3), rounds_are_on)
            self.assertEqual(self.partner._enabled, expected)


if __name__ == "__main__":
    unittest.main()
