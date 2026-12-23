"""
Unit tests for the shiny living dex counts (`modules/living_dex.py`). No ROM needed.

Run with: python -m unittest tests.test_living_dex
"""

import unittest
from unittest import mock

from modules import gb_info
from modules.guide import compute_progress, load_guide
from modules.living_dex import bred_babies, compute_living_dex, evolutions

STARTER = ["Totodile"]


class TestLivingDex(unittest.TestCase):
    def setUp(self):
        self.guide = load_guide()

    def compute(self, part, shinies=(), owned=STARTER, flags=None):
        return compute_living_dex(self.guide, part, shinies, owned, flags or {})

    def needed(self, part, shinies=(), owned=STARTER):
        return self.compute(part, shinies, owned)["needed"]

    def test_every_stage_needs_its_own_shiny(self):
        needed = self.needed(1)
        self.assertEqual(needed["Pidgey"], 3)
        self.assertEqual(needed["Pidgeotto"], 2)
        self.assertEqual(needed["Pidgeot"], 1)
        self.assertEqual(needed["Dunsparce"], 1)

    def test_later_badges_add_stages(self):
        self.assertEqual([self.needed(part)["Bellsprout"] for part in (1, 2, 3)], [2, 2, 3])
        self.assertEqual([self.needed(part)["Oddish"] for part in (1, 2, 3)], [0, 2, 4])
        self.assertEqual(self.needed(4)["Eevee"], 6)
        self.assertEqual(self.needed(3)["Tyrogue"], 4)

    def test_total_is_the_guides_without_what_cannot_be_shiny_yet(self):
        # 1: Onix and two starter evolutions; 2: two starter evolutions and Togetic; 3: Machop, Machoke;
        # 4: Voltorb, Electrode; 7: Dodrio, Doduo.
        not_yet = {1: 3, 2: 3, 3: 2, 4: 2, 7: 2}
        for part in self.guide["parts"]:
            number = part["number"]
            expected = part["caught_at_end"] - not_yet.get(number, 0)
            self.assertEqual(self.compute(number)["total"], expected, part["title"])

    def test_counts_down_with_each_shiny(self):
        self.assertEqual(self.needed(1, ["Pidgey"])["Pidgey"], 2)
        self.assertEqual(self.needed(1, ["Pidgey", "Pidgey"])["Pidgey"], 1)
        self.assertEqual(self.needed(1, ["Pidgey"] * 3)["Pidgey"], 0)
        self.assertEqual(self.needed(1, ["Pidgey"] * 5)["Pidgey"], 0)

    def test_evolving_a_shiny_does_not_change_the_line(self):
        for shinies in (["Pidgey"] * 3, ["Pidgey", "Pidgey", "Pidgeot"], ["Pidgey", "Pidgeotto", "Pidgeot"]):
            self.assertEqual(self.needed(1, shinies)["Pidgey"], 0, shinies)

    def test_a_shiny_cannot_go_back_a_stage(self):
        needed = self.needed(1, ["Pidgeot", "Pidgeot"])
        self.assertEqual(needed["Pidgey"], 2)
        self.assertEqual(needed["Pidgeotto"], 1)
        self.assertEqual(needed["Pidgeot"], 0)

    def test_the_most_limited_spare_is_used_first(self):
        # The spare Weepinbell can only become Victreebel; the spare Bellsprout is then left over.
        self.assertEqual(self.needed(3, ["Bellsprout", "Bellsprout", "Weepinbell", "Weepinbell"])["Bellsprout"], 0)

    def test_babies_evolve_into_what_they_were_bred_from(self):
        later = evolutions(self.guide)
        self.assertEqual(later["Pichu"], {"Pikachu", "Raichu"})
        self.assertNotIn("Pichu", later["Pikachu"])
        self.assertEqual(self.needed(9, ["Pichu"] * 3)["Pikachu"], 0)

    def test_starters(self):
        with self.subTest("not picked yet: any of them can be hunted, one counts"):
            result = self.compute(1, owned=[])
            self.assertEqual([result["needed"][name] for name in ("Chikorita", "Cyndaquil", "Totodile")], [1, 1, 1])
            self.assertEqual(result["total"], 43)
        with self.subTest("picked: the others are not needed"):
            needed = self.needed(1)
            self.assertEqual([needed[name] for name in ("Chikorita", "Cyndaquil", "Totodile")], [0, 0, 1])
        with self.subTest("a shiny one wins over the Pokédex"):
            needed = self.needed(1, ["Cyndaquil"], owned=["Totodile"])
            self.assertEqual([needed[name] for name in ("Chikorita", "Cyndaquil", "Totodile")], [0, 0, 0])

    def test_moon_stone_choice_ends_in_part_5(self):
        self.assertEqual(self.needed(3, owned=["Totodile", "Nidoking"])["Jigglypuff"], 1)
        needed = self.needed(5, owned=["Totodile", "Nidoking"])
        self.assertEqual([needed[name] for name in ("Jigglypuff", "Nidoran♀", "Nidoran♂")], [2, 3, 3])

    def test_evolving_a_spare_does_not_change_what_you_have_while_the_choice_is_open(self):
        for shinies in (["Nidoran♂", "Nidorino", "Nidorino"], ["Nidoran♂", "Nidorino", "Nidoking"]):
            self.assertEqual(self.compute(3, shinies)["have"], 3, shinies)

    def test_one_starter_until_the_day_care(self):
        self.assertEqual([self.needed(part)["Totodile"] for part in (1, 2, 3)], [1, 1, 3])
        for stage in ("Totodile", "Croconaw", "Feraligatr"):
            with self.subTest(stage):
                self.assertEqual(self.needed(2, [stage])["Totodile"], 0)
                self.assertEqual(self.needed(3, [stage])["Totodile"], 2)
                self.assertEqual(self.compute(1, [stage])["have"], 1)

    def test_one_togepi_until_the_day_care(self):
        self.assertEqual([self.needed(part)["Togepi"] for part in (1, 2, 3)], [0, 1, 2])
        self.assertEqual(self.needed(2, ["Togetic"])["Togepi"], 0)

    def test_nothing_is_needed_once_the_only_one_was_taken_without_being_shiny(self):
        for name, flag in (
            ("Totodile", "EVENT_GAVE_MYSTERY_EGG_TO_ELM"),
            ("Togepi", "EVENT_GOT_TOGEPI_EGG_FROM_ELMS_AIDE"),
        ):
            with self.subTest(name):
                self.assertEqual(self.compute(2, flags={flag: True})["needed"][name], 0)
                self.assertEqual(self.compute(2, flags={flag: False})["needed"][name], 1)
                self.assertEqual(self.compute(2, [name], flags={flag: True})["have"], 1)

    def test_a_bred_baby_needs_one_as_its_evolutions_are_caught(self):
        self.assertEqual([self.needed(part)["Pichu"] for part in (8, 9)], [0, 1])
        self.assertEqual(self.needed(9)["Pikachu"], 2)
        for baby in bred_babies(self.guide):
            self.assertEqual(self.needed(10)[baby], 1, baby)
            self.assertEqual(self.needed(10, [baby])[baby], 0, baby)

    def test_gifts_after_the_day_care_need_every_stage(self):
        self.assertEqual((self.needed(3)["Tyrogue"], self.needed(4)["Eevee"]), (4, 6))

    def test_traded_pokemon_are_never_shiny_so_they_wait_until_they_can_be_caught(self):
        for name, part, count in (
            ("Onix", 2, 1),
            ("Machop", 4, 2),
            ("Voltorb", 5, 2),
            ("Doduo", 8, 2),
            ("Dodrio", 8, 1),
        ):
            with self.subTest(name):
                self.assertEqual([self.needed(number)[name] for number in (part - 1, part)], [0, count])

    def test_aerodactyl_can_only_be_bred(self):
        self.assertEqual(self.needed(9)["Aerodactyl"], 1)

    def test_optional_pokemon_do_not_count_towards_the_total(self):
        result = self.compute(9)
        self.assertEqual(result["needed"]["Celebi"], 1)
        self.assertEqual(result["total"], 203)

    def test_pokemon_outside_the_guide_are_ignored(self):
        self.assertEqual(self.needed(1, ["Gengar", "Mew"]), self.needed(1))

    def test_all_done(self):
        everything = [name for name in evolutions(self.guide) if self.needed(10)[name]]
        result = self.compute(10, everything)
        self.assertEqual(result["have"], result["total"])
        self.assertEqual(set(result["needed"].values()), {0})

    def test_progress_uses_the_current_part(self):
        state = {"badges": ["Zephyr"], "owned": STARTER, "flags": {}, "map": None, "shinies": ["Pidgey"]}
        dex = compute_progress(self.guide, state)["living_dex"]
        self.assertEqual((dex["needed"]["Pidgey"], dex["needed"]["Slowpoke"], dex["have"]), (2, 2, 1))
        self.assertIn("Pidgeot", dex["missing"])
        self.assertNotIn("Pidgey", dex["missing"])

    def test_no_counts_without_a_loaded_save(self):
        state = {"badges": [], "owned": [], "flags": {}, "map": None, "shinies": None}
        self.assertIsNone(compute_progress(self.guide, state)["living_dex"])


SHINY = b"\x2a\xaa"
NOT_SHINY = b"\x2a\xab"
CYNDAQUIL, PIDGEY, RATTATA, DITTO, EGG = 155, 16, 19, 132, 253


def box_struct(species_id: int, dvs: bytes) -> bytes:
    return bytes([species_id]).ljust(0x15, b"\0") + dvs + bytes(0x20 - 0x17)


class TestShiniesHeld(unittest.TestCase):
    def read(self, memory: dict[str, bytes], party=()) -> list[str]:
        def read_symbol(name, offset=0, size=1):
            return memory.get(name, b"")[offset : offset + size].ljust(size, b"\0")

        with (
            mock.patch.object(gb_info, "read_symbol", read_symbol),
            mock.patch("modules.pokemon_party.get_party", return_value=list(party)),
        ):
            return gb_info.get_shiny_species_held()

    def test_party_boxes_and_day_care(self):
        from modules.pokemon_gen2 import PokemonGen2

        party = [PokemonGen2.from_party_struct(box_struct(CYNDAQUIL, dvs)) for dvs in (SHINY, NOT_SHINY)]
        memory = {
            "wCurBox": b"\x02",
            # The active box is read from `sBox`; its old copy in `sBox3` is not counted.
            "sBoxCount": b"\x02",
            "sBoxSpecies": bytes([PIDGEY, RATTATA]),
            "sBoxMons": box_struct(PIDGEY, SHINY) + box_struct(RATTATA, NOT_SHINY),
            "sBox3Count": b"\x01",
            "sBox3Species": bytes([RATTATA]),
            "sBox3Mons": box_struct(RATTATA, SHINY),
            "sBox14Count": b"\x01",
            "sBox14Species": bytes([PIDGEY]),
            "sBox14Mons": box_struct(PIDGEY, SHINY),
            "wDayCareLady": b"\x01",
            "wBreedMon2": box_struct(DITTO, SHINY),
        }
        self.assertEqual(self.read(memory, party), ["Cyndaquil", "Pidgey", "Pidgey", "Ditto"])

    def test_eggs_and_unused_boxes_are_left_out(self):
        memory = {
            "sBoxCount": b"\x01",
            "sBoxSpecies": bytes([EGG]),
            "sBoxMons": box_struct(PIDGEY, SHINY),
            "sBox2Count": b"\xff",
            "sBox2Mons": box_struct(PIDGEY, SHINY) * 20,
            "wBreedMon1": box_struct(DITTO, SHINY),
        }
        self.assertEqual(self.read(memory), [])


if __name__ == "__main__":
    unittest.main()
