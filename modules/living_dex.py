"""
How many shinies of each species the shiny living dex still needs before the next badge.

A living dex has one Pokémon of every species at the same time, so every evolution stage needs a
shiny of its own: the Pidgey line needs three. Which species belong to which badge comes from the
guide (see `modules/guide.py`); everything of the current part and the parts before it counts.

The shinies the player has now (party, boxes, Day-Care) are taken off. A spare one counts for a
later stage of its line, because it can still evolve: with two shiny Pidgey, one is for Pidgeotto.

Catching comes before breeding, and nothing is asked for before it is possible:
- `one_until_part` on a line of the guide: the game gives only one of them (a starter, Togepi), so the
  line needs one shiny until that part, where the Day-Care opens and the others can be bred. Once its
  `taken_flag` is set without a shiny, the chance is gone and it needs none until then.
- `shiny_from_part`: the guide gets it from an in-game trade, which is never shiny, and shinies can be
  caught from that part on. (Aerodactyl has no wild ones, so its shiny is bred.)
- A baby that is only bred for itself: its evolutions are caught, so breeding one is enough.

Nothing here needs the emulator; `gb_info.get_shiny_species_held()` reads the shinies.
"""

from collections import Counter
from collections.abc import Iterable, Iterator


def own_species(line: dict) -> list[str]:
    """The species this line of the guide is there for (`ref` steps belong to another line.)"""
    return [step["name"] for step in line["steps"] if not step.get("ref")]


def _guide_lines(guide: dict) -> Iterator[tuple[dict, dict, dict]]:
    for part in guide["parts"]:
        for section in part["sections"]:
            for group in section.get("groups", []):
                for line in group["lines"]:
                    yield part, group, line


def bred_babies(guide: dict) -> set[str]:
    """Babies that can only be bred, from a Pokémon that can be caught (Pichu, but not the wild Doduo.)"""
    return {
        step["name"]
        for _, _, line in _guide_lines(guide)
        for step in line["steps"][1:]
        if step["how"].startswith("Breed") and "shiny_from_part" not in line
    }


def evolutions(guide: dict) -> dict[str, frozenset[str]]:
    """Species name -> every species it can still evolve into, directly or later."""
    evolves_to: dict[str, set[str]] = {}
    for _, _, line in _guide_lines(guide):
        names = [step["name"] for step in line["steps"]]
        for name in names:
            evolves_to.setdefault(name, set())
        for previous, step in zip(names, line["steps"][1:]):
            if step["how"].startswith("Breed"):
                # The guide breeds a baby from its evolution: Pikachu -> Pichu.
                evolves_to[step["name"]].add(previous)
            else:
                evolves_to[previous].add(step["name"])

    def later_stages(name: str) -> frozenset[str]:
        return frozenset(evolves_to[name]).union(*(later_stages(stage) for stage in evolves_to[name]))

    return {name: later_stages(name) for name in evolves_to}


def _chosen_lines(group: dict, held: Counter, owned: set[str]) -> list[dict]:
    """
    The lines of a "pick one" group that the player went for: the ones with a shiny first, then the
    ones in the Pokédex. Fewer than `pick` as long as the player has not chosen.
    """
    with_shiny = [line for line in group["lines"] if any(name in held for name in own_species(line))]
    in_pokedex = [
        line for line in group["lines"] if line not in with_shiny and any(name in owned for name in own_species(line))
    ]
    return (with_shiny + in_pokedex)[: group["pick"]]


def _line_targets(line: dict, part_number: int, held: Counter, flags: dict[str, bool]) -> list[str]:
    """The species of a line that can each have a shiny by the end of the part."""
    names = own_species(line)
    if part_number < line.get("shiny_from_part", 0):
        return []
    if part_number < line.get("one_until_part", 0):
        # Whichever stage the only one is in now. If it was taken without being shiny, there is no second try.
        in_hand = [name for name in names if name in held][:1]
        return in_hand or ([] if flags.get(line["taken_flag"]) else names[:1])
    return names


def _targets(
    guide: dict, part_number: int, held: Counter, owned: set[str], flags: dict[str, bool]
) -> tuple[set[str], set[str]]:
    """
    :return: The species that should each have a shiny by the end of the part, and the ones that may
             also be hunted but do not count towards the total: the other options of a choice that is
             still open, and optional Pokémon.
    """
    required: set[str] = set()
    possible: set[str] = set()
    for part in guide["parts"]:
        if part["number"] > part_number:
            continue
        for section in part["sections"]:
            for group in section.get("groups", []):
                lines = group["lines"]
                if "pick" in group:
                    chosen = _chosen_lines(group, held, owned)
                    if len(chosen) < group["pick"]:
                        others = [line for line in lines if line not in chosen]
                        possible.update(
                            name for line in others for name in _line_targets(line, part_number, held, flags)
                        )
                        chosen = (chosen + others)[: group["pick"]]
                    lines = chosen
                for line in lines:
                    (possible if line.get("optional") else required).update(
                        _line_targets(line, part_number, held, flags)
                    )
    return required, possible - required


def _still_missing(targets: set[str], held: Counter, later: dict[str, frozenset[str]]) -> set[str]:
    """The targets that are left once every held shiny is set against one of them."""
    missing = {name for name in targets if name not in held}
    spares = [
        name for name, count in held.items() if name in later for _ in range(count - 1 if name in targets else count)
    ]
    # The shiny with the fewest options goes first, and it takes the earliest stage it can become:
    # what is left is then what the most species can still fill.
    for name in sorted(spares, key=lambda name: (len(later[name]), name)):
        options = later[name] & missing
        if options:
            missing.remove(min(options, key=lambda option: (-len(later[option]), option)))
    return missing


def compute_living_dex(
    guide: dict, part_number: int, shinies: Iterable[str], owned: Iterable[str], flags: dict[str, bool]
) -> dict:
    """
    :param part_number: The part of the guide the player is in.
    :param shinies: Species name of every shiny the player has now (a species can be in it more than once.)
    :param owned: Species names registered in the Pokédex; tells which starter etc. the player picked.
    :param flags: Event flag name -> whether it is set.
    :return: `needed`: for every species in the guide, how many more shinies of it are of use before
             the next badge (for itself and for its later stages); `missing`: the species wanted by
             now that have no shiny yet; `have` and `total`: how much of the shiny living dex up to
             the next badge is covered; `held`: the shinies by species.
    """
    held = Counter(shinies)
    later = evolutions(guide)
    required, possible = _targets(guide, part_number, held, set(owned), flags)
    targets = required | possible
    missing = _still_missing(targets, held, later)
    # With a choice still open, a spare may already cover one of its options. That is the choice then, and the
    # other options are not wanted any more.
    required, possible = _targets(guide, part_number, Counter(targets - missing), set(owned), flags)
    missing &= required | possible
    babies = bred_babies(guide)
    return {
        "needed": {
            name: len(missing & ({name} if name in babies else stages | {name})) for name, stages in later.items()
        },
        "missing": sorted(missing),
        "have": len(required - missing),
        "total": len(required),
        "held": dict(held),
    }
