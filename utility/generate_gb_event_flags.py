"""
Generates the event flag lists for the Game Boy games from pret's disassemblies.

Usage:
    git clone --depth 1 https://github.com/pret/pokecrystal.git /tmp/pokecrystal
    git clone --depth 1 https://github.com/pret/pokegold.git /tmp/pokegold
    git clone --depth 1 https://github.com/pret/pokeyellow.git /tmp/pokeyellow
    git clone --depth 1 https://github.com/pret/pokered.git /tmp/pokered
    python utility/generate_gb_event_flags.py /tmp

This (re-)creates `modules/data/event_flags/{crystal,gold_silver,yellow,red_blue}.txt`, one
`<flag number> <flag name>` line per event flag, read from `constants/event_flags.asm` (Gen 2) or
`constants/event_constants.asm` (Gen 1).

The flag number is the bit index into `wEventFlags`: byte `number // 8`, bit `number % 8`
(see `FlagAction` in the disassemblies.) Gold and Silver share one list, as do Red and Blue.
"""

import re
import sys
from pathlib import Path

GAMES = {
    "crystal.txt": "pokecrystal/constants/event_flags.asm",
    "gold_silver.txt": "pokegold/constants/event_flags.asm",
    "yellow.txt": "pokeyellow/constants/event_constants.asm",
    "red_blue.txt": "pokered/constants/event_constants.asm",
}


def _evaluate(expression: str, const_value: int) -> int:
    """Evaluates the simple expressions used in `const_next`/`const_skip` (`$F0 - 2`, `200`, ...)"""
    expression = expression.replace("const_value", str(const_value))
    expression = re.sub(r"\$([0-9A-Fa-f]+)", lambda m: str(int(m.group(1), 16)), expression)
    if not re.fullmatch(r"[0-9 +\-*()]+", expression):
        raise ValueError(f"Cannot evaluate '{expression}'")
    return int(eval(expression))


def parse_event_constants(path: Path) -> list[tuple[int, str]]:
    flags = []
    const_value = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split(";", 1)[0].strip()
        if line == "":
            continue
        parts = line.split(None, 1)
        macro = parts[0]
        argument = parts[1].strip() if len(parts) > 1 else ""
        if macro == "const_def":
            const_value = _evaluate(argument.split(",")[0], 0) if argument else 0
        elif macro == "const":
            flags.append((const_value, argument))
            const_value += 1
        elif macro == "const_skip":
            const_value += _evaluate(argument, const_value) if argument else 1
        elif macro == "const_next":
            new_value = _evaluate(argument, const_value)
            if new_value < const_value:
                raise ValueError(f"const_next {argument} goes backwards in {path}")
            const_value = new_value
    return flags


def main() -> None:
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)

    source_directory = Path(sys.argv[1])
    output_directory = Path(__file__).parent.parent / "modules" / "data" / "event_flags"
    output_directory.mkdir(parents=True, exist_ok=True)
    for file_name, source in GAMES.items():
        flags = parse_event_constants(source_directory / source)
        with open(output_directory / file_name, "w", encoding="utf-8", newline="\n") as file:
            for number, name in flags:
                file.write(f"{number} {name}\n")
        print(f"{file_name}: {len(flags)} flags")


if __name__ == "__main__":
    main()
