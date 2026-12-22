"""Route 34 Day-Care hunts. The next egg's DVs exist before the man moves outside."""

from typing import Generator

from modules.battle_state import EncounterType
from modules.console import console
from modules.context import context
from modules.encounter import EncounterInfo, log_encounter
from modules.gb_info import _gen2_breeding_compatibility
from modules.map_gb import Direction
from modules.memory import game_has_started, get_event_flag, read_symbol
from modules.modes._interface import BotMode, BotModeError
from modules.pokemon_gen2 import PokemonGen2, get_party_gen2
from . import _navigation as nav, _pokecenter as pc
from ._menus import find_text_on_screen, select_menu_entry
from ._save import save_game
from ._soft_reset import soft_reset_to_overworld
from ._storage import active_box_records, get_new_box_pokemon, get_current_box_count, get_party_count, MONS_PER_BOX
from ._util import assert_game_has_started, tap_and_wait, wait_frames

DAY_CARE = (11, 24)
ROUTE_34 = (11, 1)
DITTO = 132


def shiny_denominator(a: PokemonGen2, b: PokemonGen2) -> int | None:
    """Rounded odds for fixed parents. None means neither can pass the required DVs."""

    def passes(mon):
        return mon.dvs.defense == 10 and (mon.dvs.special & 7) == 2

    for mon in (a, b):
        if mon.species_id == DITTO:
            return 64 if passes(mon) else None
    father, mother = (a, b) if a.gender == "male" else (b, a)
    # The child inherits from the opposite sex. Only eight Attack DVs allow
    # shininess, Speed must be 10 and the inherited Special high bit is random.
    ratio = mother.species.gender_ratio
    possible = sum(passes(father if attack * 16 + 10 <= ratio else mother) for attack in range(16) if attack & 2)
    return round(512 / possible) if possible else None


def _byte(symbol: str) -> int:
    return read_symbol(symbol, size=1)[0]


def read_egg() -> PokemonGen2:
    data = read_symbol("wEggMon", size=32)
    if not 1 <= data[0] <= 251:
        raise BotModeError("The Day-Care did not generate a valid egg.")
    egg = PokemonGen2.from_party_struct(data, "EGG")
    egg.is_egg = True
    return egg


def same_roll(egg, mon) -> bool:
    return mon is not None and egg.species_id == mon.species_id and egg.dvs == mon.dvs


def check_party(party, slot: int) -> None:
    if not 0 <= slot < len(party) or any(m.is_egg for m in party):
        raise BotModeError("Check the second parent slot and remove existing party eggs before starting.")
    if not any(m.current_hp for i, m in enumerate(party) if i != slot):
        raise BotModeError("Leave another healthy Pokémon in the party.")


def _check_start(slot: int, *, announce: bool = True) -> tuple[int, int]:
    man, lady = _byte("wDayCareMan"), _byte("wDayCareLady")
    if man & 64 or bool(man & 1) == bool(lady & 1):
        raise BotModeError("Leave exactly one parent in the Day-Care and collect any waiting egg first.")
    if context.rom.is_crystal and not get_event_flag("EVENT_GOT_ODD_EGG"):
        raise BotModeError("Receive the Odd Egg before starting Breeding.")
    target = 2 if man & 1 else 1
    node = nav.current_node()
    dx, dy = {"Up": (0, -1), "Down": (0, 1), "Left": (-1, 0), "Right": (1, 0)}[nav.get_facing_direction().name]
    if node.map != DAY_CARE or (node.x + dx, node.y + dy) != ((5 if target == 2 else 2), 3):
        raise BotModeError("Save facing the free Day-Care attendant on Route 34.")
    party = get_party_gen2()
    check_party(party, slot)
    first = PokemonGen2.from_party_struct(read_symbol(f"wBreedMon{3-target}", size=32))
    second = party[slot]
    quality, reason = _gen2_breeding_compatibility(first, second)
    if quality == "Incompatible":
        raise BotModeError(f"Incompatible parents. {reason}.")
    odds = shiny_denominator(first, second)
    if not odds:
        raise BotModeError("These parents cannot pass the DVs needed for a shiny egg. Try a shiny Ditto.")
    if announce:
        console.print(f"[cyan]{first.species_name} and {second.species_name} · shiny odds 1 in {odds}.[/]")
    return target, second.species_id


def _deposit_parent(slot: int, target: int, species: int) -> Generator:
    before = get_party_count()
    yield from nav.start_talking("the Day-Care attendant")
    for _ in range(420):
        if find_text_on_screen("Choose a") and find_text_on_screen("CANCEL"):
            break
        yield from tap_and_wait("A", 4)
    else:
        raise BotModeError("The attendant did not ask for a parent.")
    yield from wait_frames(24)
    for _ in range(12):
        current = _byte("wMenuCursorY") - 1
        if current == slot:
            break
        yield from tap_and_wait("Down" if current < slot else "Up", 8)
    else:
        raise BotModeError("Could not select the second parent.")
    for _ in range(240):
        if get_party_count() == before - 1:
            break
        yield from tap_and_wait("A", 5)
    yield from nav.wait_until_player_can_move()
    if (
        get_party_count() != before - 1
        or _byte(f"wBreedMon{target}Species") != species
        or not _byte("wDayCareMan") & 32
    ):
        raise BotModeError("Could not confirm a compatible pair. Check the chosen slot and held items.")


def _pace(map_key, x: int, y: int, done, limit: int) -> Generator:
    yield from nav.navigate_to_location(map_key, (x, y))
    for step in range(limit):
        if done():
            return
        yield from nav.navigate_to_location(map_key, (x + 1 - step % 2, y))
    raise BotModeError("The Day-Care walk took too long. Check the parents and egg in Manual.")


def _collect_and_hatch(egg: PokemonGen2) -> Generator:
    slot = get_party_count()
    if slot >= 6:
        raise BotModeError("A party slot is required to collect the egg.")
    yield from _pace(DAY_CARE, 3, 5, lambda: bool(_byte("wDayCareMan") & 64), 30000)
    if not same_roll(egg, read_egg()):
        raise BotModeError("The waiting egg changed. Check the Day-Care in Manual.")
    yield from nav.navigate_to_location(ROUTE_34, (15, 17))
    yield from nav.face_direction(Direction.Up)
    yield from nav.start_talking("the Day-Care Man")
    for _ in range(400):
        if get_party_count() == slot + 1:
            break
        yield from tap_and_wait("A", 5)
    yield from nav.wait_until_player_can_move()
    party = get_party_gen2()
    if len(party) != slot + 1 or not party[slot].is_egg or not same_roll(egg, party[slot]):
        raise BotModeError("Could not confirm receipt of the expected egg.")
    yield from _pace(ROUTE_34, 13, 17, lambda: read_symbol("wPartySpecies", offset=slot, size=1)[0] != 253, 40000)
    yield from nav.wait_until_player_can_move()
    if not same_roll(egg, get_party_gen2()[slot]):
        raise BotModeError("Hatched DVs differ from the Day-Care roll. Check the party before saving.")


def _store_hatchling(egg: PokemonGen2) -> Generator:
    yield from nav.navigate_to(nav.find_pc_destination, "a PC", avoid_encounters=True)
    if get_current_box_count() >= MONS_PER_BOX:
        yield from pc.change_box_at_pc(nav.current_node())
    before = active_box_records()
    party = get_party_gen2()
    if not same_roll(egg, party[-1]) or egg.is_shiny:
        raise BotModeError("Could not identify the ordinary hatchling to deposit.")
    yield from nav.face_direction(Direction.Up)
    yield from tap_and_wait("A", 20)
    if not (yield from pc._wait_for_any_text("BILL", "SOMEONE")):
        raise BotModeError("The PC did not open.")
    yield from select_menu_entry("BILL" if find_text_on_screen("BILL") else "SOMEONE")
    if not (yield from pc._wait_for_any_text("DEPOSIT")) or not (yield from select_menu_entry("DEPOSIT")):
        raise BotModeError("Could not open the deposit menu.")
    yield from wait_frames(110)
    for _ in range(10):
        position = _byte("wBillsPC_CursorPosition") + _byte("wBillsPC_ScrollPosition")
        if position == len(party) - 1 and _byte("wCurPartySpecies") == egg.species_id:
            break
        yield from tap_and_wait("Down", 16)
    else:
        raise BotModeError("Could not select the hatchling in the deposit list.")
    yield from tap_and_wait("A", 40)
    if not (yield from select_menu_entry("DEPOSIT")):
        raise BotModeError("Could not deposit the hatchling.")
    yield from wait_frames(45)
    yield from pc._leave_pc()
    if get_party_count() != len(party) - 1 or not same_roll(egg, get_new_box_pokemon(before)):
        raise BotModeError("Hatchling deposit could not be verified.")
    yield from nav.navigate_to_location(DAY_CARE, (3, 5), avoid_encounters=True)


class BreedingMode(BotMode):
    @staticmethod
    def name() -> str:
        return "Breeding"

    @staticmethod
    def is_selectable() -> bool:
        return context.rom.is_gen2 and game_has_started()

    def run(self) -> Generator:
        assert_game_has_started(self.name())
        config = context.config.breeding
        slot = config.second_parent - 1
        reset = config.method == "check_at_drop_off"
        if reset:
            yield from soft_reset_to_overworld()
        expected = _check_start(slot)
        deposit = True
        while True:
            if deposit:
                yield from _deposit_parent(slot, *expected)
            egg = read_egg()
            encounter = EncounterInfo.create(egg, EncounterType.Egg)
            encounter.is_repeat = False
            encounter.logged_encounter = None
            log_encounter(encounter)
            if not egg.is_shiny and reset:
                yield from soft_reset_to_overworld()
                if _check_start(slot, announce=False) != expected:
                    raise BotModeError("The saved parents changed. Check the save in Manual.")
                continue
            if egg.is_shiny:
                context.emulator.create_save_state("ShinyEgg")
                if not (yield from save_game()):
                    raise BotModeError("Could not confirm a save with the shiny egg. Check the ShinyEgg state.")
            yield from _collect_and_hatch(egg)
            if egg.is_shiny:
                context.emulator.create_save_state("ShinyHatch")
                if not (yield from save_game()):
                    raise BotModeError("Hatch verified but save failed. Check the ShinyHatch state.")
                context.message = f"Verified and saved a shiny {egg.species_name}!"
                context.set_manual_mode()
                return
            yield from _store_hatchling(egg)
            deposit = False
