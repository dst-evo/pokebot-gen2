"""
Choosing a move in battle: a move that Disable has blocked is never picked, in Gen 1 and Gen 2.
Without this the bot keeps selecting the disabled move, no turn passes and the battle never ends.
"""

import unittest
from types import SimpleNamespace
from unittest import mock

from modules.modes.gen2 import _battle

TACKLE, EMBER = 33, 52

BASE_MEMORY = {
    "wBattleMonMoves": bytes([TACKLE, EMBER, 0, 0]),
    "wBattleMonPP": bytes([35, 25, 0, 0]),
    "wBattleMonType1": bytes([0, 0]),
    "wEnemyMonType1": bytes([0, 0]),
    "wBattleMonLevel": bytes([10]),
}


class ChooseBestMoveTest(unittest.TestCase):
    def choose(self, memory: dict[str, bytes], is_gen1: bool = False, scores: dict[int, float] | None = None):
        if scores is None:
            scores = {TACKLE: 10.0, EMBER: 40.0}
        values = {**BASE_MEMORY, **memory}

        def read_symbol(name: str, offset: int = 0, size: int = 0) -> bytes:
            return values[name][:size].ljust(size, b"\x00")

        with (
            mock.patch.object(_battle, "read_symbol", read_symbol),
            mock.patch.object(_battle, "context", SimpleNamespace(rom=SimpleNamespace(is_gen1=is_gen1))),
            mock.patch.object(_battle, "get_move_score", lambda move_id, *args: scores.get(move_id, 0.0)),
        ):
            return _battle.choose_best_move()

    def test_switch_strategy_uses_only_eligible_party_members(self):
        party = [SimpleNamespace(index=i, level=level) for i, level in enumerate((1, 50, 2, 12, 12))]
        with (
            mock.patch.object(_battle, "_get_current_battle_mon_index", return_value=0),
            mock.patch.object(_battle, "get_party", return_value=party),
            mock.patch.object(_battle, "_mon_can_fight", side_effect=lambda mon: mon.index != 2),
            mock.patch.object(_battle, "context") as context,
        ):
            context.config.battle.switch_strategy = "lowest_level"
            self.assertEqual(_battle._find_replacement(), 3)
            context.config.battle.switch_strategy = "first_available"
            self.assertEqual(_battle._find_replacement(), 1)

    def test_gen2_without_disable_picks_the_strongest_move(self):
        self.assertEqual(1, self.choose({"wPlayerDisableCount": bytes([0])}))

    def test_gen2_skips_the_disabled_move(self):
        memory = {"wPlayerDisableCount": bytes([0x23]), "wDisabledMove": bytes([EMBER])}
        self.assertEqual(0, self.choose(memory))

    def test_gen2_no_move_when_the_only_damaging_move_is_disabled(self):
        memory = {"wPlayerDisableCount": bytes([0x23]), "wDisabledMove": bytes([EMBER])}
        self.assertIsNone(self.choose(memory, scores={EMBER: 40.0}))

    def test_gen1_skips_the_disabled_move(self):
        memory = {"wPlayerDisabledMove": bytes([0x23]), "wPlayerDisabledMoveNumber": bytes([EMBER])}
        self.assertEqual(0, self.choose(memory, is_gen1=True))


if __name__ == "__main__":
    unittest.main()
