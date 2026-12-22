"""One independent cartridge. Only single-player navigation uses the bot helpers."""

import mgba.vfs

from modules import game, libmgba
from modules.context import context
from modules.map_gb import Direction, clear_map_cache, get_current_map_key, get_gb_map
from modules.memory import get_event_flag
from modules.modes.gen2 import _navigation as nav
from modules.modes.gen2._save import save_game
from modules.modes.gen2._soft_reset import continue_saved_game
from modules.profiles import Profile
from modules.state_cache import StateCache
from . import Member, Party, TradeError

UPSTAIRS = (20, 1)


class Game:
    def __init__(self, profile: Profile, save: bytes):
        self.profile = profile
        self.gen1 = profile.rom.is_gen1
        self.symbols = game.get_game_data(profile.rom).symbols
        # No profile save file, state file, shutdown hook, audio or live bot
        # callbacks. Each core owns a separate copy of the entire battery file.
        libmgba.sounddevice = None
        self.emulator = libmgba.LibmgbaEmulator(profile, lambda: None, is_test_run=True)
        self.core = self.emulator._core
        self.battery = mgba.vfs.VFile.fromEmpty()
        if self.battery.write(save, len(save)) != len(save):
            raise TradeError("Could not copy the battery image.")
        self.battery.seek(0, 0)
        if not self.core.load_save(self.battery):
            raise TradeError(f"Could not open the save for {profile.path.name}.")
        self.core.reset()
        self.emulator.set_throttle(False)
        self.activate()
        self.run(continue_saved_game())
        self.run(nav.wait_until_player_can_move())

    def activate(self):
        game.set_rom(self.profile.rom)
        context.testing = True
        context.profile = self.profile
        context.emulator = self.emulator
        context.state_cache = StateCache()
        clear_map_cache()

    def run(self, actions):
        for _ in range(12000):
            try:
                next(actions)
            except StopIteration as result:
                return result.value
            self.emulator.run_single_frame()
            context.frame += 1
        raise TradeError(f"Timed out loading or moving in {self.profile.path.name}.")

    def approach_counter(self):
        self.activate()
        area = get_gb_map(get_current_map_key())
        if self.gen1:
            if not get_event_flag("EVENT_GOT_POKEDEX"):
                raise TradeError("Collect the Pokédex before visiting the Cable Club.")
            clerks = [(x, y + 1) for x, y, sprite in area.objects if sprite == 42]
            if not area.is_pokemon_center or len(clerks) != 1:
                raise TradeError("Save inside a Gen 1 Pokémon Center with a Cable Club counter.")
            self.run(nav.navigate_to_location(area.key, clerks[0]))
        else:
            if area.key != UPSTAIRS and not area.is_pokemon_center:
                raise TradeError("Save inside a Gen 2 Pokémon Center with access to the Time Capsule.")
            self.run(nav.navigate_to_location(UPSTAIRS, (13, 4)))
        self.run(nav.face_direction(Direction.Up))
        if nav.get_facing_direction() != Direction.Up:
            raise TradeError("Could not face the counter.")

    def read(self, symbol: str, size=1) -> bytes:
        return bytes(self.emulator.read_bytes(self.symbols[symbol.upper()][0], size))

    def screen(self, label: str) -> bool:
        # Only letters and the selection arrow are used for these prompts.
        tiles = bytes(0xED if c == ">" else ord(c) + 0x3F for c in label)
        return tiles in self.read("wTileMap", 360)

    def party(self, remote=False) -> Party:
        prefix, records = "wParty", "wPartyMons"
        if remote:
            prefix, records = ("wEnemyParty", "wEnemyMons") if self.gen1 else ("wOTParty", "wOTPartyMons")
        count = self.read(prefix + "Count")[0]
        if not 1 <= count <= 6:
            raise TradeError("Invalid or missing party.")
        size = 44 if self.gen1 else 48
        raw = self.read(records, count * size)
        species = self.read(prefix + "Species", count + 1)
        if species != raw[::size] + b"\xff":
            raise TradeError("Party contains an Egg or inconsistent species data.")
        return tuple(Member.parse(raw[i : i + size], self.gen1) for i in range(0, len(raw), size))

    def saved_data(self) -> bytes:
        # The Gen 1 Cable Club automatically saves the trade and replaces
        # SAVE with RESET. Gen 2 can also save explicitly back at the desk.
        if not self.gen1:
            self.activate()
            if not self.run(save_game()):
                raise TradeError("Could not confirm the Gen 2 save.")
        self.battery.seek(0, 0)
        data = self.battery.read_all()
        if not data.startswith(self.emulator.read_save_data()):
            raise TradeError("The battery image does not match the in-game save.")
        return data
