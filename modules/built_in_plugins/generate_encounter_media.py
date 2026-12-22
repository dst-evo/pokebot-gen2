import os
import time
from pathlib import Path
from threading import Thread
from typing import Generator, TYPE_CHECKING

import PIL.Image

from modules.context import context
from modules.encounter import EncounterValue
from modules.modes import BotListener, BotMode, FrameInfo
from modules.plugin_interface import BotPlugin

if TYPE_CHECKING:
    from modules.battle_state import BattleOutcome
    from modules.encounter import EncounterInfo


class GifGeneratorListener(BotListener):
    def __init__(self):
        self._frames: list[PIL.Image.Image] = []

        # If the emulator video is disabled, generated GIFs end up with _some_ all-black frames
        # for some unclear reason.
        #
        # For a clever person with high quality standards, that of course means finding the root
        # cause of that behaviour and fixing it.
        #
        # Me? I just force-enable video while the GIF is being generated.
        self._video_was_enabled_before = context.video
        if not self._video_was_enabled_before:
            context.video = True

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        if len(self._frames) < 1000:
            self._frames.append(context.emulator.get_screenshot())

    def save_gif(self, directory: Path, file_name: str):
        if len(self._frames) > 0:
            if not directory.exists():
                directory.mkdir(parents=True)

            # Repeat the last frame for a second so you can actually read the text
            extra_frames = self._frames[1:]
            for _ in range(60):
                extra_frames.append(self._frames[-1])

            # Closest to 60 fps we can get, as Pillow only seems to support 10ms steps.
            milliseconds_per_frame = 20
            self._frames[0].save(
                directory / (file_name + ".tmp"),
                format="GIF",
                append_images=extra_frames,
                save_all=True,
                duration=milliseconds_per_frame,
                loop=0,
            )
            self._frames.clear()

            os.replace(directory / (file_name + ".tmp"), directory / file_name)

    def restore_video(self):
        if not self._video_was_enabled_before and context.bot_mode != "Manual":
            context.video = False


class GenerateEncounterMediaPlugin(BotPlugin, BotListener):
    def __init__(self):
        self._listener: GifGeneratorListener | None = None
        self._finished = False

    def _clear(self):
        if self._listener is not None:
            self._listener.restore_video()
            self._listener = None

    def get_additional_bot_listeners(self):
        self._clear()
        self._finished = False
        return [self]

    def handle_frame(self, bot_mode: BotMode, frame: FrameInfo):
        # Game Boy listeners confirm encounters only once the intro has finished. Buffer
        # candidate shiny intros without running filters or notifying anyone prematurely.
        from modules.memory import read_symbol
        from modules.modes.gen2._util import get_battle_mode
        from modules.pokemon_gen2 import DVs

        if get_battle_mode() != 1 or not context.config.logging.shiny_gifs:
            self._clear()
            self._finished = False
        elif not self._finished:
            if self._listener is None:
                offset = 0x0C if context.rom.is_gen1 else 0x06
                if not DVs.from_bytes(read_symbol("wEnemyMon", offset=offset, size=2)).is_shiny:
                    return
                self._listener = GifGeneratorListener()
            self._listener.handle_frame(bot_mode, frame)

    def on_battle_started(self, encounter: "EncounterInfo | None") -> Generator | None:
        self._finished = True
        if encounter is None or encounter.value is not EncounterValue.Shiny:
            self._clear()
        elif context.config.logging.shiny_gifs and self._listener is None:
            self._listener = GifGeneratorListener()
            self._listener.handle_frame(context.bot_mode_instance, None)

    def on_wild_encounter_visible(self, encounter: "EncounterInfo") -> Generator | None:
        # Finalise and save encounter GIF
        if self._listener is not None:
            gif_dir = context.profile.path / "screenshots" / "gifs"
            timestamp = time.strftime("%Y-%m-%d_%H-%M-%S")
            file_name = f"{timestamp}_{encounter.pokemon.species_name_for_stats}.gif"

            # Set the GIF's path so that other plugins can use it.
            encounter.gif_path = gif_dir / file_name

            Thread(
                target=self._listener.save_gif,
                args=(
                    gif_dir,
                    file_name,
                ),
            ).start()
            self._clear()

        return None

    def on_battle_ended(self, outcome: "BattleOutcome") -> Generator | None:
        self._clear()

        return None

    def on_egg_starting_to_hatch(self, hatching_pokemon: "EncounterInfo") -> Generator | None:
        return self.on_battle_started(hatching_pokemon)

    def on_egg_hatched(self, hatched_pokemon: "EncounterInfo") -> Generator | None:
        return self.on_wild_encounter_visible(hatched_pokemon)
