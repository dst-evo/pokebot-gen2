"""
Unit tests for the dashboard's Guide page data (`modules/guide.py` and the guide JSON). No ROM needed.

Run with: python -m unittest tests.test_guide
"""

import json
import re
import unittest
from pathlib import Path

from modules.guide import (
    JOHTO_BADGES,
    KANTO_BADGES,
    compute_progress,
    current_part_index,
    guide_flags,
    load_guide,
    map_matches,
)
from modules.living_dex import compute_living_dex

BASE = Path(__file__).parent.parent
EVENT_FLAGS = BASE / "modules" / "data" / "event_flags" / "crystal.txt"
CRYSTAL_SYMBOLS = BASE / "modules" / "data" / "symbols" / "pokecrystal.sym"
SPECIES = BASE / "modules" / "data" / "species.json"


def all_lines(guide):
    for part in guide["parts"]:
        for section in part["sections"]:
            for group in section.get("groups", []):
                for line in group["lines"]:
                    yield part, section, group, line


def required_names(guide, up_to_part: int) -> set[str]:
    """Everything the guide wants owned by the end of part `up_to_part` (first starter only)."""
    names = set()
    for part, section, group, line in all_lines(guide):
        if part["number"] > up_to_part or line.get("optional"):
            continue
        if group.get("pick") and line is not group["lines"][0] and section["id"] == "p1-new-bark":
            continue
        names.update(step["name"] for step in line["steps"] if not step.get("ref"))
    return names


def all_flags_set(guide) -> dict[str, bool]:
    return {flag: True for flag in guide_flags(guide)}


class TestGuideData(unittest.TestCase):
    def setUp(self):
        self.guide = load_guide()

    def test_species_names_exist(self):
        species = {entry["name"] for entry in json.loads(SPECIES.read_text(encoding="utf-8"))}
        for _, section, _, line in all_lines(self.guide):
            for step in line["steps"]:
                self.assertIn(step["name"], species, f"{section['id']}: unknown species {step['name']!r}")

    def test_event_flags_exist(self):
        known = {line.split()[1] for line in EVENT_FLAGS.read_text().splitlines() if line.strip()}
        for flag in guide_flags(self.guide):
            self.assertIn(flag, known)

    def test_map_names_exist(self):
        maps = set(re.findall(r" ([A-Za-z0-9]+)_MapAttributes$", CRYSTAL_SYMBOLS.read_text(), re.M))
        for part in self.guide["parts"]:
            for section in part["sections"]:
                for pattern in section.get("maps", []):
                    if pattern.endswith("*"):
                        self.assertTrue(any(m.startswith(pattern[:-1]) for m in maps), pattern)
                    else:
                        self.assertIn(pattern, maps, f"{section['id']}: unknown map {pattern}")

    def test_section_ids_are_unique(self):
        ids = [section["id"] for part in self.guide["parts"] for section in part["sections"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_totals_match_the_guide(self):
        # The guide's own count: 206 by the end (207 with the Virtual Console's Celebi.)
        self.assertEqual(len(required_names(self.guide, 10)), 206)
        self.assertEqual(len(required_names(self.guide, 1)), 46)


class TestCurrentPart(unittest.TestCase):
    def setUp(self):
        self.guide = load_guide()

    def number(self, badges, flags=None):
        return self.guide["parts"][current_part_index(self.guide, badges, flags or {})]["number"]

    def test_parts_follow_the_badges(self):
        self.assertEqual(self.number([]), 1)
        self.assertEqual(self.number(["Zephyr"]), 2)
        self.assertEqual(self.number(["Zephyr", "Hive", "Plain", "Fog"]), 5)
        self.assertEqual(self.number(["Zephyr", "Hive", "Plain", "Fog", "Glacier"]), 6)
        self.assertEqual(self.number(["Zephyr", "Hive", "Plain", "Fog", "Glacier", "Mineral"]), 6)
        self.assertEqual(self.number(["Zephyr", "Hive", "Plain", "Fog", "Glacier", "Mineral", "Storm"]), 7)
        johto = ["Zephyr", "Hive", "Plain", "Fog", "Storm", "Mineral", "Glacier", "Rising"]
        self.assertEqual(self.number(johto), 8)
        self.assertEqual(self.number(johto, {"EVENT_BEAT_ELITE_FOUR": True}), 9)
        self.assertEqual(self.number(johto + ["Boulder"]), 9)
        kanto = ["Boulder", "Cascade", "Thunder", "Rainbow", "Soul", "Marsh", "Volcano", "Earth"]
        self.assertEqual(self.number(johto + kanto), 10)

    def test_fifth_badge_other_than_pryce_stays_in_part_5(self):
        self.assertEqual(self.number(["Zephyr", "Hive", "Plain", "Fog", "Storm"]), 5)


class TestProgress(unittest.TestCase):
    def setUp(self):
        self.guide = load_guide()

    def test_new_game(self):
        progress = compute_progress(self.guide, {"badges": [], "owned": [], "flags": {}, "map": "PlayersHouse2F"})
        self.assertEqual(progress["part"], "part-1")
        self.assertEqual(progress["step"], "p1-new-bark")
        self.assertIn("p1-new-bark", progress["here"])
        self.assertEqual(progress["behind"], [])
        # Mom's savings only gives information: never a step, never done.
        self.assertFalse(progress["sections"]["p1-mom"]["trackable"])

    def test_step_moves_on_as_pokemon_are_owned(self):
        flags = {"EVENT_GOT_A_POKEMON_FROM_ELM": True, "EVENT_GAVE_MYSTERY_EGG_TO_ELM": True}
        state = {"badges": [], "owned": ["Cyndaquil"], "flags": flags, "map": "Route29"}
        # One starter of three is enough, and it doesn't have to evolve before the next step.
        progress = compute_progress(self.guide, state)
        self.assertEqual((progress["step"], progress["phase"]), ("p1-route-29", "catch"))
        self.assertTrue(progress["sections"]["p1-new-bark"]["caught"])
        self.assertFalse(progress["sections"]["p1-new-bark"]["done"])
        state["owned"] = ["Cyndaquil", "Quilava", "Typhlosion"]
        progress = compute_progress(self.guide, state)
        self.assertTrue(progress["sections"]["p1-new-bark"]["done"])
        self.assertEqual(progress["sections"]["p1-new-bark"]["lines_done"], 1)
        self.assertEqual(progress["here"], ["p1-route-29"])

    def test_story_steps_hold_a_step_up(self):
        flags = {"EVENT_GOT_A_POKEMON_FROM_ELM": True, "EVENT_GAVE_MYSTERY_EGG_TO_ELM": False}
        state = {"badges": [], "owned": ["Cyndaquil"], "flags": flags, "map": None}
        self.assertEqual(compute_progress(self.guide, state)["step"], "p1-new-bark")

    def test_step_waits_for_the_shinies_that_are_needed(self):
        flags = {"EVENT_GOT_A_POKEMON_FROM_ELM": True, "EVENT_GAVE_MYSTERY_EGG_TO_ELM": True}
        owned = ["Cyndaquil", "Pidgey", "Hoppip", "Sentret", "Hoothoot", "Rattata"]
        shinies = ["Cyndaquil", *["Pidgey"] * 3, *["Hoppip"] * 3, *["Sentret"] * 2, *["Hoothoot"] * 2, "Rattata"]
        state = {"badges": [], "owned": owned, "flags": flags, "map": None, "shinies": shinies}
        progress = compute_progress(self.guide, state)
        self.assertEqual(progress["step"], "p1-route-29")
        self.assertEqual(progress["sections"]["p1-route-29"]["to_catch"], [{"name": "Rattata", "shinies": 1}])
        state["shinies"] = [*shinies, "Rattata"]
        self.assertEqual(compute_progress(self.guide, state)["step"], "p1-route-46")

    def test_a_starter_kept_without_being_shiny_does_not_block(self):
        flags = {"EVENT_GOT_A_POKEMON_FROM_ELM": True, "EVENT_GAVE_MYSTERY_EGG_TO_ELM": True}
        state = {"badges": [], "owned": ["Cyndaquil"], "flags": flags, "map": None, "shinies": []}
        progress = compute_progress(self.guide, state)
        self.assertEqual(progress["step"], "p1-route-29")
        self.assertEqual(progress["living_dex"]["needed"]["Cyndaquil"], 0)
        # Until the egg is delivered there is still time to reset for a shiny one.
        state["flags"] = flags | {"EVENT_GAVE_MYSTERY_EGG_TO_ELM": False}
        to_catch = compute_progress(self.guide, state)["sections"]["p1-new-bark"]["to_catch"]
        self.assertEqual(to_catch, [{"name": "Cyndaquil", "shinies": 1}])
        # With the Day-Care open, it comes back as something left behind: three to breed.
        state |= {"flags": flags, "badges": ["Zephyr", "Hive"]}
        progress = compute_progress(self.guide, state)
        self.assertIn("p1-new-bark", progress["behind"])
        self.assertEqual(progress["living_dex"]["needed"]["Cyndaquil"], 3)

    def test_evolving_comes_after_everything_is_caught(self):
        evolved = {"Pidgeot", "Crobat"}
        state = {"badges": [], "owned": required_names(self.guide, 1) - evolved, "flags": all_flags_set(self.guide)}
        state["flags"]["EVENT_BEAT_ELITE_FOUR"] = False
        progress = compute_progress(self.guide, state)
        self.assertEqual((progress["step"], progress["phase"]), ("p1-route-29", "evolve"))
        self.assertFalse(progress["goal_next"])

    def test_one_covered_moon_stone_choice_is_enough(self):
        badges = ["Zephyr", "Hive"]
        flags = all_flags_set(self.guide) | {"EVENT_BEAT_ELITE_FOUR": False}
        evolutions = {"Wigglytuff", "Nidoqueen", "Nidoking"}
        owned = required_names(self.guide, 3) - evolutions
        collection = compute_living_dex(self.guide, 3, [], owned, flags)["missing"]
        shinies = [name for name in collection if name not in evolutions]
        state = {"badges": badges, "owned": owned, "flags": flags, "map": None}
        for spare in ("Jigglypuff", "Nidorina", "Nidorino"):
            with self.subTest(spare):
                progress = compute_progress(self.guide, state | {"shinies": [*shinies, spare]})
                self.assertEqual((progress["step"], progress["phase"]), ("p3-stones", "evolve"))
                dex = progress["living_dex"]
                self.assertEqual((dex["have"], dex["missing"]), (dex["total"], []))
                self.assertEqual(set(dex["needed"].values()), {0})
        with self.subTest("evolved"):
            evolved = state | {"owned": owned | {"Wigglytuff"}, "shinies": [*shinies, "Wigglytuff"]}
            self.assertTrue(compute_progress(self.guide, evolved)["goal_next"])
        with self.subTest("no spare yet: every option is open"):
            needed = compute_progress(self.guide, state | {"shinies": shinies})["living_dex"]["needed"]
            self.assertEqual([needed[name] for name in ("Jigglypuff", "Nidoran♀", "Nidoran♂")], [1, 1, 1])

    def test_not_complete_while_something_is_left_behind(self):
        badges = [*JOHTO_BADGES, *KANTO_BADGES]
        flags = all_flags_set(self.guide)
        owned = required_names(self.guide, 10)
        shinies = compute_living_dex(self.guide, 10, [], owned, flags)["missing"]
        state = {"badges": badges, "owned": owned, "flags": flags, "map": None}
        with self.subTest("a shiny Pidgey is missing"):
            progress = compute_progress(self.guide, state | {"shinies": [n for n in shinies if n != "Pidgey"]})
            self.assertEqual((progress["part"], progress["step"]), ("part-10", "p1-route-29"))
            self.assertEqual((progress["phase"], progress["goal_next"]), ("catch", False))
            self.assertEqual(progress["behind"], ["p1-route-29"])
        with self.subTest("a Pidgeot is not evolved"):
            progress = compute_progress(self.guide, state | {"owned": owned - {"Pidgeot"}, "shinies": shinies})
            self.assertEqual((progress["step"], progress["phase"]), ("p1-route-29", "evolve"))
        with self.subTest("only the optional Celebi is missing"):
            progress = compute_progress(self.guide, state | {"shinies": [n for n in shinies if n != "Celebi"]})
            self.assertEqual((progress["step"], progress["goal_next"], progress["behind"]), (None, True, []))

    def test_part_done_points_at_the_badge(self):
        owned = required_names(self.guide, 1)
        flags = all_flags_set(self.guide)
        flags["EVENT_BEAT_ELITE_FOUR"] = False
        progress = compute_progress(self.guide, {"badges": [], "owned": owned, "flags": flags, "map": None})
        self.assertIsNone(progress["step"])
        self.assertTrue(progress["goal_next"])
        self.assertEqual(progress["owned_count"], 46)

    def test_sections_left_behind(self):
        progress = compute_progress(
            self.guide, {"badges": ["Zephyr"], "owned": ["Pidgey"], "flags": {}, "map": "VioletPokecenter1F"}
        )
        self.assertEqual(progress["part"], "part-2")
        self.assertEqual(progress["step"], "p2-togepi")
        self.assertIn("p1-route-29", progress["behind"])
        self.assertNotIn("p1-mom", progress["behind"])

    def test_choice_counts_are_cumulative(self):
        owned = required_names(self.guide, 4) - {"Nidoking", "Nidoqueen", "Wigglytuff"}
        flags = all_flags_set(self.guide) | {"EVENT_BEAT_ELITE_FOUR": False}
        badges = ["Zephyr", "Hive", "Plain", "Fog"]
        state = {"badges": badges, "owned": owned | {"Wigglytuff"}, "flags": flags, "map": None}
        progress = compute_progress(self.guide, state)
        self.assertEqual(progress["behind"], [])
        self.assertEqual(progress["step"], "p5-union-ruins")
        # With the rest of the part caught, the Moon Stones are what is left.
        state["owned"] = owned | {"Wigglytuff", "Natu", "Xatu", "Smeargle", "Lapras", "Mantine"}
        progress = compute_progress(self.guide, state)
        self.assertEqual((progress["step"], progress["phase"]), ("p5-tohjo", "evolve"))
        state["owned"].add("Nidoking")
        self.assertEqual(compute_progress(self.guide, state)["step"], "p5-union-ruins")

    def test_optional_lines_do_not_block(self):
        owned = required_names(self.guide, 9)
        self.assertNotIn("Celebi", owned)
        progress = compute_progress(
            self.guide, {"badges": [], "owned": owned, "flags": all_flags_set(self.guide), "map": None}
        )
        self.assertTrue(progress["sections"]["p9-celebi"]["done"])


class TestGoldSilver(unittest.TestCase):
    def test_flags_the_game_lacks_are_skipped(self):
        guide = load_guide()
        flags = {"EVENT_GOT_SECRETPOTION_FROM_PHARMACY": True, "EVENT_FOUGHT_EUSINE": None}
        progress = compute_progress(guide, {"badges": [], "owned": [], "flags": flags, "map": None})
        cianwood = progress["sections"]["p5-cianwood"]
        self.assertEqual(cianwood["flags"], {"EVENT_GOT_SECRETPOTION_FROM_PHARMACY": True})
        self.assertTrue(cianwood["done"])


class TestMapMatches(unittest.TestCase):
    def test_exact_and_prefix(self):
        self.assertTrue(map_matches(["Route3"], "Route3"))
        self.assertFalse(map_matches(["Route3"], "Route30"))
        self.assertTrue(map_matches(["RuinsOfAlph*"], "RuinsOfAlphOutside"))
        self.assertFalse(map_matches(["RuinsOfAlph*"], None))


if __name__ == "__main__":
    unittest.main()
