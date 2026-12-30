"""Drive the actual Game Boy listener at battle boundaries with local recording plugins."""

import unittest
from unittest import mock

from modules import plugins
from modules.battle_state import BattleOutcome, EncounterType
from modules.context import BotContext
from modules.modes import BattleAction
from modules.modes import BotModeError
from modules.modes.gen2 import _catch, _listeners
from modules.plugin_interface import BotPlugin


class Recorder(BotPlugin):
    def __init__(self):
        self.events = []

    def on_battle_started(self, encounter):
        self.events.append("wild" if encounter else "trainer")

    def on_wild_encounter_visible(self, encounter):
        self.events.append("visible")

    def on_logging_encounter(self, encounter):
        self.events.append("logged")

    def on_battle_ended(self, outcome):
        self.events.append(outcome)

    def on_config_reload(self):
        self.events.append("reload")


class TestEvents(unittest.TestCase):
    def setUp(self):
        self.listener = _listeners.Gen2BattleListener()
        self.mode = mock.Mock(fights_trainer_battles=True)
        self.mode.on_battle_started.return_value = BattleAction.Catch
        self.ctx = BotContext("Spin")
        self.ctx.stats = mock.Mock()
        self.plugin = Recorder()
        self.plugins = [self.plugin]
        self.enterContext(mock.patch.object(plugins, "plugins", self.plugins))
        for module in (_listeners, _catch, plugins):
            self.enterContext(mock.patch.object(module, "context", self.ctx))
        self.ctx.emulator = mock.Mock(**{"get_speed_factor.return_value": 1.0})
        self.ctx.bot_mode_instance = self.mode
        self.mode.handles_full_box = False
        self.has_space = True
        self.enterContext(mock.patch.object(_catch, "has_space_for_pokemon", lambda: self.has_space))
        self.enterContext(mock.patch("modules.gui.desktop_notification.desktop_notification"))
        self.info = mock.Mock(is_repeat=False)
        self.enterContext(mock.patch.object(_listeners.EncounterInfo, "create", return_value=self.info))
        self.battle = 1
        self.party_size = 1
        for name, function in {
            "get_battle_mode": lambda: self.battle,
            "is_battle_intro_text_visible": lambda: True,
            "get_wild_opponent": lambda: mock.Mock(is_shiny=False),
            "get_party_count": lambda: self.party_size,
            "get_current_box_count": lambda: 0,
            "get_last_battle_outcome": lambda ran_away: BattleOutcome.Won,
            "log_encounter": lambda encounter: (
                None if encounter.is_repeat else plugins.plugin_logging_encounter(encounter)
            ),
        }.items():
            self.enterContext(mock.patch.object(_listeners, name, function))

    def frames(self):
        for _ in range(2):
            self.listener.handle_frame(self.mode, mock.Mock())

    def test_caught_in_manual_or_automatic_is_reported_once_after_logging(self):
        for mode in ("Spin", "Manual"):
            self.plugin.events.clear()
            self.ctx.bot_mode = mode
            self.battle = 1
            self.frames()
            self.party_size += 1
            self.battle = 0
            self.frames()
            plugins.plugin_config_reloaded()
            self.assertEqual(self.plugin.events, ["wild", "visible", "logged", BattleOutcome.Caught, "reload"])

    def test_pending_restored_encounter_only_announces_new_outcome(self):
        self.info.is_repeat = True
        self.frames()
        self.battle = 0
        self.frames()
        self.assertEqual(self.plugin.events, [BattleOutcome.Won])
        self.ctx.stats.log_end_of_battle.assert_called_once_with(BattleOutcome.Won, self.info)

    def test_trainer_lifecycle(self):
        with mock.patch.multiple(_listeners, describe_trainer_fight=mock.DEFAULT, log_trainer_fight=mock.DEFAULT):
            self.battle = 2
            self.frames()
            self.battle = 0
            self.frames()
        self.assertEqual(self.plugin.events, ["trainer", BattleOutcome.Won])

    def test_plugin_generator_precedes_controller_and_observer_error_is_isolated(self):
        class Broken(BotPlugin):
            def on_wild_encounter_visible(self, encounter):
                yield
                raise ValueError("observer error")

            def on_config_reload(self):
                raise RuntimeError("bad reload")

        self.plugins.insert(0, Broken())
        with mock.patch("modules.console.console") as report:
            self.frames()
            self.assertEqual(self.ctx.controller_stack[0].__name__, "catch_wild_battle")
            list(self.ctx.controller_stack[-1])
            plugins.plugin_config_reloaded()
            self.assertEqual(report.print.call_count, 2)
            self.assertEqual(report.print_exception.call_count, 2)
        self.ctx.emulator.reset_held_buttons.assert_called_once()
        self.assertEqual(self.plugin.events, ["wild", "logged", "visible", "reload"])

    def test_a_waiting_plugin_does_not_hide_events_from_the_next_one(self):
        class Waiting(BotPlugin):
            def on_battle_started(self, encounter):
                yield

            on_wild_encounter_visible = on_logging_encounter = on_battle_ended = on_battle_started

            def on_config_reload(self):
                yield

        self.plugins.insert(0, Waiting())
        self.ctx.bot_mode = "Manual"
        self.frames()
        self.battle = 0
        self.frames()
        plugins.plugin_config_reloaded()
        self.assertEqual(self.plugin.events, ["wild", "visible", "logged", BattleOutcome.Won, "reload"])

        # Outside manual mode, only the events that may delay the bot wait.
        self.plugin.events.clear()
        self.ctx.bot_mode = "Spin"
        plugins.plugin_logging_encounter(self.info)
        plugins.plugin_config_reloaded()
        self.assertEqual(self.plugin.events, ["logged", "reload"])

    def test_a_plugin_can_stop_the_bot_without_losing_the_encounter(self):
        class Stopping(BotPlugin):
            def on_battle_started(self, encounter):
                raise BotModeError("enough")

        self.plugins.insert(0, Stopping())
        with self.assertRaisesRegex(BotModeError, "enough"):
            self.frames()
        self.assertEqual(self.plugin.events, ["wild", "logged"])
        self.assertEqual(self.ctx.controller_stack, [])

    def test_a_catch_that_fills_the_storage_is_saved_before_the_bot_stops(self):
        self.has_space = False
        self.frames()
        catch = self.ctx.controller_stack[0]
        self.party_size += 1
        self.battle = 0
        self.frames()
        self.assertEqual((self.ctx.bot_mode, self.ctx.controller_stack), ("Spin", [catch]))

        # Without a catch, the listener still stops right away.
        self.mode.on_battle_started.return_value = BattleAction.RunAway
        self.battle = 1
        self.frames()
        self.battle = 0
        self.frames()
        self.assertEqual(self.ctx.bot_mode, "Manual")
        self.assertIn("full", self.ctx.message)

    def test_roamer_escape_is_logged_as_fled_after_a_throw(self):
        self.info.type = EncounterType.Roamer
        with mock.patch.object(_listeners, "get_last_battle_outcome", return_value=BattleOutcome.Draw):
            self.frames()
            self.battle = 0
            self.frames()
        self.ctx.stats.log_end_of_battle.assert_called_once_with(BattleOutcome.OpponentFled, self.info)
        self.assertEqual(self.plugin.events[-1], BattleOutcome.OpponentFled)
        self.assertEqual(self.ctx.bot_mode, "Spin")

    def test_a_catch_that_was_given_up_is_logged_as_an_escape(self):
        def give_up(on_give_up, **_):
            on_give_up()
            yield

        def outcome(ran_away):
            return BattleOutcome.RanAway if ran_away else BattleOutcome.Draw

        with (
            mock.patch.object(_listeners, "get_last_battle_outcome", side_effect=outcome),
            mock.patch.object(_listeners, "catch_wild_battle", side_effect=give_up),
        ):
            self.frames()
            for controller in list(self.ctx.controller_stack):
                list(controller)
            self.battle = 0
            self.frames()
        self.ctx.stats.log_end_of_battle.assert_called_once_with(BattleOutcome.RanAway, self.info)
        self.assertIs(self.info.battle_action, BattleAction.RunAway)

    def test_a_safari_escape_is_logged_as_fled_but_a_catch_is_not(self):
        for caught, expected in ((0, BattleOutcome.OpponentFled), (1, BattleOutcome.Caught)):
            with self.subTest(expected), mock.patch.object(_listeners, "is_safari_battle", return_value=True):
                self.battle = 1
                self.frames()
                self.party_size += caught
                self.battle = 0
                self.frames()
                self.ctx.stats.log_end_of_battle.assert_called_with(expected, self.info)

    def test_only_an_ordinary_roamer_may_flee(self):
        from modules.encounter import EncounterValue

        self.mode.catch_ball_limit = None
        for value in EncounterValue:
            self.info.value = value
            self.battle = 1
            with mock.patch.object(_listeners, "catch_wild_battle") as catch:
                self.frames()
                catch.assert_called_once_with(
                    may_flee=value is EncounterValue.Roamer, max_balls=None, on_give_up=mock.ANY
                )
            self.battle = 0
            self.frames()

    def test_shiny_buffer_uses_each_generations_dvs_and_restores_video(self):
        from pathlib import Path
        from modules.built_in_plugins import generate_encounter_media as media
        from modules.encounter import EncounterValue

        for gen1, position in ((True, 12), (False, 6)):
            with (
                mock.patch.object(media, "context") as ctx,
                mock.patch.object(media, "run_until_done") as run_until_done,
                mock.patch("modules.modes.gen2._util.get_battle_mode", return_value=1),
                mock.patch("modules.memory.read_symbol", return_value=bytes.fromhex("2aaa")) as read,
            ):
                ctx.rom.is_gen1 = gen1
                ctx.profile.path = Path("profile")
                ctx.bot_mode = "Spin"
                ctx.video = False
                observer = media.GenerateEncounterMediaPlugin()
                observer.handle_frame(self.mode, mock.Mock())
                read.assert_called_once_with("wEnemyMon", offset=position, size=2)
                self.assertTrue(ctx.video)
                info = mock.Mock(value=EncounterValue.Shiny)
                info.pokemon.species_name_for_stats = "Pidgey"
                observer.on_battle_started(info)
                observer.on_wild_encounter_visible(info)
                run_until_done.assert_called_once()
                self.assertTrue(info.gif_path.name.endswith("_Pidgey.gif"))
                self.assertFalse(ctx.video)

    def test_legacy_plugin_hooks_still_default_to_no_action(self):
        self.plugins[:] = [BotPlugin()]
        self.assertFalse(plugins.plugin_judge_encounter(mock.Mock()))
        self.assertEqual(list(plugins.plugin_battle_started(None)), [])
        self.assertEqual(list(plugins.plugin_battle_ended(BattleOutcome.Won)), [])
