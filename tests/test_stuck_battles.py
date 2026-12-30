"""
No battle, menu or wait may go on forever: a prompt that the bot can't get past ends in Manual mode, with the
encounter untouched and a message that says where it happened. No ROM needed, the game is played by stand-ins.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.battle_state import BattleOutcome
from modules.config.schemas_v1 import Battle
from modules.map_gb import NoPathFound, PathNode
from modules.modes._interface import BattleAction, BotModeError, StuckError
from modules.modes.gen2 import _battle, _catch, _flee, _listeners, _pokecenter, _progress, _rest, _util
from modules.modes.gen2._party import PartyMon

TACKLE, GROWL = 33, 45


def mon(index=0, hp=20, *, moves=(TACKLE, 0, 0, 0), pp=(35, 0, 0, 0), status=0, egg=False) -> PartyMon:
    return PartyMon(index, 16, 5, hp, 20, status, moves, pp, egg)


def finish(steps):
    """Runs a controller to its end. :return: (the number of frames, its return value)"""
    frames = 0
    while True:
        try:
            next(steps)
        except StopIteration as end:
            return frames, end.value
        frames += 1


class GameTest(unittest.TestCase):
    def setUp(self):
        self.context = SimpleNamespace(
            bot_mode="Spin",
            bot_mode_instance=None,
            message="",
            emulator=Mock(),
            rom=SimpleNamespace(is_gen1=False, is_crystal=True),
            config=SimpleNamespace(battle=Battle()),
            set_manual_mode=Mock(),
        )
        for module in (_battle, _flee, _listeners, _pokecenter, _progress, _rest, _util):
            self.enterContext(patch.object(module, "context", self.context))

    def stub(self, module, **functions):
        for name, function in functions.items():
            self.enterContext(patch.object(module, name, function))


class TestDeadline(GameTest):
    def setUp(self):
        super().setUp()
        self.read_the_screen = _progress.get_screen_text
        self.stub(_progress, get_screen_text=lambda: "Which PKMN?")

    @staticmethod
    def wait_forever():
        while True:
            yield

    def test_a_frozen_prompt_ends_with_the_mode_the_stage_and_the_text(self):
        deadline = _progress.Deadline("running away", lambda: "the same", frames=100)
        with self.assertRaises(StuckError) as error:
            finish(_progress.with_deadline(self.wait_forever(), deadline))
        for part in ("Spin", "while running away", "Which PKMN?", "Manual"):
            self.assertIn(part, str(error.exception))
        self.context.emulator.reset_held_buttons.assert_called()

    def test_a_slow_battle_may_go_on_while_something_new_happens(self):
        hp = [0]

        def slow_battle():
            for frame in range(1000):
                hp[0] = frame // 90
                yield
            return "over"

        deadline = _progress.Deadline("fighting", lambda: hp[0], frames=100)
        self.assertEqual(finish(_progress.with_deadline(slow_battle(), deadline)), (1000, "over"))

    def test_a_menu_that_opens_and_closes_is_not_progress(self):
        views = iter(["open", "closed"] * 1000)
        with self.assertRaises(StuckError):
            deadline = _progress.Deadline("fighting", lambda: next(views), frames=200)
            finish(_progress.with_deadline(self.wait_forever(), deadline))

    def test_even_progress_has_a_limit(self):
        views = iter(range(10_000))
        with self.assertRaisesRegex(StuckError, "it took over"):
            deadline = _progress.Deadline("fighting", lambda: next(views), frames=100, max_frames=500)
            finish(_progress.with_deadline(self.wait_forever(), deadline))

    def test_closes_what_it_runs(self):
        closed = []

        def steps():
            try:
                yield from self.wait_forever()
            finally:
                closed.append(True)

        controller = _progress.with_deadline(steps(), _progress.Deadline("fighting", frames=100))
        next(controller)
        controller.close()
        self.assertEqual(closed, [True])

    def test_an_encounter_that_never_shows_up(self):
        with self.assertRaisesRegex(StuckError, "wild Pokémon to show up"):
            finish(_util.wait_for_battle_listener(lambda: False))

    def test_the_text_on_the_screen(self):
        screen = bytearray([0x7F] * 360)
        screen[14 * 20 + 1 : 14 * 20 + 5] = bytes([0x96, 0xA7, 0xAE, 0xE6])
        with patch.object(_progress, "read_symbol", lambda *_, **__: bytes(screen)):
            self.assertEqual(self.read_the_screen(), "Who?")


class TestRunningAway(GameTest):
    """A battle in which the screen decides what a button does."""

    def setUp(self):
        super().setUp()
        self.in_battle = True
        self.screen = "menu"
        self.cursor = "RUN"
        self.trapped = False
        self.fainted = False
        self.failed_attempts = 0
        self.party = [mon(0), mon(1)]
        self.chosen = []
        self.selection_works = True
        self.moves_used = 0
        self.stub(
            _flee,
            get_battle_mode=lambda: int(self.in_battle),
            get_battle_menu_cursor=lambda: self.cursor if self.screen == "menu" else None,
            get_cursor_positions=lambda: [(1, 1)] if self.screen in ("party", "question") else [],
            active_mon_is_trapped=lambda: self.trapped,
            press_and_wait=self.press,
            use_any_move=self.use_any_move,
            handle_after_battle=lambda: iter(()),
            get_wild_opponent=lambda: SimpleNamespace(is_shiny=self.is_shiny),
        )
        self.is_shiny = False
        self.stub(
            _battle,
            is_yes_no_menu_visible=lambda: self.screen == "question",
            find_text_on_screen=lambda text, *_: (1, 1) if text == "Use next" and self.screen == "question" else None,
            _is_party_menu_visible=lambda: self.screen == "party",
            active_mon_has_fainted=lambda: self.fainted,
            _get_current_battle_mon_index=lambda: 0,
            get_party=lambda: self.party,
            is_usable_damaging_move=lambda move: move == TACKLE,
            press_and_wait=self.press,
            answer_yes_no=self.answer,
            _choose_party_member=self.choose,
        )
        self.stub(_progress, look_at_battle=lambda: "nothing new", get_screen_text=lambda: "")
        # `is_usable_damaging_move` is also used by the party data itself.
        self.enterContext(patch("modules.modes.gen2._party.is_usable_damaging_move", lambda move: move == TACKLE))

    def press(self, button, frames=1):
        if self.screen == "menu" and button == "A":
            if self.failed_attempts:
                self.failed_attempts -= 1
                self.screen = "text"
            else:
                self.in_battle = False
        elif self.screen == "text" and button == "B":
            self.screen = "question" if self.fainted else "menu"
        yield

    def answer(self, yes):
        self.answered = yes
        self.screen = "party"
        yield

    def choose(self, index):
        yield
        self.chosen.append(index)
        if self.selection_works:
            self.fainted = False
            self.screen = "menu"
        return self.selection_works

    def use_any_move(self):
        self.moves_used += 1
        self.trapped = self.moves_used < 3
        yield

    def test_a_failed_escape_is_tried_again(self):
        self.failed_attempts = 3
        finish(_flee.run_away_from_wild_battle())
        self.assertFalse(self.in_battle)

    def test_sends_out_another_one_when_the_game_insists(self):
        self.fainted, self.failed_attempts = True, 1
        frames, _ = finish(_flee.run_away_from_wild_battle())
        self.assertFalse(self.answered)
        self.assertEqual(self.chosen, [1])
        self.assertFalse(self.in_battle)
        self.assertLess(frames, 100)
        self.context.set_manual_mode.assert_not_called()

    def test_somebody_without_pp_is_better_than_nobody(self):
        self.party = [mon(0, 0), mon(1, egg=True), mon(2, 0), mon(3, pp=(0, 0, 0, 0))]
        self.assertIsNone(_battle._find_replacement())
        self.assertEqual(_battle.find_conscious_replacement(), 3)

    def test_nobody_is_left(self):
        self.party = [mon(0, 0), mon(1, 0), mon(2, egg=True)]
        self.fainted, self.screen = True, "party"
        finish(_flee.run_away_from_wild_battle())
        self.context.set_manual_mode.assert_called_once()
        self.assertIn("none that can battle", self.context.message)

    def test_a_choice_that_never_works_stops_the_bot(self):
        self.fainted, self.screen, self.selection_works = True, "party", False
        finish(_flee.run_away_from_wild_battle())
        self.assertEqual(self.chosen, [1] * _battle.MAX_PARTY_SELECTIONS)
        self.context.set_manual_mode.assert_called_once()

    def test_faint_action_stop(self):
        self.context.config.battle = Battle(faint_action="stop")
        self.fainted, self.screen = True, "question"
        finish(_flee.run_away_from_wild_battle())
        self.context.set_manual_mode.assert_called_once()
        self.assertEqual(self.chosen, [])

    def test_a_trapped_one_attacks_until_it_can_leave(self):
        self.trapped = True
        finish(_flee.run_away_from_wild_battle())
        self.assertEqual(self.moves_used, 3)
        self.assertFalse(self.in_battle)

    def test_a_shiny_that_traps_is_not_attacked(self):
        self.trapped = self.is_shiny = True
        finish(_flee.run_away_from_wild_battle())
        self.assertEqual(self.moves_used, 0)
        self.assertTrue(self.in_battle)
        self.context.set_manual_mode.assert_called_once()

    def test_an_escape_that_is_never_allowed(self):
        self.failed_attempts = 10_000
        with self.assertRaisesRegex(StuckError, "does not allow it"):
            finish(_flee.run_away_from_wild_battle())
        self.assertTrue(self.in_battle)

    def test_an_unknown_screen(self):
        self.screen = "unknown"
        with self.assertRaisesRegex(StuckError, "nothing new happened"):
            finish(_flee.run_away_from_wild_battle())
        self.assertTrue(self.in_battle)

    def test_a_refused_switch_goes_back_to_the_menu(self):
        self.screen = "party"
        pressed = []
        self.stub(_battle, press_and_wait=lambda button, _: iter(pressed.append(button) or ()))
        self.assertEqual(finish(_battle._continue_to_battle_menu()), (0, True))
        self.assertEqual((pressed, self.chosen), (["B"], []))

    def test_what_a_trapped_one_without_attacks_does_in_a_fight(self):
        self.stub(_battle, choose_best_move=lambda: None, active_mon_is_trapped=lambda: self.trapped)
        for action, free, trapped in (("flee", "run", "any_move"), ("rotate", "switch", "any_move"), ("stop",) * 3):
            self.context.config.battle = Battle(lead_cannot_battle_action=action)
            for self.trapped, expected in ((False, free), (True, trapped)):
                with self.subTest(action=action, trapped=self.trapped):
                    self.assertEqual(_battle._decide_turn(), expected)


class TestEndOfBattle(GameTest):
    def setUp(self):
        super().setUp()
        self.context.controller_stack = []
        self.context.stats = Mock()
        self.stop_if_full, self.plugins = Mock(), Mock(return_value=iter(()))
        self.stub(
            _listeners,
            get_battle_mode=lambda: 0,
            get_last_battle_outcome=lambda ran_away: BattleOutcome.RanAway,
            get_party_count=lambda: 1,
            get_current_box_count=lambda: 0,
            running_recovery=lambda: None,
            stop_if_storage_is_full=self.stop_if_full,
            plugin_battle_ended=self.plugins,
        )
        self.listener = _listeners.Gen2BattleListener()
        self.listener._in_battle = True
        self.listener._encounter = Mock(recovery_id=None)
        self.listener._action = BattleAction.RunAway
        self.listener._caught_before = 1

    def assert_everything_happened_once(self):
        self.listener.handle_frame(None, Mock())
        self.context.stats.log_end_of_battle.assert_called_once()
        self.plugins.assert_called_once()
        self.stop_if_full.assert_called_once()

    def test_without_a_mode_on_the_last_frame(self):
        self.context.bot_mode = "Manual"
        self.listener.handle_frame(None, Mock())
        self.assert_everything_happened_once()

    def test_a_mode_that_fails(self):
        mode = Mock()
        mode.on_battle_ended.side_effect = BotModeError("no")
        with self.assertRaises(BotModeError):
            self.listener.handle_frame(mode, Mock())
        self.assert_everything_happened_once()


class TestChoosingABox(GameTest):
    def setUp(self):
        super().setUp()
        self.box = 1
        self.missed_presses = 0
        self.confirmed = None
        self.stub(
            _pokecenter,
            screen_text_contains=lambda text: text in ("CURRENT", "BOX12"),
            get_cursor_positions=lambda: [(1, 5)],
            get_number_of_boxes=lambda: 12 if self.context.rom.is_gen1 else 14,
            tap_and_wait=self.tap,
            read_symbol=lambda symbol, size: [self.box - 1],
            get_list_position=lambda: self.box - 1,
        )

    def tap(self, button, frames):
        if button == "A":
            self.confirmed = self.box
        elif self.missed_presses:
            self.missed_presses -= 1
        else:
            self.box += 1 if button == "Down" else -1
        yield

    def test_first_and_last_box_in_both_generations(self):
        for is_gen1, last in ((True, 12), (False, 14)):
            self.context.rom.is_gen1 = is_gen1
            for start, target in ((1, last), (last, 1), (5, 5), (3, 4)):
                with self.subTest(is_gen1=is_gen1, start=start, target=target):
                    self.box = start
                    finish(_pokecenter._choose_box_in_list(target))
                    self.assertEqual(self.confirmed, target)

    def test_presses_that_go_unnoticed(self):
        self.missed_presses = 5
        finish(_pokecenter._choose_box_in_list(9))
        self.assertEqual(self.confirmed, 9)

    def test_nothing_is_confirmed_on_an_unknown_screen(self):
        for stand_in in (
            {"get_list_position": lambda: 200},
            {"get_cursor_positions": Mock(side_effect=[[(1, 5)], [(7, 3)]])},
            {"screen_text_contains": lambda text: False},
        ):
            with self.subTest(stand_in=list(stand_in)), patch.multiple(_pokecenter, **stand_in):
                with self.assertRaises(BotModeError):
                    finish(_pokecenter._choose_box_in_list(9))
        self.assertIsNone(self.confirmed)

    def test_buttons_that_never_work(self):
        self.missed_presses = 10_000
        with self.assertRaisesRegex(BotModeError, "Could not select box 9"):
            finish(_pokecenter._choose_box_in_list(9))
        self.assertIsNone(self.confirmed)


class TestChoosingABall(GameTest):
    def test_moves_to_the_ball_and_uses_it(self):
        position, shown = [0], []

        def tap(button, _):
            position[0] += {"Down": 1, "Up": -1}.get(button, 0)
            if button == "A":
                shown.append(position[0])
            yield

        def use(text):
            yield
            return text == "USE"

        self.enterContext(patch.object(_catch, "context", self.context))
        self.stub(
            _catch,
            get_battle_menu_cursor=lambda: None,
            _is_item_list_open=lambda: True,
            read_symbol=lambda *_, **__: [_catch.GEN2_BALL_POCKET],
            get_list_position=lambda: position[0],
            tap_and_wait=tap,
            find_text_on_screen=lambda text: (1, 1) if shown else None,
            select_menu_entry=use,
        )
        self.assertTrue(finish(_catch._throw_ball(3))[1])
        self.assertEqual(shown, [3])


def at_once(result):
    """Stands in for `over_frames()`, with a search that is done already."""
    return result
    yield


class TestRest(GameTest):
    SPOT = ((24, 3), (12, 6))

    def setUp(self):
        super().setUp()
        self.party = [mon(0), mon(1)]
        self.position = self.SPOT
        self.search_path = Mock(return_value=[])
        self.done = []
        self.stub(
            _rest,
            get_party=lambda: self.party,
            get_lead=lambda: self.party[0],
            get_current_position=lambda: self.position,
            current_node=lambda: PathNode(self.SPOT[0], *self.SPOT[1]),
            search_path=self.search_path,
            over_frames=at_once,
            path_length_to=lambda *_, **__: None,
            is_usable_damaging_move=lambda move: move == TACKLE,
            heal_in_pokemon_center=lambda: iter(self.done.append("heal") or ()),
            travel_to_location=lambda *spot: iter(self.done.append(spot) or ()),
        )
        self.enterContext(patch("modules.modes.gen2._party.is_usable_damaging_move", lambda move: move == TACKLE))
        self.rest = _rest.Rest(*self.SPOT)

    def test_when_the_lead_needs_it(self):
        for lead, expected in (
            (mon(), False),
            (mon(hp=4), False),
            (mon(hp=3), True),
            (mon(hp=0), True),
            (mon(status=8), True),
            (mon(pp=(0, 0, 0, 0)), True),
            # It has never had an attack, so healing would not help.
            (mon(moves=(GROWL, 0, 0, 0), pp=(0, 0, 0, 0)), False),
        ):
            with self.subTest(lead=lead):
                self.party[0] = lead
                self.assertEqual(self.rest.is_needed(), expected)

    def test_heals_and_goes_back(self):
        self.party[0] = mon(hp=1)
        finish(self.rest.take())
        self.assertEqual(self.done, ["heal", self.SPOT])

    def test_goes_back_after_a_lost_battle(self):
        self.position = ((26, 5), (3, 3))
        self.assertTrue(self.rest.is_needed())
        finish(self.rest.take())
        self.assertEqual(self.done, [self.SPOT])

    def test_without_a_way_it_goes_on_while_somebody_is_fit(self):
        self.party[0] = mon(hp=0)
        self.search_path.side_effect = NoPathFound()
        finish(self.rest.take())
        self.assertEqual(self.done, [])
        self.assertFalse(self.rest.is_needed())

    def test_without_a_way_and_anybody_fit_it_stops(self):
        self.party = [mon(0, 0), mon(1, 2)]
        self.search_path.side_effect = NoPathFound()
        self.assertTrue(self.rest.is_needed())
        with self.assertRaisesRegex(BotModeError, "too weak"):
            finish(self.rest.take())
        self.assertTrue(self.rest.is_needed())
        self.assertEqual(self.done, [])


if __name__ == "__main__":
    unittest.main()
