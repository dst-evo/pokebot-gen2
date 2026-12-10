"""
Unit tests for Gen 1 (Yellow) Pokémon data. These do not need a ROM.

Run with: python -m unittest tests.test_gen1
"""

import unittest

from modules.pokemon_gen1 import (
    BATTLE_STRUCT_LENGTH,
    PARTY_STRUCT_LENGTH,
    PokemonGen1,
    dex_number_to_internal_index,
    internal_index_to_dex_number,
)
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
        self.assertEqual(len(pokemon.to_pk2("RED")), 73)


if __name__ == "__main__":
    unittest.main()
