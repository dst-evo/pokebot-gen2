import unittest
from unittest.mock import patch
from modules.modes.gen2 import bug_contest as contest, _util
from modules.pokemon_gen2 import PokemonGen2, DVs, Stats


def bug(species=123, shiny=False, stat=30):
    dvs = DVs(10, 10, 10, 10) if shiny else DVs(0, 0, 0, 0)
    return PokemonGen2(species, 0, (), dvs, 14, 70, current_hp=40, stats=Stats(40, stat, stat, stat, stat, stat))


class ContestTests(unittest.TestCase):
    def test_next_contest_including_today(self):
        self.assertEqual([contest.next_contest(day) for day in range(7)], [2, 2, 2, 4, 4, 6, 6])

    def test_shiny_precedes_points(self):
        shiny = bug(shiny=True)
        best = bug(stat=50)
        self.assertTrue(contest.keep_candidate(None, shiny))
        self.assertTrue(contest.keep_candidate(best, shiny))
        self.assertFalse(contest.keep_candidate(shiny, best))
        self.assertFalse(contest.keep_candidate(shiny, shiny))
        self.assertTrue(contest.keep_candidate(bug(), best))
        self.assertFalse(contest.keep_candidate(best, bug()))

    def test_judging_score(self):
        self.assertEqual(contest.score(bug()), 315)
        self.assertEqual(contest.score(bug(shiny=True)), 344)
        self.assertEqual(contest.score(bug(stat=40)), 365)

    def test_park_ball_cursor(self):
        rows = [bytes(20) for _ in range(18)]
        rows[14] = b"    " + _util.TEXT_FIGHT
        rows[16] = b"   " + bytes([_util.TILE_CURSOR]) + _util.TEXT_PARKBALL + b"    " + _util.TEXT_RUN
        with patch.object(_util, "get_tilemap", return_value=rows), patch.object(_util, "context") as ctx:
            ctx.rom.is_gen1 = False
            self.assertEqual(_util.get_battle_menu_cursor(), "PARKBALL")

    def test_prize_mode_saves_balls_early(self):
        mode = contest.BugContestMode()
        mode.in_contest = True
        with patch.object(contest, "context") as ctx, patch.object(
            contest, "get_battle_type", return_value=6
        ), patch.object(contest, "read_symbol", return_value=bytes([15])) as timer:
            ctx.config.bug_contest.strategy = "prize"
            encounter = unittest.mock.Mock(pokemon=bug())
            self.assertEqual(mode.on_battle_started(encounter), contest.BattleAction.RunAway)
            timer.return_value = bytes([1])
            self.assertEqual(mode.on_battle_started(encounter), contest.BattleAction.Catch)
            timer.return_value = bytes([12])
            encounter.pokemon = bug(stat=40)
            self.assertEqual(mode.on_battle_started(encounter), contest.BattleAction.Catch)

    def test_empty_balls_end_hunt(self):
        mode = contest.BugContestMode()
        with patch.object(contest, "get_current_map_key", return_value=contest.PARK), patch.object(
            contest, "balls", return_value=0
        ):
            self.assertTrue(mode.finished())

    def test_check_returned_team_and_box(self):
        original = [bug(i + 1) for i in range(6)]
        target = bug(shiny=True)
        with patch.object(contest, "get_party_gen2", return_value=original), patch.object(
            contest, "get_new_box_pokemon", return_value=target
        ):
            self.assertTrue(contest.verified(original, (), target))
            self.assertFalse(contest.verified(original, (), bug()))
            self.assertFalse(contest.verified(original[::-1], (), target))
        with patch.object(contest, "get_party_gen2", return_value=original[:5] + [target]):
            self.assertTrue(contest.verified(original[:5], (), target))
            self.assertFalse(contest.verified(original[:5], (), bug()))
