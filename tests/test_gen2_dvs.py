"""
Unit tests for the Gen 2 DV logic. These do not need a ROM.

Run with: python -m unittest tests.test_gen2_dvs
"""

import unittest

from modules.pokemon_gen2 import DVs, PokemonGen2


class TestGen2DVs(unittest.TestCase):
    def test_red_gyarados_dvs_are_shiny(self):
        # The Lake of Rage Gyarados always has Atk 14 / Def 10 / Spe 10 / Spc 10.
        dvs = DVs.from_bytes(bytes([0xEA, 0xAA]))
        self.assertEqual((dvs.attack, dvs.defense, dvs.speed, dvs.special), (14, 10, 10, 10))
        self.assertTrue(dvs.is_shiny)
        self.assertEqual(dvs.hp, 0)
        self.assertEqual(dvs.shiny_distance, 0)

    def test_all_shiny_attack_values(self):
        shiny_attack_values = {
            attack for attack in range(16) if DVs(attack=attack, defense=10, speed=10, special=10).is_shiny
        }
        self.assertEqual(shiny_attack_values, {2, 3, 6, 7, 10, 11, 14, 15})

    def test_shiny_rate_is_1_in_8192(self):
        shiny_count = sum(DVs.from_bytes(bytes([a, b])).is_shiny for a in range(256) for b in range(256))
        self.assertEqual(shiny_count, 65536 // 8192)

    def test_non_shiny(self):
        dvs = DVs(attack=15, defense=10, speed=10, special=9)
        self.assertFalse(dvs.is_shiny)
        self.assertEqual(dvs.shiny_distance, 1)

    def test_hp_dv(self):
        self.assertEqual(DVs(attack=15, defense=15, speed=15, special=15).hp, 15)
        self.assertEqual(DVs(attack=1, defense=0, speed=1, special=0).hp, 0b1010)

    def test_unown_letter(self):
        self.assertEqual(DVs(attack=0, defense=0, speed=0, special=0).unown_letter, "A")
        # Shiny Unown can only be I or V.
        self.assertIn(DVs(attack=14, defense=10, speed=10, special=10).unown_letter, ("I", "V"))

    def test_hidden_power(self):
        max_dvs = DVs(attack=15, defense=15, speed=15, special=15)
        self.assertEqual(max_dvs.hidden_power_type, "Dark")
        self.assertEqual(max_dvs.hidden_power_damage, 70)
        min_dvs = DVs(attack=12, defense=12, speed=0, special=0)
        self.assertEqual(min_dvs.hidden_power_type, "Fighting")

    def test_battle_struct_parsing(self):
        data = bytes(
            [
                0x82,  # species (Gyarados = 130)
                0x00,  # item
                0x2C,
                0x52,
                0x00,
                0x00,  # moves
                0xEA,
                0xAA,  # DVs
                0x0F,
                0x0A,
                0x00,
                0x00,  # PP
                0x46,  # happiness
                0x1E,  # level 30
                0x00,
                0x00,  # status
                0x00,
                0x5F,  # HP
                0x00,
                0x5F,  # max HP
                0x00,
                0x4A,
                0x00,
                0x3C,
                0x00,
                0x3B,
                0x00,
                0x2C,
                0x00,
                0x46,  # stats
                0x0B,
                0x02,  # types
            ]
        )
        pokemon = PokemonGen2.from_battle_struct(data)
        self.assertEqual(pokemon.species_id, 130)
        self.assertEqual(pokemon.level, 30)
        self.assertEqual(pokemon.current_hp, 95)
        self.assertEqual(pokemon.stats.attack, 74)
        self.assertTrue(pokemon.is_shiny)
        self.assertEqual(pokemon.shiny_value, 0)

    def test_stored_data_round_trip(self):
        dvs = DVs(attack=7, defense=12, speed=3, special=9)
        original = PokemonGen2(
            species_id=201, held_item_id=0, moves=(237, 0, 0, 0), dvs=dvs, level=14, friendship=70, ot_id=12345
        )
        restored = PokemonGen2.from_party_struct(original.data)
        self.assertEqual(len(original.data), 48)
        self.assertEqual(restored.dvs, dvs)
        self.assertEqual(restored.level, 14)
        self.assertEqual(restored.ot_id, 12345)
        self.assertEqual(restored.personality_value, original.personality_value)

    def test_personality_value_replacement(self):
        pokemon = PokemonGen2(
            species_id=0x82,
            held_item_id=0,
            moves=(),
            dvs=DVs.from_bytes(bytes([0xEA, 0xAA])),
            level=30,
            friendship=0,
        )
        self.assertEqual(pokemon.personality_value, 0x821EEAAA)

    def test_shiny_distance(self):
        self.assertEqual(DVs(attack=15, defense=10, speed=10, special=10).shiny_value, 0)
        self.assertEqual(DVs(attack=0, defense=10, speed=10, special=10).shiny_value, 1)
        self.assertEqual(DVs(attack=0, defense=0, speed=0, special=0).shiny_value, 31)


if __name__ == "__main__":
    unittest.main()


class TestGen2Pk2Export(unittest.TestCase):
    def test_pk2_layout(self):
        from unittest import mock

        def fake_encode(text, ignore_errors=False):
            return bytes(0x80 + (ord(c) - ord("A")) for c in text if "A" <= c <= "Z") + b"\x50"

        pokemon = PokemonGen2(155, 0xAD, (33, 43, 0, 0), DVs.from_bytes(bytes([0x6B, 0xFE])), 5, 70, ot_id=0x3C78)
        with mock.patch("modules.game.encode_string", fake_encode):
            pk2 = pokemon.to_pk2("GOLD")
        self.assertEqual(73, len(pk2))
        self.assertEqual(bytes([1, 155, 0xFF]), pk2[:3])
        self.assertEqual(pokemon.data, pk2[3:51])
        self.assertEqual(bytes([0x86, 0x8E, 0x8B, 0x83]) + b"\x50" * 7, pk2[51:62])
        self.assertEqual(b"\x50", pk2[62 + len("CYNDAQUIL") : 63 + len("CYNDAQUIL")])


class TestLoggingConfigRename(unittest.TestCase):
    def test_old_save_pk3_section_is_still_read(self):
        from modules.config.schemas_v1 import Logging

        self.assertFalse(Logging.rename_save_pk3({"save_pk3": {"shiny": False}})["save_pk2"]["shiny"])


class TestGen2IVsViewSum(unittest.TestCase):
    def test_sum_counts_special_once(self):
        from modules.pokemon_gen2 import Gen2IVsView

        dvs = DVs(attack=15, defense=15, speed=15, special=15)
        self.assertEqual(75, Gen2IVsView(dvs).sum())
        self.assertEqual(dvs.sum, Gen2IVsView(dvs).sum())
