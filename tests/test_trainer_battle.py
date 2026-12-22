import unittest
from dataclasses import replace
from unittest.mock import DEFAULT, patch

from modules import pokemon_party
from modules.modes.gen2._listeners import bot_mode_fights_trainers, may_use_healing_items
from modules.modes.gen2 import _trainer_battle as trainer, _items as items
from modules.modes.gen2._party import PartyMon


class TrainerTests(unittest.TestCase):
    lead = PartyMon(0, 10, 50, 15, 100, 0, (33, 0, 0, 0), (10, 0, 0, 0), False)
    other = replace(lead, index=1, current_hp=80)

    def decide(self, lead=lead, other=other, **kwargs):
        return trainer.choose_action(
            [trainer.Option(lead, 0, 30), trainer.Option(other, 1, 80)], 0, threshold=20, **kwargs
        )

    def test_finish_then_heal_then_switch_then_fight(self):
        self.assertEqual(self.decide(enemy_hp=20, heal=16), ("attack", 0))
        self.assertEqual(self.decide(enemy_hp=60, heal=16), ("item", 16))
        self.assertEqual(self.decide(enemy_hp=60), ("switch", 1))
        self.assertEqual(self.decide(enemy_hp=60, switched=True), ("attack", 0))
        self.assertEqual(self.decide(other=replace(self.other, current_hp=10), enemy_hp=60), ("attack", 0))

    def test_no_pp_and_forced_switch(self):
        options = [
            trainer.Option(self.lead, None, 0),
            trainer.Option(self.other, 1, 50),
            trainer.Option(replace(self.other, index=2), 2, 90),
        ]
        self.assertEqual(trainer.choose_action(options, 0, 100, 20, switched=True), ("switch", 2))
        self.assertEqual(trainer.choose_action(options, 0, 100, 20, forced=True), ("switch", 2))
        self.assertEqual(trainer.choose_action(options[:1], 0, 100, 20), ("struggle", None))
        self.assertEqual(trainer.choose_action([], 0, 100, 20), ("continue", None))

    def test_party_order_and_active_snapshot(self):
        with (
            patch.object(pokemon_party, "context") as ctx,
            patch.object(pokemon_party, "read_symbol") as read,
            patch("modules.pokemon_gen2.PokemonGen2.from_party_struct", side_effect=["first", "stale"]),
            patch("modules.pokemon_gen2.PokemonGen2.from_battle_struct", return_value="live"),
        ):
            ctx.rom.is_gen1 = False
            read.side_effect = [bytes([2]), bytes([1]), bytes(96), bytes(32)]
            party = pokemon_party._trainer_party()
            self.assertEqual(list(party), ["first", "live"])
            self.assertEqual(party.active_index, 1)

    def test_hunting_policy_does_not_override_required_fights(self):
        from types import SimpleNamespace
        from modules.config.schemas_v1 import Battle

        mode = SimpleNamespace(is_hunting_mode=True, fights_trainer_battles=False)
        with patch("modules.modes.gen2._listeners.context") as ctx:
            ctx.config.battle = Battle()
            self.assertFalse(bot_mode_fights_trainers(mode))
            mode.fights_trainer_battles = True
            self.assertTrue(bot_mode_fights_trainers(mode))
            mode.fights_trainer_battles = False
            ctx.config.battle = Battle(trainer_battles="fight")
            self.assertTrue(bot_mode_fights_trainers(mode))
            self.assertFalse(bot_mode_fights_trainers(None))

    def test_trapped_pokemon_stays_in(self):
        self.assertEqual(self.decide(enemy_hp=60, trapped=True), ("attack", 0))
        options = [trainer.Option(self.lead, None, 0), trainer.Option(self.other, 1, 50)]
        self.assertEqual(trainer.choose_action(options, 0, 100, 20, trapped=True), ("struggle", None))
        # A fainted Pokémon can always be replaced.
        self.assertEqual(trainer.choose_action(options, 0, 100, 20, forced=True, trapped=True), ("switch", 1))

    def fight(self, *, refuse_switch=False, use_items=True):
        """A two-turn battle in which the teammate is the better choice, on a model of the battle menus."""
        done = []
        screen = {"name": "menu"}

        def select_option(option):
            yield
            screen["name"] = option
            return True

        def choose_member(index):
            done.append(("switch", index))
            screen["name"] = "PKMN" if refuse_switch else "over"
            yield
            return True

        def select_move(index):
            done.append(("attack", index))
            screen["name"] = "over"
            yield
            return True

        def use_item(item, target):
            done.append(("item", item))
            screen["name"] = "over"
            yield

        def press(button, frames):
            done.append(button)
            screen["name"] = "menu"
            yield

        options = [trainer.Option(self.lead, 0, 30), trainer.Option(self.other, 1, 80)]
        with (
            patch.multiple(
                trainer,
                context=DEFAULT,
                get_battle_mode=lambda: 0 if screen["name"] == "over" else 2,
                get_battle_menu_cursor=lambda: "FIGHT" if screen["name"] == "menu" else None,
                is_yes_no_menu_visible=lambda: False,
                _options=lambda party, active: options,
                _stat=lambda symbol: 200,
                inventory=lambda: {16: 1},
                trainer_active_index=lambda: 0,
                wait_frames=lambda frames: (),
                press_and_wait=press,
                use_item=use_item,
            ) as mocks,
            patch.multiple(
                trainer.battle,
                battle_party=lambda: [self.lead, self.other],
                _get_current_battle_mon_index=lambda: 0,
                active_mon_is_trapped=lambda: False,
                active_mon_has_fainted=lambda: False,
                _is_party_menu_visible=lambda: screen["name"] == "PKMN",
                _select_battle_menu_option=select_option,
                _choose_party_member=choose_member,
                _select_move=select_move,
                handle_after_battle=lambda: (),
            ),
            patch("modules.modes.gen2._listeners.get_last_battle_outcome"),
        ):
            mocks["context"].config.battle.hp_threshold = 20
            mocks["context"].rom.is_gen1 = False
            for step, _ in enumerate(trainer.fight_trainer_battle(use_items=use_items)):
                self.assertLess(step, 100, "The battle never ends.")
        return done

    def test_refused_switch_goes_back_and_attacks(self):
        self.assertEqual(self.fight(refuse_switch=True, use_items=False), [("switch", 1), "B", ("attack", 0)])

    def test_items_are_only_used_when_allowed(self):
        self.assertEqual(self.fight(), [("item", 16)])
        self.assertEqual(self.fight(use_items=False), [("switch", 1)])

    def test_healing_item_setting(self):
        from types import SimpleNamespace
        from modules.config.schemas_v1 import Battle

        story = SimpleNamespace()
        hunting = SimpleNamespace(rematch_round=SimpleNamespace(running=False))
        rematch = SimpleNamespace(rematch_round=SimpleNamespace(running=True))
        self.assertEqual(Battle().trainer_healing_items, "except_rematches")
        for setting, expected in (
            ("always", [True, True, True]),
            ("except_rematches", [True, True, False]),
            ("never", [False, False, False]),
        ):
            with self.subTest(setting=setting), patch("modules.modes.gen2._listeners.context") as ctx:
                ctx.config.battle = Battle(trainer_healing_items=setting)
                self.assertEqual([may_use_healing_items(mode) for mode in (story, hunting, rematch)], expected)

    def test_medicine(self):
        self.assertEqual(items.medicine(self.lead, {16: 2, 18: 3}, 20), 16)
        self.assertEqual(items.medicine(self.lead, {20: 1}, 20, gen1=True), 20)
        self.assertEqual(items.medicine(replace(self.other, status=8), {38: 1}, 20), 38)
        self.assertEqual(items.medicine(replace(self.other, current_hp=0), {39: 1}, 20), 39)
        self.assertIsNone(items.medicine(self.other, {16: 2}, 20))

    def test_unconsumed_item_stops(self):
        with (
            patch.object(items, "_bag", return_value=[(16, 1)]),
            patch.object(items, "get_battle_mode", return_value=2),
            patch.object(items, "select_pack_item", return_value=iter_with(True)),
            patch.object(items, "_get_party_nicknames", return_value=["TEST"]),
            patch.object(items, "find_text_on_screen", return_value=(3, 1)),
            patch.object(items, "move_cursor_to_row", return_value=iter_with(True)),
            patch.object(items, "context"),
            patch.object(items, "tap_and_wait", return_value=()),
            patch.object(items, "press_and_wait", return_value=()),
        ):
            with self.assertRaisesRegex(items.BotModeError, "consumed"):
                list(items.use_item(16, 0))


def iter_with(value):
    yield
    return value
