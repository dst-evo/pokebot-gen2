"""
Generates the bot's Pokémon sprites from the graphics in the pret/pokecrystal decompilation.

Usage:
    git clone --depth 1 https://github.com/pret/pokecrystal.git /tmp/pokecrystal
    python utility/generate_crystal_sprites.py /tmp/pokecrystal

This (re-)creates, for every Gen 1 and Gen 2 species, every Unown letter and the egg:

    modules/web/static/sprites/pokemon/{normal,shiny,anti-shiny}/<Species>.png       (128x128)
    modules/web/static/sprites/pokemon/{normal,shiny}-cropped/<Species>.png          (cropped to content)
    modules/web/static/sprites/pokemon/Egg.png
    modules/web/static/sprites/pokemon-animated/{normal,shiny,anti-shiny}/<Species>.gif
    modules/web/static/sprites/pokemon-animated/Egg.gif

and rewrites the animation length table in the stream overlay's `pokemon-sprite.js`. It also creates

    modules/web/static/sprites/other/Oak.png                (Prof. Oak, shown on the profile screen)
    modules/web/static/sprites/badges/<Johto badge>.png     (Zephyr ... Rising, as on the trainer card)

How the sprites are built, so they look like they do in the game:

- Each `front.png` is a vertical strip of square frames: frame 0 is the still picture, the others are
  the animation frames. Its embedded palette is the normal palette; `shiny.pal` holds the two
  shiny colours (Unown share `gfx/pokemon/unown/*.pal`).
- Pictures smaller than 7x7 tiles are padded the way `PadFrontpic` does it in the game: a 5x5
  picture sits horizontally centred at the bottom, a 6x6 picture at the bottom right.
- White background connected to the picture's border becomes transparent; enclosed white stays.
- The 56x56 box is centred in a 64x64 canvas and scaled 2x, matching the size of the old sprites.
- Animations follow each species' `anim.asm` (the animation played when a wild Pokémon appears),
  with durations in frames at the Game Boy's ~59.73 frames per second. The GIF then rests on the
  still picture for a second before it loops.
- Crystal has no anti-shiny Pokémon, but the overlay still asks for those files, so the
  anti-shiny sprites are copies of the normal ones.
"""

import json
import re
import shutil
import sys
from pathlib import Path

from PIL import Image

REPO = Path(__file__).resolve().parent.parent
SPRITES = REPO / "modules" / "web" / "static" / "sprites"
STATIC_DIR = SPRITES / "pokemon"
ANIMATED_DIR = SPRITES / "pokemon-animated"
OVERLAY_SPRITE_JS = REPO / "modules" / "web" / "static" / "stream-overlay" / "component" / "pokemon-sprite.js"

GB_FPS = 4194304 / 70224
REST_AFTER_ANIMATION_MS = 1000
CANVAS = 64
SCALE = 2


def file_name(name: str) -> str:
    # Same rules as `modules.files.make_string_safe_for_file_name`.
    name = name.replace("♂", "_m").replace("♀", "_f").replace("!", "em").replace("?", "qm")
    return re.sub(r"[^-_.()' a-zA-Z0-9]", "_", name)


def decomp_dir_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "_", name.lower().replace("♀", "_f").replace("♂", "_m").replace("\u2019", "_"))


def gb_color(value: int) -> int:
    # Same 5-bit -> 8-bit conversion as rgbgfx uses for the embedded palettes.
    return (value << 3) | (value >> 2)


def read_pal(path: Path) -> list[tuple[int, int, int]]:
    colors = []
    for match in re.finditer(r"RGB\s+(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", path.read_text()):
        colors.append(tuple(gb_color(int(c)) for c in match.groups()))
    return colors


def read_anim(path: Path) -> list[tuple[int, int]]:
    """Runs an `anim.asm` script and returns the (frame, duration in GB frames) it shows."""
    commands = []
    for line in path.read_text().splitlines():
        line = line.split(";")[0].strip()
        if not line:
            continue
        op, _, args = line.partition(" ")
        commands.append((op, [int(a) for a in args.replace(" ", "").split(",") if a]))

    result = []
    pc = 0
    repeat = 0
    while pc < len(commands):
        op, args = commands[pc]
        if op == "endanim":
            break
        if op == "setrepeat":
            repeat = args[0]
        elif op == "dorepeat":
            # See `PokeAnim_DoAnimScript.DoRepeat`: decrement, jump back unless it reached zero.
            if repeat:
                repeat -= 1
                if repeat:
                    pc = args[0]
                    continue
        elif op == "frame":
            result.append((args[0], args[1]))
        else:
            raise ValueError(f"Unknown animation command '{op}' in {path}")
        pc += 1
    return result


def load_frames(
    front_png: Path, shiny_colors: list[tuple[int, int, int]]
) -> tuple[list[Image.Image], list[Image.Image]]:
    """Returns (normal frames, shiny frames), each as 128x128 RGBA images."""
    picture = Image.open(front_png)
    assert picture.mode == "P", f"{front_png} is not an indexed image"
    size = picture.width
    count = picture.height // size

    palette = picture.getpalette()[:12]
    normal_colors = [tuple(palette[i * 3 : i * 3 + 3]) for i in range(4)]
    shiny_palette = [normal_colors[0], shiny_colors[0], shiny_colors[1], normal_colors[3]]

    offset = {40: (8, 16), 48: (8, 8), 56: (0, 0)}[size]

    normal_frames, shiny_frames = [], []
    for index in range(count):
        frame = picture.crop((0, index * size, size, (index + 1) * size))
        indices = _pixels(frame)
        transparent = _background(indices, size)
        for colors, target in ((normal_colors, normal_frames), (shiny_palette, shiny_frames)):
            image = Image.new("RGBA", (size, size))
            image.putdata([(0, 0, 0, 0) if transparent[i] else (*colors[indices[i]], 255) for i in range(size * size)])
            canvas = Image.new("RGBA", (CANVAS, CANVAS))
            margin = (CANVAS - 56) // 2
            canvas.paste(image, (margin + offset[0], margin + offset[1]))
            target.append(canvas.resize((CANVAS * SCALE, CANVAS * SCALE), Image.NEAREST))
    return normal_frames, shiny_frames


def _pixels(image: Image.Image) -> list[int]:
    # `getdata()` is deprecated from Pillow 12 on in favour of `get_flattened_data()`.
    return list(image.get_flattened_data() if hasattr(image, "get_flattened_data") else image.getdata())


def _background(indices: list[int], size: int) -> list[bool]:
    """Flood-fills colour 0 (white) from the border, so only the outside white becomes transparent."""
    seen = [False] * (size * size)
    stack = [i for i in range(size * size) if (i < size or i >= size * (size - 1) or i % size in (0, size - 1))]
    while stack:
        i = stack.pop()
        if seen[i] or indices[i] != 0:
            continue
        seen[i] = True
        x, y = i % size, i // size
        if x > 0:
            stack.append(i - 1)
        if x < size - 1:
            stack.append(i + 1)
        if y > 0:
            stack.append(i - size)
        if y < size - 1:
            stack.append(i + size)
    return seen


def indexed_to_rgba(picture: Image.Image, colors: list[tuple[int, int, int]], flood_fill: bool) -> Image.Image:
    """Colours an indexed Game Boy picture. Colour 0 becomes transparent: all of it (sprites) or only
    the part connected to the border (pictures drawn on the background)."""
    indices = _pixels(picture)
    if flood_fill:
        assert picture.width == picture.height
        transparent = _background(indices, picture.width)
    else:
        transparent = [index == 0 for index in indices]
    image = Image.new("RGBA", picture.size)
    image.putdata([(0, 0, 0, 0) if transparent[i] else (*colors[indices[i]], 255) for i in range(len(indices))])
    return image


def generate_oak(pokecrystal: Path) -> None:
    picture = Image.open(pokecrystal / "gfx" / "trainers" / "oak.png")
    palette = picture.getpalette()[:12]
    colors = [tuple(palette[i * 3 : i * 3 + 3]) for i in range(4)]
    save_png(SPRITES / "other" / "Oak.png", indexed_to_rgba(picture, colors, flood_fill=True))


def generate_badges(pokecrystal: Path) -> None:
    # `gfx/trainer_card/badges.png` holds the eight 16x16 badge faces (in the order of the
    # `TrainerCard_JohtoBadgesOAM` tiles) followed by the shine tiles. The trainer card draws them
    # with `PREDEFPAL_CGB_BADGE` from `gfx/sgb/predef.pal`.
    predef = (pokecrystal / "gfx" / "sgb" / "predef.pal").read_text()
    line = next(line for line in predef.splitlines() if "PREDEFPAL_CGB_BADGE" in line)
    values = [int(v) for v in re.findall(r"\d+", line.split(";")[0])]
    colors = [tuple(gb_color(v) for v in values[i : i + 3]) for i in range(0, 12, 3)]

    sheet = Image.open(pokecrystal / "gfx" / "trainer_card" / "badges.png").convert("L")
    # The PNG is 2-bit grey: white (index 0) ... black (index 3).
    indexed = sheet.point(lambda v: 3 - round(v / 85))
    for number, name in enumerate(["Zephyr", "Hive", "Plain", "Fog", "Mineral", "Storm", "Glacier", "Rising"]):
        face = indexed.crop((0, number * 16, 16, number * 16 + 16))
        badge = indexed_to_rgba(face, colors, flood_fill=False)
        save_png(SPRITES / "badges" / f"{name}.png", badge.resize((32, 32), Image.NEAREST))


def save_gif(path: Path, frames: list[Image.Image], script: list[tuple[int, int]]) -> float:
    """Writes the animated GIF and returns the animation's length in seconds (without the rest)."""
    sequence, durations = [], []
    elapsed_frames = 0
    elapsed_ms = 0
    for frame_index, length in script:
        elapsed_frames += length
        end_ms = round(elapsed_frames / GB_FPS * 100) * 10  # GIF delays have 10 ms resolution
        sequence.append(frames[frame_index])
        durations.append(max(end_ms - elapsed_ms, 20))
        elapsed_ms = end_ms
    sequence.append(frames[0])
    durations.append(REST_AFTER_ANIMATION_MS)

    path.parent.mkdir(parents=True, exist_ok=True)
    sequence[0].save(
        path,
        save_all=True,
        append_images=sequence[1:],
        duration=durations,
        loop=0,
        disposal=2,
        optimize=False,
    )
    return elapsed_frames / GB_FPS


def save_png(path: Path, image: Image.Image) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, optimize=True)


def main(pokecrystal: Path) -> None:
    gfx = pokecrystal / "gfx" / "pokemon"
    species = json.loads((REPO / "modules" / "data" / "species.json").read_text(encoding="utf-8"))
    names = sorted(
        {
            s["name"]: s["national_dex_number"]
            for s in species
            if 1 <= s["national_dex_number"] <= 251 and "?" not in s["name"]
        }.items(),
        key=lambda item: item[1],
    )
    assert len(names) == 251, len(names)

    # (file name, front.png, shiny.pal, anim.asm)
    entries = []
    for name, _ in names:
        if name == "Unown":
            for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                entries.append(
                    (
                        f"Unown ({letter})",
                        gfx / f"unown_{letter.lower()}" / "front.png",
                        gfx / "unown" / "shiny.pal",
                        gfx / f"unown_{letter.lower()}" / "anim.asm",
                    )
                )
            continue
        directory = gfx / decomp_dir_name(name)
        entries.append((file_name(name), directory / "front.png", directory / "shiny.pal", directory / "anim.asm"))

    # Remove sprites for species that don't exist in Crystal (Gen 3 species, Unown ! and ?).
    wanted = {entry[0] for entry in entries}
    for directory in ("normal", "shiny", "anti-shiny", "normal-cropped", "shiny-cropped"):
        for file in (STATIC_DIR / directory).glob("*.png"):
            if file.stem not in wanted:
                file.unlink()
    for directory in ("normal", "shiny", "anti-shiny"):
        for file in (ANIMATED_DIR / directory).glob("*.gif"):
            if file.stem not in wanted:
                file.unlink()

    lengths = {}
    for name, front, shiny_pal, anim in entries:
        normal_frames, shiny_frames = load_frames(front, read_pal(shiny_pal))
        script = read_anim(anim)
        for kind, frames in (("normal", normal_frames), ("shiny", shiny_frames)):
            save_png(STATIC_DIR / kind / f"{name}.png", frames[0])
            save_png(STATIC_DIR / f"{kind}-cropped" / f"{name}.png", frames[0].crop(frames[0].getbbox()))
            lengths[name] = save_gif(ANIMATED_DIR / kind / f"{name}.gif", frames, script)
        shutil.copyfile(STATIC_DIR / "normal" / f"{name}.png", STATIC_DIR / "anti-shiny" / f"{name}.png")
        shutil.copyfile(ANIMATED_DIR / "normal" / f"{name}.gif", ANIMATED_DIR / "anti-shiny" / f"{name}.gif")

    egg_frames, _ = load_frames(gfx / "egg" / "front.png", read_pal(gfx / "egg" / "shiny.pal"))
    save_png(STATIC_DIR / "Egg.png", egg_frames[0])
    lengths["Egg"] = save_gif(ANIMATED_DIR / "Egg.gif", egg_frames, read_anim(gfx / "egg" / "anim.asm"))

    table = "const spriteAnimationLengths = {\n"
    table += "".join(
        f"    {json.dumps(key) if not key.isidentifier() else key}: {value:.6f},\n" for key, value in lengths.items()
    )
    table += "};"
    source = OVERLAY_SPRITE_JS.read_text(encoding="utf-8")
    source, replaced = re.subn(r"const spriteAnimationLengths = \{.*?\n\};", lambda _: table, source, flags=re.S)
    assert replaced == 1, "Could not find the animation length table in pokemon-sprite.js"
    OVERLAY_SPRITE_JS.write_text(source, encoding="utf-8")

    generate_oak(pokecrystal)
    generate_badges(pokecrystal)

    print(f"Generated sprites for {len(entries)} Pokémon and the egg.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    main(Path(sys.argv[1]))
