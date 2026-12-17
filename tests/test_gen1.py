"""
Unit tests for Gen 1 (Yellow) Pokémon data. These do not need a ROM.

Run with: python -m unittest tests.test_gen1
"""

import unittest
from unittest import mock

from modules.pokemon_gen1 import (
    BATTLE_STRUCT_LENGTH,
    BOX_STRUCT_LENGTH,
    PARTY_STRUCT_LENGTH,
    PokemonGen1,
    calculate_gen1_stats,
    dex_number_to_internal_index,
    experience_for_level,
    internal_index_to_dex_number,
)
from modules.pokemon_gen2 import DVs
from modules.pokemon_gen2 import PokemonGen2


class TestGen1SpeciesIndex(unittest.TestCase):
    def test_known_internal_indices(self):
        self.assertEqual(internal_index_to_dex_number(0x01), 112)  # Rhydon
        self.assertEqual(internal_index_to_dex_number(0x54), 25)  # Pikachu
        self.assertEqual(internal_index_to_dex_number(0x99), 1)  # Bulbasaur
        self.assertEqual(internal_index_to_dex_number(0xB0), 4)  # Charmander
        self.assertEqual(internal_index_to_dex_number(0xB1), 7)  # Squirtle
        self.assertEqual(internal_index_to_dex_number(0x83), 150)  # Mewtwo
        self.assertEqual(internal_index_to_dex_number(0x15), 151)  # Mew

    def test_missingno_and_out_of_range(self):
        self.assertEqual(internal_index_to_dex_number(0), 0)
        self.assertEqual(internal_index_to_dex_number(0x1F), 0)  # MissingNo.
        self.assertEqual(internal_index_to_dex_number(0xBF), 0)
        self.assertEqual(internal_index_to_dex_number(0xFF), 0)

    def test_every_dex_number_round_trips(self):
        for dex_number in range(1, 152):
            self.assertEqual(internal_index_to_dex_number(dex_number_to_internal_index(dex_number)), dex_number)


def _party_struct(species: int, dvs: bytes, level: int) -> bytes:
    data = bytearray(PARTY_STRUCT_LENGTH)
    data[0x00] = species
    data[0x01:0x03] = (20).to_bytes(2, "big")
    data[0x03] = level
    data[0x07] = 190  # catch rate
    data[0x08:0x0C] = bytes([0x54, 0x2D, 0, 0])  # Thundershock, Growl
    data[0x0C:0x0E] = (12345).to_bytes(2, "big")
    data[0x1B:0x1D] = dvs
    data[0x21] = level
    for index, stat in enumerate((20, 11, 9, 14, 10)):
        data[0x22 + 2 * index : 0x24 + 2 * index] = stat.to_bytes(2, "big")
    return bytes(data)


class TestPokemonGen1(unittest.TestCase):
    def test_party_struct(self):
        pokemon = PokemonGen1.from_party_struct(_party_struct(0x54, bytes([0xEA, 0xAA]), 5), "SPARKY")
        self.assertEqual(pokemon.species_id, 25)
        self.assertEqual(pokemon.internal_species_id, 0x54)
        self.assertEqual(pokemon.level, 5)
        self.assertEqual(pokemon.ot_id, 12345)
        self.assertEqual(pokemon.catch_rate, 190)
        self.assertEqual(pokemon.held_item_id, 0)
        self.assertEqual(pokemon.move_ids, (0x54, 0x2D, 0, 0))
        self.assertEqual(pokemon.stats.special_attack, pokemon.stats.special_defense)
        self.assertEqual(pokemon.nickname, "SPARKY")
        self.assertTrue(pokemon.is_valid)

    def test_dvs_that_are_shiny_in_gen2_count_as_shiny(self):
        shiny = PokemonGen1.from_party_struct(_party_struct(0x54, bytes([0xEA, 0xAA]), 5))
        self.assertTrue(shiny.is_shiny)
        not_shiny = PokemonGen1.from_party_struct(_party_struct(0x54, bytes([0xEA, 0xA9]), 5))
        self.assertFalse(not_shiny.is_shiny)

    def test_box_struct(self):
        pokemon = PokemonGen1.from_party_struct(_party_struct(0x99, bytes([0x12, 0x34]), 7)[:0x21])
        self.assertEqual(pokemon.species_id, 1)
        self.assertEqual(pokemon.level, 7)
        self.assertIsNone(pokemon.stats)

    def test_battle_struct(self):
        data = bytearray(BATTLE_STRUCT_LENGTH)
        data[0x00] = 0x24  # Pidgey
        data[0x01:0x03] = (15).to_bytes(2, "big")
        data[0x0C:0x0E] = bytes([0xEA, 0xAA])
        data[0x0E] = 3
        pokemon = PokemonGen1.from_battle_struct(bytes(data), ot_id=1)
        self.assertEqual(pokemon.species_id, 16)
        self.assertEqual(pokemon.level, 3)
        self.assertTrue(pokemon.is_shiny)

    def test_stored_data_restores_as_the_transferred_gen2_pokemon(self):
        pokemon = PokemonGen1.from_party_struct(_party_struct(0x54, bytes([0xEA, 0xAA]), 5))
        restored = PokemonGen2.from_party_struct(pokemon.data)
        self.assertEqual(restored.species_id, 25)
        self.assertEqual(restored.dvs, pokemon.dvs)
        self.assertEqual(restored.level, 5)
        self.assertTrue(restored.is_shiny)


class TestGen1Formulas(unittest.TestCase):
    def test_experience_for_level(self):
        self.assertEqual(experience_for_level(0, 5), 125)  # medium fast
        self.assertEqual(experience_for_level(3, 5), 135)  # medium slow (Bulbasaur at level 5)
        self.assertEqual(experience_for_level(4, 5), 100)  # fast
        self.assertEqual(experience_for_level(5, 5), 156)  # slow
        self.assertEqual(experience_for_level(3, 100), 1059860)
        self.assertEqual(experience_for_level(3, 1), 0)  # would be negative

    def test_stats(self):
        pikachu = (35, 55, 30, 90, 50)
        self.assertEqual(calculate_gen1_stats(pikachu, DVs(0, 0, 0, 0), (0,) * 5, 5), (18, 10, 8, 14, 10))
        # Maximum DVs and stat experience at level 100
        self.assertEqual(
            calculate_gen1_stats(pikachu, DVs(15, 15, 15, 15), (65535,) * 5, 100), (273, 208, 158, 278, 198)
        )


class TestPk1Export(unittest.TestCase):
    def test_party_pokemon_is_exported_as_it_is_in_memory(self):
        data = _party_struct(0x54, bytes([0xEA, 0xAA]), 5)

        # The character table comes from the ROM, so this uses a stand-in for A-Z ($80-$99).
        def encode_string(text: str, ignore_errors: bool = False) -> bytes:
            return bytes(0x80 + ord(character) - ord("A") for character in text)

        with mock.patch("modules.game.encode_string", encode_string):
            pk1 = PokemonGen1.from_party_struct(data, "SPARKY").to_pk1("RED")
        self.assertEqual(len(pk1), 69)
        self.assertEqual(pk1[0:3], bytes([1, 0x54, 0xFF]))  # internal species index, not the dex number
        self.assertEqual(pk1[3:47], data)
        self.assertEqual(pk1[47:58], bytes([0x91, 0x84, 0x83]) + b"\x50" * 8)  # RED
        self.assertEqual(pk1[58:69], bytes([0x92, 0x8F, 0x80, 0x91, 0x8A, 0x98]) + b"\x50" * 5)  # SPARKY

    def test_box_pokemon_gets_level_and_stats(self):
        data = _party_struct(0x54, bytes([0xEA, 0xAA]), 5)[:BOX_STRUCT_LENGTH]
        pokemon = PokemonGen1.from_party_struct(data, "PIKACHU")
        with mock.patch("modules.pokemon_gen1.get_gen1_base_stats", return_value=(35, 55, 30, 90, 50)):
            struct = pokemon.to_gen1_party_struct()
        self.assertEqual(len(struct), PARTY_STRUCT_LENGTH)
        self.assertEqual(struct[:BOX_STRUCT_LENGTH], data)
        self.assertEqual(struct[0x21], 5)
        expected = calculate_gen1_stats((35, 55, 30, 90, 50), pokemon.dvs, (0,) * 5, 5)
        self.assertEqual(struct[0x22:0x2C], b"".join(stat.to_bytes(2, "big") for stat in expected))

    def test_wild_pokemon_is_exported_as_if_caught(self):
        data = bytearray(BATTLE_STRUCT_LENGTH)
        data[0x00] = 0x24  # Pidgey
        data[0x01:0x03] = (15).to_bytes(2, "big")
        data[0x05:0x07] = bytes([0x00, 0x02])  # Normal/Flying
        data[0x07] = 255
        data[0x08:0x0C] = bytes([0x21, 0, 0, 0])  # Tackle
        data[0x0C:0x0E] = bytes([0xEA, 0xAA])
        data[0x0E] = 3
        data[0x0F:0x19] = bytes([0, 15, 0, 7, 0, 7, 0, 8, 0, 6])
        data[0x19:0x1D] = bytes([35, 0, 0, 0])
        pokemon = PokemonGen1.from_battle_struct(bytes(data), ot_id=12345)
        with mock.patch("modules.pokemon_gen1.get_gen1_growth_rate", return_value=3):
            struct = pokemon.to_gen1_party_struct()
        self.assertEqual(len(struct), PARTY_STRUCT_LENGTH)
        restored = PokemonGen1.from_party_struct(struct)
        self.assertEqual(restored.species_id, 16)
        self.assertEqual(restored.level, 3)
        self.assertEqual(restored.dvs, pokemon.dvs)
        self.assertEqual(restored.ot_id, 12345)
        self.assertEqual(restored.experience, experience_for_level(3, 3))
        self.assertEqual(restored.move_ids, (0x21, 0, 0, 0))
        self.assertEqual(restored.pp, (35, 0, 0, 0))
        self.assertEqual(restored.stats, pokemon.stats)
        self.assertEqual(struct[0x03], 3)  # box level
        self.assertEqual(struct[0x05:0x08], bytes([0x00, 0x02, 255]))  # types and catch rate
        self.assertEqual(struct[0x11:0x1B], bytes(10))  # no stat experience


if __name__ == "__main__":
    unittest.main()


class TestDVsFromGen1Stats(unittest.TestCase):
    """Working out the DVs from the stats screen, for `Catch and Check Stats`."""

    # Base HP, Attack, Defense, Speed, Special and the level they are met at.
    LEGENDARIES = {
        "Articuno": ((90, 85, 100, 85, 125), 50),
        "Zapdos": ((90, 90, 85, 100, 125), 50),
        "Moltres": ((90, 100, 90, 90, 125), 50),
        "Mewtwo": ((106, 110, 90, 130, 154), 70),
    }

    def test_the_dvs_of_the_legendaries_are_found(self):
        import random

        from modules.pokemon_gen1 import dvs_from_gen1_stats

        # Every value of every DV turns up in this sample (checking all 65,536 takes too long.)
        generator = random.Random(1)
        combinations = [(value,) * 4 for value in range(16)] + [
            tuple(generator.randrange(16) for _ in range(4)) for _ in range(300)
        ]
        for name, (base_stats, level) in self.LEGENDARIES.items():
            with self.subTest(name):
                for attack, defense, speed, special in combinations:
                    dvs = DVs(attack=attack, defense=defense, speed=speed, special=special)
                    stats = calculate_gen1_stats(base_stats, dvs, (0,) * 5, level)
                    self.assertEqual(dvs_from_gen1_stats(base_stats, stats, level), dvs)

    def test_shiny_dvs(self):
        from modules.pokemon_gen1 import dvs_from_gen1_stats

        base_stats, level = self.LEGENDARIES["Mewtwo"]
        dvs = DVs(attack=2, defense=10, speed=10, special=10)
        found = dvs_from_gen1_stats(base_stats, calculate_gen1_stats(base_stats, dvs, (0,) * 5, level), level)
        self.assertTrue(found.is_shiny)

    def test_stats_changed_in_battle_are_not_trusted(self):
        from modules.pokemon_gen1 import dvs_from_gen1_stats

        base_stats, level = self.LEGENDARIES["Mewtwo"]
        stats = list(calculate_gen1_stats(base_stats, DVs(15, 15, 15, 15), (0,) * 5, level))
        stats[4] *= 2  # Amnesia
        self.assertIsNone(dvs_from_gen1_stats(base_stats, tuple(stats), level))

    def test_hp_that_does_not_fit_the_other_dvs(self):
        from modules.pokemon_gen1 import dvs_from_gen1_stats

        base_stats, level = self.LEGENDARIES["Zapdos"]
        stats = list(calculate_gen1_stats(base_stats, DVs(15, 15, 15, 15), (0,) * 5, level))
        stats[0] -= 1  # the HP DV of 15 would need every other DV to be odd
        self.assertIsNone(dvs_from_gen1_stats(base_stats, tuple(stats), level))

    def test_low_levels_are_ambiguous(self):
        from modules.pokemon_gen1 import dvs_from_gen1_stats

        base_stats = (35, 55, 30, 90, 50)  # Pikachu
        stats = calculate_gen1_stats(base_stats, DVs(8, 8, 8, 8), (0,) * 5, 5)
        self.assertIsNone(dvs_from_gen1_stats(base_stats, stats, 5))
