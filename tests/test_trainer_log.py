"""
Tests for the log of trainer battles and rematch rounds: the stats database, who the opponent is, what a
round writes down, and the data of the dashboard's Fights page. These do not need a ROM.

Run with: python -m unittest tests.test_trainer_log
"""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from modules.battle_state import BattleOutcome
from modules.context import BotContext
from modules.modes._interface import BotModeError
from modules.modes.gen2 import _listeners, _rematch, _shopping, _trainer_log, mew_glitch
from modules.modes.gen2._berries import FRUIT_TREES
from modules.modes.gen2._rematch import RematchRound
from modules.modes.gen2.mew_glitch import Gen1MewGlitchMode
from modules.modes.gen2.spin import Gen2SpinMode
from modules.roms import ROM, ROMLanguage
from modules.stats import StatsDatabase, current_schema_version
from modules.stats_trainer_log import TrainerFight
from modules.web.dashboard import DashboardData


def _rom(title: str, code: str) -> ROM:
    return ROM(Path(f"{code}.gbc"), title, title, code, ROMLanguage.English, "01", 0)


def nothing(*args, **kwargs):
    return
    yield


class WithDatabase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "crystal"
        path.mkdir()
        self.databases = []
        self.profile = SimpleNamespace(path=path, rom=_rom("PM_CRYSTAL", "BYT"))
        self.stats = self.open_database()

    def open_database(self) -> StatsDatabase:
        database = StatsDatabase(self.profile)
        self.addCleanup(database._connection.close)
        self.addCleanup(database.trainer_log._writer.close)
        self.databases.append(database)
        return database

    def open_shared_database(self, name: str, rom: ROM) -> StatsDatabase:
        """:return: The same database, as another profile that shares it opens it."""
        path = self.profile.path.parent / name
        path.mkdir()
        with mock.patch("modules.stats.get_stats_database_path", return_value=self.stats.database_path):
            database = StatsDatabase(SimpleNamespace(path=path, rom=rom))
        self.addCleanup(database._connection.close)
        self.addCleanup(database.trainer_log._writer.close)
        self.databases.append(database)
        return database

    def fight(self, trainer="Youngster Joey", money_before=1000, round_=None, may_be_undone=False) -> TrainerFight:
        start = datetime.now(timezone.utc) - timedelta(seconds=70)
        return TrainerFight(trainer, "ROUTE_30", "Spin", money_before, round_, start, may_be_undone)

    def dashboard(self, game=None, profile=None) -> dict:
        for database in self.databases:
            self.assertTrue(database.trainer_log.flush())
        return DashboardData(self.stats.database_path, "crystal").fights(game, profile)


class TestDatabase(WithDatabase):
    def test_a_round_with_its_fights_and_stops(self):
        log = self.stats.trainer_log
        log.start_round("scheduled", "17:45", "17:46", "Spin", 1000, 12)
        round_ = log.current_round
        log.log_fight(self.fight(round_=round_), BattleOutcome.Won, 1064)
        log.log_event("berry", "Berry (Route 29)")
        log.log_fight(self.fight("Bug Catcher Wade", 1064, round_), BattleOutcome.Lost, 1064)
        log.finish_round("lost", 532, 12)
        self.assertIsNone(log.current_round)

        data = self.dashboard()
        (entry,) = data["rounds"]
        self.assertEqual((entry["slot"], entry["game_time"], entry["result"]), ("17:45", "17:46", "lost"))
        self.assertEqual((entry["money_before"], entry["money_after"]), (1000, 532))
        self.assertEqual(
            [(fight["trainer"], fight["outcome"], fight["prize_money"]) for fight in entry["fights"]],
            [("Youngster Joey", "Won", 64), ("Bug Catcher Wade", "Lost", 0)],
        )
        self.assertEqual(entry["events"], [{"kind": "berry", "text": "Berry (Route 29)"}])
        self.assertEqual(data["totals"], {"rounds": 1, "won": 1, "lost": 1, "prize_money": 64})

    def test_fights_outside_a_round_are_listed_newest_first(self):
        for trainer in ("Leader Falkner", "Leader Bugsy"):
            self.stats.trainer_log.log_fight(self.fight(trainer), BattleOutcome.Won, 1000)
        data = self.dashboard()
        self.assertEqual([fight["trainer"] for fight in data["fights"]], ["Leader Bugsy", "Leader Falkner"])
        self.assertEqual({fight["round_id"] for fight in data["fights"]}, {None})
        self.assertEqual(data["rounds"], [])

    def test_a_round_that_was_cut_off_is_stopped_at_the_next_start(self):
        self.stats.trainer_log.start_round("balls", None, "09:12", "Spin", 1000, 3)
        self.assertIsNone(self.dashboard()["rounds"][0]["result"])
        self.open_database()
        self.assertEqual(self.dashboard()["rounds"][0]["result"], "stopped")

    def test_another_profile_does_not_stop_a_round_that_is_going_on(self):
        self.stats.trainer_log.start_round("balls", None, "09:12", "Spin", 1000, 3)
        other = self.open_shared_database("crystal2", self.profile.rom)
        self.assertIsNone(self.dashboard()["rounds"][0]["result"])

        other.trainer_log.start_round("money", None, "10:00", "Spin", 100, 3)
        self.open_database()
        results = {entry["reason"]: entry["result"] for entry in self.dashboard()["rounds"]}
        self.assertEqual(results, {"balls": "stopped", "money": None})

    def test_games_without_shiny_phases_can_be_picked(self):
        self.stats._execute_write(
            "INSERT INTO shiny_phases (shiny_phase_id, start_time, game) VALUES (1, '2026-01-01', 'Crystal')"
        )
        self.stats._commit()
        self.stats.trainer_log.log_fight(self.fight(), BattleOutcome.Won, 1064)
        yellow = self.open_shared_database("yellow", _rom("POKEMON YELLOW", "APS"))
        yellow.trainer_log.log_fight(self.fight("Lass"), BattleOutcome.Won, 1064)
        gold = self.open_shared_database("gold", _rom("POKEMON_GLD", "AAU"))
        gold.trainer_log.start_round("balls", None, "09:12", "Spin", 1000, 3)

        data = self.dashboard(yellow.game)
        self.assertEqual(data["games"], ["Crystal", *sorted((yellow.game, gold.game))])
        self.assertEqual(data["game"], yellow.game)
        self.assertEqual([fight["trainer"] for fight in data["fights"]], ["Lass"])
        self.assertEqual(self.dashboard(gold.game)["totals"]["rounds"], 1)

    def test_only_the_picked_game(self):
        self.stats._execute_write(
            "INSERT INTO shiny_phases (shiny_phase_id, start_time, game) VALUES (1, '2026-01-01', 'Crystal'), "
            "(2, '2026-01-01', 'Yellow')"
        )
        self.stats._commit()
        self.stats.trainer_log.log_fight(self.fight(), BattleOutcome.Won, 1064)
        self.assertEqual(self.dashboard("Crystal")["totals"]["won"], 1)
        self.assertEqual(self.dashboard("Yellow")["totals"]["won"], 0)
        self.assertEqual(self.dashboard("Yellow")["fights"], [])

    def test_a_database_from_before_the_log(self):
        for table in ("rematch_rounds", "rematch_round_events", "trainer_fights"):
            self.stats._connection.execute(f"DROP TABLE {table}")
        self.stats._connection.execute("UPDATE schema_version SET version = 6")
        self.stats._connection.commit()
        self.assertEqual((self.dashboard()["rounds"], self.dashboard()["fights"]), ([], []))

        upgraded = self.open_database()
        self.assertEqual(upgraded._get_schema_version(), current_schema_version)
        self.assertEqual(len(list((self.profile.path / "backups").glob("stats_v6_*.db"))), 1)
        upgraded.trainer_log.log_fight(self.fight(), BattleOutcome.Won, 1064)
        self.assertEqual(len(self.dashboard()["fights"]), 1)

    def test_a_profile_without_a_database(self):
        data = DashboardData(self.profile.path / "missing.db", "crystal").fights()
        self.assertTrue(data["no_database"])
        self.assertEqual(data["rounds"], [])


class TestOpponentName(unittest.TestCase):
    def test_trainers_are_separated_by_ff(self):
        falkner, joey = bytes([0x85, 0x50, 1, 5, 16]), bytes([0x89, 0x8E, 0x50, 0, 4, 19])
        group = falkner + b"\xff" + joey + b"\xff" + b"\x00"
        self.assertEqual(_trainer_log.find_trainer_name(group, 1), bytes([0x85]))
        self.assertEqual(_trainer_log.find_trainer_name(group, 2), bytes([0x89, 0x8E]))

    def test_gen1_money_is_bcd(self):
        for is_gen1, data in ((True, bytes([0x01, 0x23, 0x45])), (False, (12345).to_bytes(3, "big"))):
            with (
                mock.patch.object(_trainer_log, "context", SimpleNamespace(rom=SimpleNamespace(is_gen1=is_gen1))),
                mock.patch.object(_trainer_log, "read_symbol", return_value=data),
            ):
                self.assertEqual(_trainer_log.read_money(), 12345)

    def describe(self, is_gen1: bool, symbols: dict, read_bytes=None) -> TrainerFight:
        """Describes a fight with only these symbols in the game's memory."""
        context = SimpleNamespace(
            rom=SimpleNamespace(is_gen1=is_gen1),
            bot_mode="Spin",
            stats=SimpleNamespace(trainer_log=SimpleNamespace(current_round=None)),
            emulator=SimpleNamespace(read_bytes=read_bytes),
        )
        with mock.patch.multiple(
            _trainer_log,
            context=context,
            read_symbol=lambda name, size: symbols[name],
            get_symbol=lambda name: (0x0E4000, name),
            decode_string=lambda data: bytes(data).split(b"\x50")[0].decode("ascii"),
            _read_map_name=lambda: "ROUTE_30",
        ):
            return _trainer_log.describe_trainer_fight()

    def test_what_cannot_be_read_does_not_matter(self):
        for is_gen1 in (True, False):
            with self.subTest(is_gen1=is_gen1):
                fight = self.describe(is_gen1, {})
                self.assertEqual((fight.trainer, fight.money_before), ("Unknown trainer", None))

    def test_a_gen1_trainer_without_a_name(self):
        fight = self.describe(True, {"wTrainerName": b"\x50", "wPlayerMoney": bytes(3)})
        self.assertEqual((fight.trainer, fight.money_before), ("Unknown trainer", 0))

    def test_a_rom_without_the_names(self):
        symbols = {
            "wOtherTrainerClass": bytes([22]),
            "wOtherTrainerID": bytes([3]),
            "wOTClassName": b"YOUNGSTER\x50",
            "wMoney": bytes([0, 1, 0]),
        }
        # The class's data ends before the third trainer.
        fight = self.describe(False, symbols, lambda address, size: b"\x00\x40" if size == 2 else b"JOEY\x50\x00\xff")
        self.assertEqual((fight.trainer, fight.money_before), ("Youngster #3", 256))
        symbols["wOTClassName"] = b"\x50"
        self.assertEqual(self.describe(False, symbols).trainer, "Trainer Class 22 #3")


class TestListener(WithDatabase):
    def setUp(self):
        super().setUp()
        self.context = BotContext()
        self.context._current_bot_mode = "Spin"
        self.context.stats = self.stats
        self.battle_mode = _listeners.BATTLE_MODE_TRAINER
        self.listener = _listeners.Gen2BattleListener()
        patches = mock.patch.multiple(
            _listeners,
            context=self.context,
            get_battle_mode=lambda: self.battle_mode,
            is_battle_intro_text_visible=lambda: False,
            get_battle_menu_cursor=lambda: "FIGHT",
            get_last_battle_outcome=lambda ran_away: BattleOutcome.Won,
            describe_trainer_fight=lambda **options: self.fight(round_=self.stats.trainer_log.current_round, **options),
        )
        # What `settle_attempt_fights()` and `log_trainer_fight()` read from the game.
        self.youngster_is_beaten = True
        self.log_context = SimpleNamespace(rom=SimpleNamespace(is_gen1=True), stats=self.stats)
        log_patches = mock.patch.multiple(
            _trainer_log,
            context=self.log_context,
            read_money=lambda: 1064,
            get_event_flag=lambda name: self.youngster_is_beaten,
        )
        for patch in (patches, log_patches):
            patch.start()
            self.addCleanup(patch.stop)

    def play_battle(self, mode) -> None:
        for battle_mode in (_listeners.BATTLE_MODE_TRAINER,) * 2 + (0,):
            self.battle_mode = battle_mode
            self.listener.handle_frame(mode, mock.Mock())

    def test_a_fight_in_a_round(self):
        mode = Gen2SpinMode()
        mode.rematch_round.running = True
        self.stats.trainer_log.start_round("scheduled", "05:45", "05:45", "Spin", 1000, 12)
        self.play_battle(mode)
        (fight,) = self.dashboard()["rounds"][0]["fights"]
        self.assertEqual((fight["outcome"], fight["prize_money"]), ("Won", 64))

    def play_mew_glitch_battle(self) -> Gen1MewGlitchMode:
        mode = Gen1MewGlitchMode()
        mode.fights_trainer_battles = True
        mode.starts_over_after_loss = True
        self.play_battle(mode)
        data = self.dashboard()
        self.assertEqual((data["fights"], data["totals"]["won"]), ([], 0))
        return mode

    def end_wild_battle(self, mode, caught: bool) -> None:
        self.listener._in_battle = True
        self.listener._encounter = mock.Mock()
        self.battle_mode = 0
        with (
            mock.patch.multiple(
                _listeners,
                get_party_count=lambda: 1 + caught,
                get_current_box_count=lambda: 0,
                stop_if_storage_is_full=lambda: None,
            ),
            mock.patch.object(self.stats, "log_end_of_battle"),
        ):
            self.listener._caught_before = 1
            self.listener.handle_frame(mode, mock.Mock())

    def test_battles_that_a_reset_undoes_are_not_logged(self):
        mode = self.play_mew_glitch_battle()
        self.end_wild_battle(mode, caught=False)
        with mock.patch.multiple(
            mew_glitch,
            context=self.context,
            soft_reset_to_overworld=nothing,
            get_current_position=lambda: mew_glitch.START,
        ):
            with mock.patch.object(mode, "_check_requirements"):
                list(mode._load_save())
        self.end_wild_battle(mode, caught=True)
        self.assertEqual(self.dashboard()["fights"], [])

    def test_a_catch_after_a_reset_by_hand_does_not_bring_the_battles_back(self):
        self.play_mew_glitch_battle()
        # The player loads the save from before the glitch and hunts something else.
        self.youngster_is_beaten = False
        self.end_wild_battle(Gen2SpinMode(), caught=True)
        self.youngster_is_beaten = True
        self.end_wild_battle(Gen2SpinMode(), caught=True)
        self.assertEqual(self.dashboard()["fights"], [])

    def test_the_battle_goes_on_if_it_cannot_be_logged(self):
        mode = Gen2SpinMode()
        mode.rematch_round.running = True
        broken = SimpleNamespace(rom=SimpleNamespace(is_gen1=False), stats=None, bot_mode="Spin")
        with (
            mock.patch.object(mode.rematch_round, "on_trainer_battle_ended") as on_ended,
            mock.patch.object(_listeners, "describe_trainer_fight", _trainer_log.describe_trainer_fight),
            mock.patch.object(_trainer_log, "context", broken),
        ):
            for battle_mode in (_listeners.BATTLE_MODE_TRAINER,) * 2:
                self.battle_mode = battle_mode
                self.listener.handle_frame(mode, mock.Mock())
            self.assertEqual(self.context.controller_stack[-1].__name__, "fight_trainer_battle")
            self.battle_mode = 0
            self.listener.handle_frame(mode, mock.Mock())
        on_ended.assert_called_once_with(BattleOutcome.Won)

    def test_battles_of_the_attempt_that_caught_mew_are_logged(self):
        mode = self.play_mew_glitch_battle()
        # The bot may be restarted in between. Another profile's catch does not matter.
        other = self.open_shared_database("yellow", self.profile.rom)
        other.trainer_log.keep_attempt_fights()
        self.assertEqual(self.dashboard()["fights"], [])
        self.context.stats = self.log_context.stats = self.stats = self.open_database()
        self.end_wild_battle(mode, caught=True)
        self.assertEqual([fight["prize_money"] for fight in self.dashboard()["fights"]], [64])

    def test_battles_are_logged_if_mew_was_caught_while_the_bot_restarted(self):
        context = SimpleNamespace(rom=SimpleNamespace(is_gen1=True), stats=self.stats)
        # Restarted before Mew is in the party (a battle that is still like the save), and after the battle.
        # On the title screen, the player has reset the game.
        for battle_modes, same_game, has_started, logged in (
            ((1, 0), (True, False), (True, True), 1),
            ((0, 0), (False,), (True, True, True, True), 1),
            ((1, 0), (True, False), (True, False), 0),
        ):
            with self.subTest(battle_modes=battle_modes, has_started=has_started):
                self.stats.trainer_log.drop_attempt_fights()
                self.stats._execute_write("DELETE FROM trainer_fights")
                self.stats._commit()
                self.play_mew_glitch_battle()
                with (
                    mock.patch.multiple(
                        mew_glitch,
                        context=context,
                        get_battle_mode=mock.Mock(side_effect=battle_modes),
                        game_has_started=mock.Mock(side_effect=has_started),
                        assert_game_has_started=lambda name: None,
                        is_saved_before_glitch=lambda: True,
                        _is_same_game_as_saved=mock.Mock(side_effect=same_game),
                        _battle_is_pending=lambda: True,
                    ),
                    self.assertRaises(BotModeError),
                ):
                    list(Gen1MewGlitchMode().run())
                self.assertEqual(len(self.dashboard()["fights"]), logged)


class TestRoundLog(WithDatabase):
    def setUp(self):
        super().setUp()
        self.round = RematchRound()
        self.money = 1000
        context = SimpleNamespace(
            stats=self.stats, bot_mode="Spin", config=SimpleNamespace(rematch=SimpleNamespace(rounds_per_day=4))
        )
        context.config.clock = SimpleNamespace(gen2_time_of_day="real")
        visits = [mock.Mock()]

        def one_visit():
            return visits.pop() if visits else None
            yield

        for patch in (
            mock.patch.multiple(
                _rematch,
                context=context,
                console=mock.Mock(),
                let_strongest_lead=nothing,
                wait_until_player_can_move=nothing,
                get_game_time=lambda: (11, 50),
                read_day=lambda: 3,
                read_money=lambda: self.money,
                count_all_balls=lambda: 12,
                map_name_for_key=lambda key: "Route 29",
            ),
            mock.patch.multiple(
                self.round,
                _make_calls=nothing,
                _round_reason=lambda: "scheduled",
                _care_for_party=nothing,
                _best_visit=one_visit,
            ),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.round._shopping = mock.Mock(shop=nothing)

    def run_round(self, visit) -> dict:
        with mock.patch.object(self.round, "_visit", visit):
            list(self.round.run())
        return self.dashboard()["rounds"][0]

    def test_done(self):
        def visit(*args, **kwargs):
            self.money += 64
            return False
            yield

        entry = self.run_round(visit)
        self.assertEqual((entry["reason"], entry["slot"], entry["game_time"]), ("scheduled", "11:45", "11:50"))
        self.assertEqual((entry["result"], entry["money_before"], entry["money_after"]), ("done", 1000, 1064))

    def test_lost(self):
        def visit(*args, **kwargs):
            return True
            yield

        self.assertEqual(self.run_round(visit)["result"], "lost")

    def test_only_the_first_round_after_a_slot_counts_for_it(self):
        self.round.memory.made = (3, 11 * 60 + 45)
        self.assertIsNone(self.run_round(nothing)["slot"])

    def test_cut_short(self):
        def visit(*args, **kwargs):
            yield

        with mock.patch.object(self.round, "_visit", visit):
            turn = self.round.run()
            next(turn)
            self.assertIsNone(self.dashboard()["rounds"][0]["result"])
            turn.close()
        entry = self.dashboard()["rounds"][0]
        self.assertEqual((entry["result"], entry["money_after"]), ("stopped", None))
        self.assertIsNone(self.stats.trainer_log.current_round)

    def skipped_by(self, steps) -> list[str]:
        """:return: What a round that takes these steps logs as skipped."""
        self.stats.trainer_log.start_round("scheduled", "11:45", "11:50", "Spin", 1000, 12)
        steps()
        self.stats.trainer_log.finish_round("done", 1000, 12)
        events = self.dashboard()["rounds"][0]["events"]
        self.assertEqual({event["kind"] for event in events}, {"skipped"} if events else set())
        return [event["text"] for event in events]

    def test_a_tree_out_of_reach(self):
        tree = FRUIT_TREES[0]
        _rematch.context.config.rematch.max_walk_steps = 100

        def no_routes(*args, **kwargs):
            return {}
            yield

        with mock.patch.multiple(_rematch, _find_routes=no_routes, reachable_flypoints=lambda: []):
            with mock.patch.object(self.round, "_candidate_visits", return_value=[(tree, 5.0)]):
                skipped = self.skipped_by(lambda: list(RematchRound._best_visit(self.round)))
        self.assertEqual(skipped, ["Berry (Route 29): out of reach"])

    def test_a_berry_that_was_not_picked(self):
        tree = FRUIT_TREES[0]

        def blocked(*args, **kwargs):
            raise BotModeError("the way is blocked")
            yield

        def no_room(*args, **kwargs):
            return False
            yield

        for travel_to, pick_fruit, reason in (
            (blocked, nothing, "the way is blocked"),
            (nothing, no_room, "the fruit stayed on the tree, the bag may be full"),
        ):
            with (
                self.subTest(reason),
                mock.patch.multiple(_rematch, travel_to=travel_to, pick_fruit=pick_fruit, _next_to=mock.Mock()),
            ):
                self.assertEqual(self.skipped_by(lambda: list(self.round._pick(tree))), [f"Berry (Route 29): {reason}"])

    def test_a_contact_that_could_not_be_replaced(self):
        added, deleted = _rematch.REMATCH_TRAINERS[:2]

        def keeps_contact(*args):
            return False
            yield

        visit = _rematch.Visit(added, rematch=False, gift=False, register=True)
        with (
            mock.patch.object(_rematch, "delete_contact", keeps_contact),
            mock.patch.object(self.round, "planned_contacts", return_value=[(added, deleted)]),
        ):
            self.assertEqual(
                self.skipped_by(lambda: list(self.round._register(visit))),
                [f"{added.name}: could not delete {deleted.name}'s number to make room in the phone"],
            )

    def test_a_trainer_who_could_not_be_asked_for_their_number(self):
        trainer = _rematch.REMATCH_TRAINERS[0]
        visit = _rematch.Visit(trainer, rematch=False, gift=False, register=True)
        with (
            mock.patch.object(_rematch, "read_phone_list", return_value=[]),
            mock.patch.object(self.round, "planned_contacts", return_value=[(trainer, None)]),
            mock.patch.object(self.round, "_go_and_talk", side_effect=BotModeError("the way is blocked")),
        ):
            self.assertEqual(
                self.skipped_by(lambda: list(self.round._register(visit))), [f"{trainer.name}: the way is blocked"]
            )

    def test_shopping(self):
        config = _rematch.context.config.rematch
        config.poke_balls_minimum, config.poke_balls_target = 5, 20
        bag = {"balls": 2}

        def buy(result):
            def buy_poke_balls(wanted, **kwargs):
                bag["balls"] += result if isinstance(result, int) else 0
                if isinstance(result, Exception):
                    raise result
                return
                yield

            return buy_poke_balls

        blocked = BotModeError("the way is blocked.")
        for result, money, reachable, room, expected in (
            (18, 9000, True, True, [("balls", "18")]),
            (3, 9000, True, True, [("balls", "3"), ("skipped", "the clerk did not sell enough of them")]),
            (blocked, 9000, True, True, [("skipped", "the way is blocked")]),
            (18, 9000, False, True, [("skipped", "no Poké Mart can be reached on foot")]),
            (18, 9000, True, False, [("skipped", "the bag has no room for them")]),
            (18, 150, True, True, [("skipped", "not enough money")]),
        ):
            bag["balls"] = 2
            with (
                self.subTest(expected),
                mock.patch.multiple(
                    _shopping,
                    context=_rematch.context,
                    console=mock.Mock(),
                    send_alert=mock.Mock(),
                    buy_poke_balls=buy(result),
                    count_all_balls=lambda: bag["balls"],
                    count_poke_balls=lambda: bag["balls"],
                    read_money=lambda: money,
                    has_room_for_poke_balls=lambda: room,
                ),
            ):
                shopping = _shopping.Shopping(_rematch.RoundMemory())
                shopping.mart_is_reachable = reachable
                self.stats.trainer_log.start_round("balls", None, "11:50", "Spin", 1000, 2)
                list(shopping.shop())
                if result is blocked:
                    list(shopping.shop())
                    expected = [
                        *expected,
                        ("skipped", "buying them failed a short while ago, the bot will try it again"),
                    ]
                self.stats.trainer_log.finish_round("done", 1000, 2)
                events = [(e["kind"], e["text"]) for e in self.dashboard()["rounds"][0]["events"]]
                self.assertEqual(
                    events, [(kind, f"Poké Balls: {t}" if kind == "skipped" else t) for kind, t in expected]
                )

    def test_no_log_entry_without_a_round(self):
        with mock.patch.object(self.round, "_round_reason", return_value=None):
            list(self.round.run())
        self.assertEqual(self.dashboard()["rounds"], [])


if __name__ == "__main__":
    unittest.main()
