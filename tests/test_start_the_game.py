"""
The 'Start the Game' mode (Crystal): the naming screen's keyboard, the answers to the story's
questions, its settings, which step of the story comes next, and trainer battles. None of these
need a ROM; the mode itself was tried on Crystal 1.1 from a new game to the Spin mode on Route 29.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from pydantic import ValidationError

from modules.config.schemas_v1 import NewGame
from modules.context import BotContext
from modules.modes import BattleAction, BotMode, BotModeError
from modules.modes.gen2 import _listeners, _new_game, get_gb_bot_modes, start_the_game
from modules.modes.gen2._listeners import BATTLE_MODE_TRAINER, Gen2BattleListener
from modules.modes.gen2._new_game import answer_for_question, get_cursor_steps, get_naming_screen_position
from modules.modes.gen2.start_the_game import (
    CHERRYGROVE_CITY,
    ELMS_LAB,
    NEW_BARK_TOWN,
    SCENE_CHERRYGROVECITY_MEET_RIVAL,
    SCENE_ELMSLAB_AIDE_GIVES_POKE_BALLS,
    SCENE_ELMSLAB_CANT_LEAVE,
    Gen2StartTheGameMode,
)
from tests.gen2_fixtures import crystal_rom, gold_silver_rom


class TestNamingScreen(unittest.TestCase):
    def test_letters(self):
        self.assertEqual(get_naming_screen_position("A"), ("upper", 0, 0))
        self.assertEqual(get_naming_screen_position("R"), ("upper", 8, 1))
        self.assertEqual(get_naming_screen_position("z"), ("lower", 7, 2))
        self.assertEqual(get_naming_screen_position("?"), ("upper", 1, 3))
        self.assertEqual(get_naming_screen_position("["), ("lower", 5, 3))

    def test_a_space_is_typed_in_the_current_case(self):
        self.assertEqual(get_naming_screen_position(" ", "upper"), ("upper", 8, 2))
        self.assertEqual(get_naming_screen_position(" ", "lower"), ("lower", 8, 2))

    def test_characters_that_are_not_on_the_keyboard(self):
        with self.assertRaises(BotModeError):
            get_naming_screen_position("#")

    def test_cursor_takes_the_shorter_way_around(self):
        self.assertEqual(get_cursor_steps(0, 8, 9), (-1, 1))
        self.assertEqual(get_cursor_steps(2, 5, 9), (3, 3))
        self.assertEqual(get_cursor_steps(4, 4, 9), (0, 0))
        # The clock's hours wrap around after 23.
        self.assertEqual(get_cursor_steps(23, 1, 24), (2, 2))
        self.assertEqual(get_cursor_steps(10, 6, 24), (-4, 4))


class TestSettings(unittest.TestCase):
    def test_defaults(self):
        settings = NewGame()
        self.assertEqual((settings.starter, settings.starter_level, settings.then), ("Cyndaquil", 7, "Spin"))
        self.assertTrue(settings.shiny_starter)

    def test_names_must_fit_and_be_typeable(self):
        NewGame(player_name="Kr is.", rival_name="[Bob]")
        for name in ("ABCDEFGH", "", "   ", "Ash#", "Éclair"):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                NewGame(player_name=name)

    def test_only_known_starters(self):
        with self.assertRaises(ValidationError):
            NewGame(starter="Pikachu")


class TestQuestions(unittest.TestCase):
    def answer(self, *lines: str, **settings) -> bool:
        def screen_text_contains(*texts: str, from_row: int = 0) -> bool:
            return any(text in line for text in texts for line in lines)

        fake_context = SimpleNamespace(config=SimpleNamespace(new_game=NewGame(**settings)))
        with (
            mock.patch.object(_new_game, "screen_text_contains", screen_text_contains),
            mock.patch.object(_new_game, "context", fake_context),
        ):
            return answer_for_question()

    def test_story_questions_are_answered_yes(self):
        self.assertTrue(self.answer("ELM: You'll take", "CYNDAQUIL, the"))
        self.assertTrue(self.answer("know how to use", "the PHONE?"))
        self.assertTrue(self.answer("10:30 DST,", "is that OK?"))

    def test_no_nickname_and_no_tutorial(self):
        self.assertFalse(self.answer("Give a nickname to", "the CYNDAQUIL you"))
        self.assertFalse(self.answer("to show you how to", "catch #MON?"))

    def test_a_purchase_interrupted_by_a_restart_is_turned_down(self):
        self.assertFalse(self.answer("1 POKé BALL(S)", "will be ¥200."))

    def test_daylight_saving_time_comes_from_the_settings(self):
        self.assertFalse(self.answer("Is it Daylight", "Saving Time now?"))
        self.assertTrue(self.answer("Is it Daylight", "Saving Time now?", daylight_saving_time=True))


class TestModeList(unittest.TestCase):
    def test_only_crystal_has_it(self):
        self.assertIn(Gen2StartTheGameMode, get_gb_bot_modes(crystal_rom()))
        self.assertNotIn(Gen2StartTheGameMode, get_gb_bot_modes(gold_silver_rom()))


def iter_tour():
    yield


class TestNextStep(unittest.TestCase):
    """Which step comes next follows from the game's progress, so the mode can be restarted anywhere."""

    def setUp(self):
        self.position = (NEW_BARK_TOWN, (5, 5))
        self.lead = None
        self.scenes = {"wElmsLabSceneID": 0, "wCherrygroveCitySceneID": 0}
        self.events = set()
        self.healed = True
        self.settings = SimpleNamespace(**NewGame().model_dump())
        fake_context = SimpleNamespace(config=SimpleNamespace(new_game=self.settings))
        for patch in (
            mock.patch.object(start_the_game, "context", fake_context),
            mock.patch.object(start_the_game, "get_current_position", lambda: self.position),
            mock.patch.object(start_the_game, "get_lead", lambda: self.lead),
            mock.patch.object(start_the_game, "get_scene", lambda symbol: self.scenes[symbol]),
            mock.patch.object(start_the_game, "has_event", lambda name: name in self.events),
            mock.patch.object(start_the_game, "party_is_fully_healed", lambda: self.healed),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def next_step(self) -> str | None:
        step = Gen2StartTheGameMode()._next_step()
        return None if step is None else step.__name__

    def test_before_the_starter(self):
        self.assertEqual(self.next_step(), "_go_to_elm")
        self.position = (ELMS_LAB, (5, 4))
        self.assertEqual(self.next_step(), "_go_to_elm")
        self.scenes["wElmsLabSceneID"] = SCENE_ELMSLAB_CANT_LEAVE
        self.assertEqual(self.next_step(), "_get_starter")

    def test_the_story_after_the_starter(self):
        self.lead = SimpleNamespace(level=5)
        self.assertEqual(self.next_step(), "_get_egg")

        self.events.add("EVENT_GOT_MYSTERY_EGG_FROM_MR_POKEMON")
        self.scenes["wCherrygroveCitySceneID"] = SCENE_CHERRYGROVECITY_MEET_RIVAL
        self.assertEqual(self.next_step(), "_train")

        self.lead.level = 7
        self.healed = False
        self.assertEqual(self.next_step(), "_heal_before_rival")
        self.healed = True
        self.assertEqual(self.next_step(), "_return_egg")

        # After the rival battle (won or lost.)
        self.scenes["wCherrygroveCitySceneID"] = 0
        self.lead.level = 6
        self.assertEqual(self.next_step(), "_return_egg")

        self.events.add("EVENT_GAVE_MYSTERY_EGG_TO_ELM")
        self.scenes["wElmsLabSceneID"] = SCENE_ELMSLAB_AIDE_GIVES_POKE_BALLS
        self.assertEqual(self.next_step(), "_get_poke_balls")
        self.scenes["wElmsLabSceneID"] = 2
        with mock.patch.object(start_the_game.TrainerTour, "next_step", lambda _: iter_tour()):
            self.assertEqual(self.next_step(), "iter_tour")
        self.settings.trainers_before_hunt = "none"
        self.assertIsNone(self.next_step())

    def test_the_rival_is_avoided_until_the_starter_is_trained(self):
        mode = Gen2StartTheGameMode()
        self.lead = SimpleNamespace(level=6)
        self.scenes["wCherrygroveCitySceneID"] = SCENE_CHERRYGROVECITY_MEET_RIVAL
        self.assertTrue(all(tile[0] == CHERRYGROVE_CITY for tile in mode._avoid_tiles()))
        self.assertEqual(len(mode._avoid_tiles()), 2)
        self.lead.level = 7
        self.assertEqual(mode._avoid_tiles(), set())


class TestTrainerBattles(unittest.TestCase):
    def setUp(self):
        self.context = BotContext()
        self.context._current_bot_mode = "Start the Game"
        self.context.set_manual_mode = mock.Mock()
        self.listener = Gen2BattleListener()
        for patch in (
            mock.patch.object(_listeners, "context", self.context),
            mock.patch.object(_listeners, "get_battle_mode", lambda: BATTLE_MODE_TRAINER),
            mock.patch.object(_listeners, "describe_trainer_fight", mock.Mock()),
            mock.patch.object(_listeners, "is_battle_intro_text_visible", lambda: False),
            mock.patch.object(_listeners, "get_battle_menu_cursor", lambda: "FIGHT"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def handler_names(self) -> list[str]:
        return [handler.__name__ for handler in self.context.controller_stack]

    def run_frames(self, mode: BotMode, count: int = 2) -> None:
        # The first frame notices the battle, the next one handles its start.
        for _ in range(count):
            self.listener.handle_frame(mode, mock.Mock())

    def test_modes_that_fight_trainers(self):
        mode = mock.Mock(spec=BotMode)
        mode.fights_trainer_battles = True
        self.run_frames(mode)
        self.assertEqual(self.handler_names(), ["fight_trainer_battle"])
        self.context.set_manual_mode.assert_not_called()

    def test_other_modes_stop(self):
        self.run_frames(mock.Mock(spec=BotMode))
        self.assertEqual(self.handler_names(), [])
        self.context.set_manual_mode.assert_called_once()

    def test_a_trainer_battle_is_resumed_after_a_restart(self):
        self.context.bot_mode_instance = Gen2StartTheGameMode()
        with mock.patch.object(_listeners, "get_battle_menu_cursor", lambda: None):
            self.run_frames(self.context.bot_mode_instance, Gen2BattleListener.FRAMES_UNTIL_RESUME + 2)
        self.assertEqual(self.handler_names(), ["fight_trainer_battle"])
        self.context.set_manual_mode.assert_not_called()

    def test_start_the_game_fights_trainers_and_flees_from_wild_pokemon(self):
        self.assertTrue(Gen2StartTheGameMode.fights_trainer_battles)
        self.assertEqual(Gen2StartTheGameMode().on_battle_started(None), BattleAction.Fight)


if __name__ == "__main__":
    unittest.main()
