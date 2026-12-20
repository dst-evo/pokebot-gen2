"""
Prints the table of Crystal's phone rematch trainers for `modules/modes/gen2/_rematch_trainers.py`.

Usage: python utility/generate_crystal_rematch_trainers.py <path to a pret/pokecrystal clone>
(then format the module with `black -l 120`.)

Everything comes from the disassembly: phone IDs (`constants/phone_constants.asm`), the bit of each
trainer's "ready for rematch" flag (`data/events/engine_flags.asm`), map keys
(`constants/map_constants.asm`), the trainer's `object_event` and rematch tiers (`maps/*.asm`),
the weekday and time of day when calling them sets up a rematch (`engine/phone/scripts/*.asm`)
and the prize money of each tier (`data/trainers/parties.asm`, `data/trainers/attributes.asm`).
"""

import re
import sys
from pathlib import Path

WEEKDAYS = ["SUNDAY", "MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY"]
TIMES = {"MORN": "morning", "DAY": "day", "NITE": "night"}


def main(root: Path) -> None:
    def read(path: str) -> str:
        return (root / path).read_text(encoding="utf-8")

    # Phone IDs
    phone_ids: dict[str, int] = {}
    value = 0
    for line in read("constants/phone_constants.asm").split("NUM_PHONE_CONTACTS")[0].splitlines():
        line = line.strip()
        if line.startswith("const_skip"):
            value += 1
        elif line.startswith("const ") and not line.startswith("const_def"):
            phone_ids[line.split()[1]] = value
            value += 1

    # Map keys
    map_keys: dict[str, tuple[int, int]] = {}
    group, number = 0, 0
    for line in read("constants/map_constants.asm").splitlines():
        line = line.strip()
        if line.startswith("newgroup"):
            group += 1
            number = 0
        elif line.startswith("map_const "):
            number += 1
            map_keys[line.split()[1].rstrip(",")] = (group, number)

    # Rematch bits
    rematch_bits = {
        name.upper(): int(bit)
        for bit, name in re.findall(
            r"engine_flag wDailyRematchFlags, *(\d+) ; (\w+)", read("data/events/engine_flags.asm")
        )
    }

    # Prize money: base reward per class, then the level of the last Pokémon of each party, in
    # the order of the trainer constants within each class.
    base_reward: dict[str, int] = {}
    class_name = None
    for line in read("data/trainers/attributes.asm").splitlines():
        if line.startswith("; "):
            class_name = line[2:].strip().upper().replace(" ", "_")
        match = re.search(r"db (\d+) ; base reward", line)
        if match:
            base_reward[class_name] = int(match.group(1))
    trainer_ids: dict[tuple[str, str], int] = {}
    current_class = None
    for line in read("constants/trainer_constants.asm").splitlines():
        match = re.match(r"\s*trainerclass (\w+)", line)
        if match:
            current_class, index = match.group(1), 1
            continue
        match = re.match(r"\s*const (\w+)", line)
        if match and current_class is not None:
            trainer_ids[(current_class, match.group(1))] = index
            index += 1
    party_levels: dict[str, list[int]] = {}
    for group_text in re.split(r"\n(?=\w+Group:)", read("data/trainers/parties.asm")):
        group_name = group_text.split("Group:")[0].strip()
        levels = []
        for _, body in re.findall(r'db "([^"]*)@", TRAINERTYPE_\w+\n(.*?)db -1', group_text, re.S):
            levels.append(int(re.findall(r"db +(\d+), [A-Z]", body)[-1]))
        party_levels[group_name.upper()] = levels

    # Map scripts
    map_texts = {path.stem: path.read_text(encoding="utf-8") for path in (root / "maps").glob("*.asm")}
    phone_contacts = read("data/phone/phone_contacts.asm")

    rows = []
    for name, bit in sorted(rematch_bits.items(), key=lambda item: item[1]):
        phone_constant = next(constant for constant in phone_ids if constant.endswith("_" + name))
        trainer_class, trainer_constant, map_constant = re.search(
            rf"phone (\w+), +({name}\d), +(\w+),", phone_contacts
        ).groups()
        map_file = next(stem for stem, text in map_texts.items() if f"readmem w{name.title()}FightCount" in text)
        text = map_texts[map_file]
        script = re.search(rf"\n(\w+):\n\ttrainer \w+, {name}\d", text).group(1)
        x, y = map(
            int, re.search(rf"object_event +(\d+), +(\d+),[^\n]*OBJECTTYPE_TRAINER, \d+, {script},", text).groups()
        )
        beat_flag = re.search(rf"\ttrainer \w+, {name}\d, (\w+),", text).group(1)
        # The part of the map script that belongs to this trainer (a map can have two of them.)
        start = text.index(f"\n{script}:\n")
        next_trainer = re.search(r"\n(?!\.)\w+:\n\ttrainer ", text[start + 1 :])
        section = text[start : start + 1 + next_trainer.start()] if next_trainer else text[start:]
        fight_block = re.search(rf"readmem w{name.title()}FightCount(.*?)\n\.LoadFight0", section, re.S).group(1)
        gates = dict(re.findall(r"\.Fight(\d):\n\tcheck(?:event|flag) (\w+)", fight_block))
        tier_trainers = re.findall(r"\.LoadFight(\d):\n\tloadtrainer (\w+), (\w+)", section)
        tier_trainers.sort(key=lambda entry: int(entry[0]))
        payouts = []
        for _, cls, constant in tier_trainers:
            levels = party_levels[cls.replace("_", "")] if cls.replace("_", "") in party_levels else party_levels[cls]
            level = levels[trainer_ids[(cls, constant)] - 1]
            payouts.append(4 * base_reward[cls] * level)
        if len(gates) != len(tier_trainers) - 1:
            raise ValueError(f"{name}: {len(tier_trainers)} teams but gates {gates}")
        callee = (root / f"engine/phone/scripts/{name.lower()}.asm").read_text(encoding="utf-8")
        weekday, time = re.search(r"ifnotequal (\w+), \.\w+\n\tchecktime (\w+)", callee).groups()
        rows.append(
            dict(
                name=f"{trainer_class.replace('_', ' ').title().replace('Cooltrainerm', 'Cooltrainer').replace('Cooltrainerf', 'Cooltrainer').replace('Birdkeeper', 'Bird Keeper').replace('Bird_Keeper', 'Bird Keeper')} {name.title()}",
                phone_id=phone_ids[phone_constant],
                rematch_bit=bit,
                map=(
                    map_keys[map_constant]
                    if map_constant in map_keys
                    else map_keys[re.sub(r"(\D)(\d)", r"\1_\2", map_constant)]
                ),
                map_file=map_file,
                position=(x, y),
                weekday=WEEKDAYS.index(weekday),
                time=TIMES[time],
                beat_flag=beat_flag,
                fight_count=f"w{name.title()}FightCount",
                gates=tuple(gates.get(str(tier), "?") for tier in range(1, len(tier_trainers))),
                payouts=tuple(payouts),
            )
        )

    # Fly destinations: (flypoint index, name, bit in `wVisitedSpawns`, map key, coordinates)
    spawn_names = re.findall(r"^\tconst (SPAWN_\w+)", read("constants/map_data_constants.asm"), re.M)
    spawn_points = re.findall(r"^\tspawn (\w+), +(\d+), +(\d+)", read("data/maps/spawn_points.asm"), re.M)
    print("FLYPOINTS = (")
    for index, (landmark, spawn) in enumerate(
        re.findall(r"db LANDMARK_(\w+), +(SPAWN_\w+)", read("data/maps/flypoints.asm"))
    ):
        spawn_index = spawn_names.index(spawn)
        map_constant, x, y = spawn_points[spawn_index]
        print(
            f'    Flypoint({index}, "{landmark.replace("_", " ").title()}", {spawn_index}, {map_keys[map_constant]}, ({x}, {y})),'
        )
    print(")")

    for row in rows:
        print(
            f'    RematchTrainer("{row["name"]}", {row["phone_id"]}, {row["rematch_bit"]}, {row["map"]}, {row["position"]}, '
            f'{row["weekday"]}, "{row["time"]}", "{row["beat_flag"]}", "{row["fight_count"]}",\n'
            f"                   gates={row['gates']!r},\n"
            f"                   payouts={row['payouts']!r}),  # {row['map_file']}"
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
