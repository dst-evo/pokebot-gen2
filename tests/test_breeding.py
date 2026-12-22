import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from modules.modes.gen2 import breeding as b
from modules.pokemon_gen2 import DVs


def parent(species=132, gender=None, ratio=127, dvs=DVs(10, 10, 10, 10)):
    return NS(species_id=species, species=NS(gender_ratio=ratio), gender=gender, dvs=dvs)


class BreedingTest(unittest.TestCase):
    def test_inheritance(self):
        male = parent(129, "male")
        ordinary = parent(129, "female", dvs=DVs(0, 0, 0, 0))
        self.assertEqual(b.shiny_denominator(parent(), ordinary), 64)
        self.assertEqual(b.shiny_denominator(male, ordinary), 128)
        ordinary.species.gender_ratio = 31
        self.assertIsNone(b.shiny_denominator(male, ordinary))
        self.assertIsNone(b.shiny_denominator(parent(dvs=DVs(5, 3, 8, 10)), male))
        self.assertEqual(b.shiny_denominator(parent(dvs=DVs(1, 10, 2, 2)), male), 64)

    def test_egg_and_identity(self):
        data = bytearray(32)
        with patch.object(b, "read_symbol", return_value=data):
            with self.assertRaises(b.BotModeError):
                b.read_egg()
            data[0] = 95
            data[21:23] = bytes([170, 170])
            egg = b.read_egg()
            self.assertTrue(egg.is_egg and egg.is_shiny)
            self.assertEqual(egg.species_id, 95)
            data[21] = 1
            self.assertFalse(b.same_roll(egg, b.read_egg()))

    def test_party_checks(self):
        healthy = NS(is_egg=False, current_hp=10)
        fainted = NS(is_egg=False, current_hp=0)
        for party in ([healthy], [healthy, fainted], [healthy, NS(is_egg=True, current_hp=10)]):
            with self.assertRaises(b.BotModeError):
                b.check_party(party, 0)
        b.check_party([healthy, healthy], 0)
        with self.assertRaises(b.BotModeError):
            b.check_party([healthy, healthy], 3)
