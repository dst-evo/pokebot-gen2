"""
Tests for Gen 2 Pokémon traits that are derived from DVs (shininess, gender, Unown letter,
Hidden Power), checked against every possible DV combination. These do not need a ROM.

Run with: python -m unittest tests.test_gen2_pokemon
"""

import unittest

from modules.pokemon_gen2 import DVs, PokemonGen2
from tests.gen2_fixtures import CYNDAQUIL, SHINY_DV_BYTES, UNOWN, make_pokemon, party_struct

ALL_DVS = [DVs.from_bytes(bytes([high, low])) for high in range(256) for low in range(256)]


class TestShinyLogic(unittest.TestCase):
    def test_shiny_value_and_distance_agree_with_is_shiny(self):
        for dvs in ALL_DVS:
            with self.subTest(dvs=str(dvs)):
                self.assertEqual(dvs.is_shiny, dvs.shiny_value == 0)
                self.assertEqual(dvs.is_shiny, dvs.shiny_distance == 0)

    def test_shiny_value_range(self):
        values = {dvs.shiny_value for dvs in ALL_DVS}
        self.assertEqual(min(values), 0)
        self.assertEqual(max(values), 31)

    def test_one_dv_off_is_distance_one(self):
        for stat in ("defense", "speed", "special"):
            values = {"attack": 15, "defense": 10, "speed": 10, "special": 10}
            values[stat] = 11
            with self.subTest(stat=stat):
                self.assertEqual(DVs(**values).shiny_distance, 1)
                self.assertEqual(DVs(**values).shiny_value, 1)

    def test_shiny_pokemon_is_never_anti_shiny(self):
        pokemon = make_pokemon(CYNDAQUIL, SHINY_DV_BYTES)
        self.assertTrue(pokemon.is_shiny)
        self.assertFalse(pokemon.is_anti_shiny)

    def test_dv_sum_range(self):
        sums = {dvs.sum for dvs in ALL_DVS}
        self.assertEqual(min(sums), 0)
        self.assertEqual(max(sums), 75)


class TestUnown(unittest.TestCase):
    def test_all_26_letters_are_possible(self):
        letters = {dvs.unown_letter for dvs in ALL_DVS}
        self.assertEqual(letters, {chr(ord("A") + index) for index in range(26)})

    def test_shiny_unown_can_only_be_i_or_v(self):
        letters = {dvs.unown_letter for dvs in ALL_DVS if dvs.is_shiny}
        self.assertEqual(letters, {"I", "V"})

    def test_letter_only_for_unown(self):
        self.assertIsNone(make_pokemon(CYNDAQUIL, b"\x00\x00").unown_letter)
        unown = make_pokemon(UNOWN, b"\x00\x00")
        self.assertEqual(unown.unown_letter, "A")
        self.assertEqual(unown.species_name_for_stats, "Unown (A)")


class TestHiddenPower(unittest.TestCase):
    def test_damage_range(self):
        damages = {dvs.hidden_power_damage for dvs in ALL_DVS}
        self.assertEqual(min(damages), 31)
        self.assertEqual(max(damages), 70)

    def test_all_types_are_possible(self):
        types = {dvs.hidden_power_type for dvs in ALL_DVS}
        self.assertEqual(len(types), 16)
        self.assertNotIn("Normal", types)


class TestGender(unittest.TestCase):
    def gender(self, species_id: int, attack: int, speed: int):
        return make_pokemon(species_id, bytes([attack << 4, speed << 4])).gender

    def test_gender_threshold_uses_attack_and_speed_dvs(self):
        # Cyndaquil is 7:1 male (gender ratio 31): combined Atk/Spe DV byte <= 31 is female.
        self.assertEqual(self.gender(CYNDAQUIL, attack=1, speed=15), "female")
        self.assertEqual(self.gender(CYNDAQUIL, attack=2, speed=0), "male")

    def test_fixed_gender_species(self):
        self.assertEqual(self.gender(236, attack=0, speed=0), "male")  # Tyrogue
        self.assertEqual(self.gender(113, attack=15, speed=15), "female")  # Chansey
        self.assertIsNone(self.gender(81, attack=0, speed=0))  # Magnemite

    def test_female_share_matches_ratio(self):
        # 1 in 8 Cyndaquil is female.
        females = sum(self.gender(CYNDAQUIL, attack, speed) == "female" for attack in range(16) for speed in range(16))
        self.assertEqual(females, 256 // 8)


class TestStoredData(unittest.TestCase):
    def test_stats_database_restores_gen2_pokemon_by_length(self):
        from modules.stats import pokemon_from_stored_data

        pokemon = pokemon_from_stored_data(party_struct(CYNDAQUIL, SHINY_DV_BYTES, level=12))
        self.assertIsInstance(pokemon, PokemonGen2)
        self.assertEqual(pokemon.species_name, "Cyndaquil")
        self.assertEqual(pokemon.level, 12)
        self.assertTrue(pokemon.is_shiny)

    def test_party_struct_parsing(self):
        data = bytearray(party_struct(CYNDAQUIL, bytes([0x6B, 0xFE]), level=5))
        data[0x01] = 0xAD  # held item
        data[0x02:0x06] = bytes([33, 43, 0, 0])
        data[0x06:0x08] = (0x3C78).to_bytes(2, "big")
        data[0x22:0x24] = (20).to_bytes(2, "big")
        data[0x24:0x26] = (21).to_bytes(2, "big")
        pokemon = PokemonGen2.from_party_struct(bytes(data))
        self.assertEqual(pokemon.held_item_id, 0xAD)
        self.assertEqual(pokemon.move_ids, (33, 43, 0, 0))
        self.assertEqual(pokemon.ot_id, 0x3C78)
        self.assertEqual(pokemon.current_hp, 20)
        self.assertEqual(pokemon.stats.hp, 21)
        self.assertEqual(pokemon.dvs, DVs(attack=6, defense=11, speed=15, special=14))
        # Nothing that the stored struct drops is set here, so it survives a round trip unchanged.
        self.assertEqual(pokemon.data, bytes(data))

    def test_rejects_wrong_length(self):
        with self.assertRaises(ValueError):
            PokemonGen2.from_party_struct(bytes(40))

    def test_box_struct_has_no_stats(self):
        pokemon = PokemonGen2.from_party_struct(party_struct(CYNDAQUIL, b"\x00\x00")[:32])
        self.assertEqual(pokemon.source, "box")
        self.assertIsNone(pokemon.stats)

    def test_personality_value_is_stable_and_distinguishes_dvs(self):
        first = make_pokemon(CYNDAQUIL, b"\x12\x34")
        self.assertEqual(first.personality_value, make_pokemon(CYNDAQUIL, b"\x12\x34").personality_value)
        self.assertNotEqual(first.personality_value, make_pokemon(CYNDAQUIL, b"\x12\x35").personality_value)
        self.assertNotEqual(first.personality_value, make_pokemon(CYNDAQUIL, b"\x12\x34", level=6).personality_value)

    def test_to_dict(self):
        data = make_pokemon(CYNDAQUIL, SHINY_DV_BYTES).to_dict()
        self.assertEqual(data["generation"], 2)
        self.assertEqual(data["species"], {"index": CYNDAQUIL, "name": "Cyndaquil"})
        self.assertTrue(data["is_shiny"])
        self.assertEqual(data["shiny_value"], 0)
        self.assertEqual(data["dvs"], {"hp": 0, "attack": 14, "defense": 10, "speed": 10, "special": 10})
        self.assertEqual(data["dv_sum"], 44)


if __name__ == "__main__":
    unittest.main()
