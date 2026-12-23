"""
The dashboard's Guide page: a walkthrough (Mewlax's Professor Oak Challenge for Pokémon Crystal)
and where the player is in it.

The guide itself is `modules/web/static/guides/crystal-oak-challenge.json`, which the page also
loads directly. It has parts (one per badge, roughly), and each part has sections (a place or a
task). A section lists Pokémon as evolution lines; some lines are a choice ("pick one starter").
A section can also name event flags that must be set (story steps such as getting HM Surf.)

Which step the player is on comes from the game:
- the part, from the badges (and the Elite Four flag for the Kanto part), see `current_part_index()`;
- the step, the first section of that part with something left to catch or a story step to do. Once
  everything in the part is caught, the first section with something left to evolve. With the part
  finished, whatever earlier parts still have left. See `compute_progress()`;
- "you are here", from the map the player stands on;
- how many shinies each species still needs, from the shinies the player has, see `modules/living_dex.py`.

`read_game_state()` reads the emulator (main thread only); `compute_progress()` needs no emulator.
"""

import json
from functools import cache
from pathlib import Path

from modules.living_dex import compute_living_dex, own_species

GUIDES_PATH = Path(__file__).parent / "web" / "static" / "guides"
DEFAULT_GUIDE = "crystal-oak-challenge"

JOHTO_BADGES = ("Zephyr", "Hive", "Plain", "Fog", "Storm", "Mineral", "Glacier", "Rising")
KANTO_BADGES = ("Boulder", "Cascade", "Thunder", "Rainbow", "Soul", "Marsh", "Volcano", "Earth")
ELITE_FOUR_FLAG = "EVENT_BEAT_ELITE_FOUR"
TIMES_OF_DAY = ("morning", "day", "night")


@cache
def load_guide(guide_id: str = DEFAULT_GUIDE) -> dict:
    with open(GUIDES_PATH / f"{guide_id}.json", encoding="utf-8") as file:
        return json.load(file)


def guide_flags(guide: dict) -> list[str]:
    """Every event flag the guide looks at."""
    flags = {ELITE_FOUR_FLAG}
    for part in guide["parts"]:
        if "flag" in part.get("goal", {}):
            flags.add(part["goal"]["flag"])
        for section in part["sections"]:
            flags.update(entry["flag"] for entry in section.get("flags", []))
    return sorted(flags)


def current_part_index(guide: dict, badges: list[str], flags: dict[str, bool]) -> int:
    """
    The part of the guide that the badges say the player is in (0-based).

    The guide takes Pryce (Glacier) as the fifth badge and Jasmine and Chuck after him. With five
    or six Johto badges but no Glacier Badge, the player still has part 5's Pokémon to get.
    """
    johto = sum(1 for badge in JOHTO_BADGES if badge in badges)
    kanto = sum(1 for badge in KANTO_BADGES if badge in badges)
    if kanto >= 8:
        number = 10
    elif flags.get(ELITE_FOUR_FLAG) or kanto > 0:
        number = 9
    elif johto >= 8:
        number = 8
    elif johto == 7:
        number = 7
    elif johto >= 5:
        number = 6 if "Glacier" in badges else 5
    else:
        number = johto + 1
    numbers = [part["number"] for part in guide["parts"]]
    return numbers.index(number) if number in numbers else len(numbers) - 1


def _line_done(line: dict, owned: set[str]) -> bool:
    return all(step["name"] in owned for step in line["steps"] if not step.get("ref"))


def _line_to_catch(line: dict, owned: set[str], living_dex: dict | None) -> dict | None:
    """
    What is left to catch (or breed) for a line: the species, and how many shinies of it the living
    dex still needs. None if nothing is; evolving is not looked at here.
    """
    first = line["steps"][0]
    own = own_species(line)
    if not first.get("ref"):
        name = first["name"]
        have_one = any(species in owned for species in own)
        shinies = living_dex["needed"][name] if living_dex else 0
    elif line["steps"][1]["how"].startswith("Breed"):
        name = own[0]
        have_one = name in owned
        shinies = int(living_dex is not None and name in living_dex["missing"])
    else:
        # It evolves from a Pokémon that another line catches.
        return None
    return None if have_one and shinies == 0 else {"name": name, "shinies": shinies}


def _group_to_catch(group: dict, owned: set[str], living_dex: dict | None) -> list[dict]:
    """The `to_catch` entries of a group. A choice that is still open is a single entry, with its label."""
    left = [(line, entry) for line in group["lines"] if (entry := _line_to_catch(line, owned, living_dex))]
    if "pick" not in group:
        return [entry for line, entry in left if not line.get("optional")]
    if len(group["lines"]) - len(left) >= group["pick"]:
        return []
    started = [entry for line, entry in left if any(name in owned for name in own_species(line))]
    return started or [{"choice": group["label"]}]


def _section_progress(section: dict, owned: set[str], flags: dict[str, bool], living_dex: dict | None) -> dict:
    """
    `caught`: the story steps are done and nothing is left in `to_catch`. `done`: it is all evolved as well.
    `trackable` is False for sections that only give information (nothing to catch, no flag):
    they can't be finished, so they are never the current step.
    """
    lines_done = lines_total = 0
    groups_done = True
    has_lines = False
    to_catch = []
    for group in section.get("groups", []):
        has_lines |= len(group["lines"]) > 0
        to_catch.extend(_group_to_catch(group, owned, living_dex))
        done = [_line_done(line, owned) for line in group["lines"]]
        if "pick" in group:
            done_count = sum(done)
            lines_done += min(done_count, group["pick"])
            lines_total += group["pick"]
            groups_done &= done_count >= group["pick"]
        else:
            required = [d for d, line in zip(done, group["lines"]) if not line.get("optional")]
            lines_done += sum(required)
            lines_total += len(required)
            groups_done &= all(required)
    # A flag that is None doesn't exist in this game (Gold/Silver lack some of Crystal's events.)
    section_flags = {
        entry["flag"]: bool(flags.get(entry["flag"]))
        for entry in section.get("flags", [])
        if entry["flag"] not in flags or flags[entry["flag"]] is not None
    }
    trackable = has_lines or len(section_flags) > 0
    caught = trackable and not to_catch and all(section_flags.values())
    return {
        "trackable": trackable,
        "caught": caught,
        "done": caught and groups_done,
        "to_catch": to_catch,
        "lines_done": lines_done,
        "lines_total": lines_total,
        "flags": section_flags,
    }


def map_matches(patterns: list[str], map_name: str | None) -> bool:
    """`Route3` matches only Route 3; `RuinsOfAlph*` matches every map whose name starts like that."""
    if not map_name:
        return False
    for pattern in patterns:
        if pattern.endswith("*"):
            if map_name.startswith(pattern[:-1]):
                return True
        elif map_name == pattern:
            return True
    return False


def compute_progress(guide: dict, state: dict) -> dict:
    """
    :param state: `badges` (names), `owned` (species names), `flags` (flag name -> bool, or None
                  if the game doesn't have that flag),
                  `shinies` (species name of each shiny the player has, or None if no save is loaded),
                  `map` (the disassembly's map name, e.g. `Route29`, or None)
    :return: the current part and step, what that step is about (`phase`: `catch` or `evolve`),
             each section's state (by section ID), sections of earlier
             parts that are not finished (`behind`), the sections that are on the current map, and
             the shiny living dex up to the next badge (None if no save is loaded.)
    """
    owned = set(state.get("owned", []))
    flags = state.get("flags", {})
    badges = state.get("badges", [])
    map_name = state.get("map")

    part_index = current_part_index(guide, badges, flags)
    part = guide["parts"][part_index]
    shinies = state.get("shinies")
    living_dex = None if shinies is None else compute_living_dex(guide, part["number"], shinies, owned, flags)
    sections = {}
    behind = []
    here = []
    catch_step = evolve_step = None
    for index, guide_part in enumerate(guide["parts"]):
        for section in guide_part["sections"]:
            progress = _section_progress(section, owned, flags, living_dex)
            progress["here"] = map_matches(section.get("maps", []), map_name)
            sections[section["id"]] = progress
            if progress["here"]:
                here.append(section["id"])
            if not progress["trackable"] or progress["done"]:
                continue
            if index < part_index:
                behind.append(section["id"])
            elif index == part_index and not progress["caught"]:
                catch_step = catch_step or section["id"]
            elif index == part_index:
                evolve_step = evolve_step or section["id"]

    if not (catch_step or evolve_step) and behind:
        # The badge (or the end of the challenge) waits for what was left behind.
        catch_step = next((section_id for section_id in behind if not sections[section_id]["caught"]), None)
        evolve_step = behind[0]
    step = catch_step or evolve_step
    return {
        "part": part["id"],
        "part_number": part["number"],
        # Can be in an earlier part. None once this part and all before it are finished: the part's goal is next.
        "step": step,
        "phase": "catch" if catch_step else "evolve" if evolve_step else None,
        "goal_next": step is None,
        "sections": sections,
        "behind": behind,
        "here": here,
        "owned_count": len(owned),
        "living_dex": living_dex,
    }


def read_game_state() -> dict:
    """Reads what the guide needs from the running game (Gen 2 only; main thread only.)"""
    from modules import gb_info
    from modules.context import context
    from modules.map_gb import get_current_map_key, map_name_for_key
    from modules.memory import event_flag_exists, game_has_started, get_event_flag, read_symbol

    player = gb_info.get_player_dict()
    pokedex = gb_info.get_pokedex_dict()
    try:
        map_name = map_name_for_key(get_current_map_key())
    except Exception:
        map_name = None
    try:
        time_of_day = TIMES_OF_DAY[min(read_symbol("wTimeOfDay", size=1)[0] & 3, 2)]
    except Exception:
        time_of_day = None
    return {
        "game": context.rom.game_name,
        "badges": player["badges"],
        "moms_money": player.get("moms_money"),
        "owned": [entry["name"] for entry in pokedex["owned"]],
        "shinies": gb_info.get_shiny_species_held() if game_has_started() else None,
        "seen_count": len(pokedex["seen"]),
        "flags": {
            flag: get_event_flag(flag) if event_flag_exists(flag) else None for flag in guide_flags(load_guide())
        },
        "map": map_name,
        "time_of_day": time_of_day,
    }


def guide_response(rom) -> dict:
    """What `/guide` answers. `rom` is `context.rom` (or None when there is no game.)"""
    guide = load_guide()
    if rom is None or not rom.is_gb or rom.is_gen1:
        return {
            "guide": guide["id"],
            "available": False,
            "reason": "The guide follows Pokémon Crystal, so it can only follow a Gen 2 game.",
        }
    state = read_game_state()
    return {
        "guide": guide["id"],
        "available": True,
        "state": state,
        "progress": compute_progress(guide, state),
    }
