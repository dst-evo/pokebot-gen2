"""
'Start the Game': starts a new game of Pokémon Crystal and plays it until the player can catch
Pokémon and has earned some money for Poké Balls, for the start of a stream.

 1. New game: picks the gender, sets the clock to this computer's time, names the player.
 2. Walks to Prof. Elm's lab (Mom hands over the Pokégear on the way.)
 3. Saves in front of the starter's Poké Ball and soft resets until the starter is shiny.
 4. Gets the Mystery Egg from Mr. Pokémon.
 5. Trains the starter on Route 30 up to `starter_level`, healing in Cherrygrove City.
 6. Fights the rival in Cherrygrove City on the way back.
 7. Names the rival (when the officer asks) and brings the egg to Prof. Elm.
 8. Gets the Poké Balls from Elm's aide and declines the catching tutorial on Route 29.
 9. Beats the trainers that `trainers_before_hunt` asks for, gets the phone numbers of those who
    fight rematches and buys Poké Balls (see `_trainer_tour.py`.)
10. Walks into the grass next to Cherrygrove City, saves and hands over to the Spin mode, with the
    rematch round turned on if step 9 was.

The settings are in `new_game.yml`. Every step is chosen from the game's own progress (event flags
and map scenes), so the mode can be stopped and started again at any point and carries on from
there.
"""

import random
from pathlib import Path
from typing import Callable, Generator

from modules.battle_state import EncounterType
from modules.console import console
from modules.context import context
from modules.durable_files import write_atomically
from modules.encounter import EncounterInfo, handle_encounter
from modules.map_gb import Direction, MapKey, NoPathFound, PathNode, find_path, get_current_position, get_gb_map
from modules.memory import game_has_started, get_event_flag, read_symbol
from modules.modes._interface import BattleAction, BotMode, BotModeError
from ._menus import find_text_on_screen, get_cursor_row_for_column, move_cursor_to_row, select_menu_entry
from ._navigation import current_node, face_direction, navigate_to, path_length_to, player_can_move
from ._new_game import play_through_script
from ._party import get_lead, party_is_fully_healed
from ._pokecenter import heal_in_pokemon_center
from ._save import close_menus, save_game
from ._soft_reset import mash_button, soft_reset_to_overworld
from ._stats_screen import check_gift_on_stats_screen
from ._storage import get_party_count
from ._story_save import (
    NEW_GAME_MARKER,
    PLAYER_DATA_SIZE,
    PROTECTED,
    SRAM_SIZE,
    STARTER_MARKER,
    STORY_MARKER,
    UNREADABLE_STATE,
    check_progress,
    checkpoint,
    is_before_new_game,
    is_own_new_game,
    player_identity,
)
from ._trainer_id import (
    FRAMES_UNTIL_PLAYER_ID,
    MAX_MENU_VISITS,
    choose_new_game_with_trainer_id,
    read_trainer_id,
)
from ._trainer_tour import (
    SPROUT_TOWER_1F,
    SPROUT_TOWER_2F,
    SPROUT_TOWER_3F,
    TrainerTour,
    lead_is_too_weak_to_fight,
    turn_on_rematch_round,
)
from ._util import get_battle_mode, is_script_running, tap_and_wait, wait_frames
from .soft_resets import read_gift_pokemon_when_complete
from .spin import Gen2SpinMode

# Map keys (group, number) from pokecrystal's `constants/map_constants.asm`.
ROUTE_29: MapKey = (24, 3)
NEW_BARK_TOWN: MapKey = (24, 4)
ELMS_LAB: MapKey = (24, 5)
PLAYERS_HOUSE_1F: MapKey = (24, 6)
ROUTE_30: MapKey = (26, 1)
ROUTE_36: MapKey = (10, 3)
CHERRYGROVE_CITY: MapKey = (26, 3)
MR_POKEMONS_HOUSE: MapKey = (26, 10)
# The New Bark, Cherrygrove and Violet map groups and Sprout Tower: everything this mode walks through, with its houses.
STORY_MAP_GROUPS = (24, 26, 10)
STORY_DUNGEONS = (SPROUT_TOWER_1F, SPROUT_TOWER_2F, SPROUT_TOWER_3F)

# Map scenes (the order of `scene_script`s in each map's script in pokecrystal's `maps/`.)
SCENE_PLAYERSHOUSE1F_MEET_MOM = 0
SCENE_ELMSLAB_CANT_LEAVE = 1
SCENE_ELMSLAB_MEET_OFFICER = 3
SCENE_ELMSLAB_AIDE_GIVES_POKE_BALLS = 6
SCENE_CHERRYGROVECITY_MEET_RIVAL = 1

# Where things are in Elm's lab (its `object_event`s and `coord_event`s.)
STARTER_POKE_BALLS = {"Cyndaquil": (6, 3), "Totodile": (7, 3), "Chikorita": (8, 3)}
ELM = (5, 2)
OFFICER_TRIGGERS = {(4, 5), (5, 5)}
AIDE_TRIGGERS = {(4, 8), (5, 8)}
MOM_TRIGGERS = {(8, 4), (9, 4)}
# Walking east through these starts the rival battle (`coord_event`s in `maps/CherrygroveCity.asm`.)
RIVAL_TRIGGERS = {(CHERRYGROVE_CITY, 33, 6), (CHERRYGROVE_CITY, 33, 7)}
# Where the grass of each route is measured from, to find the patch closest to Cherrygrove City:
# the city's edge towards that route.
CATCHING_ROUTES: dict[str, tuple[MapKey, PathNode]] = {
    "Route 29": (ROUTE_29, PathNode(CHERRYGROVE_CITY, 39, 6)),
    "Route 30": (ROUTE_30, PathNode(CHERRYGROVE_CITY, 16, 0)),
}

# Written to the profile while soft resetting for the starter, so that a restart of the bot on the
# title screen continues that game instead of starting a new one.
SOFT_RESET_MARKER = STARTER_MARKER

# How long to press A after loading the save before the starter has to be in the party.
MAX_FRAMES_UNTIL_STARTER = 60 * 60
# How long the intro and title screen may take before the main menu shows.
MAX_FRAMES_UNTIL_MAIN_MENU = 60 * 60
SAVE_ATTEMPTS = 5
# How many frames to wait before leaving the intro when looking for a trainer ID, so that each reset gives other
# IDs. Tried out on Crystal 1.0 and 1.1: each of these opens the main menu at another time. The game ignores START
# before that, and in some of the scenes after it, so other delays often repeat the same few times.
INTRO_DELAYS = range(240, 560)


def get_scene(symbol: str) -> int:
    return read_symbol(symbol, size=1)[0]


def has_event(name: str) -> bool:
    return get_event_flag(name)


def find_grass_spot(
    route: MapKey, reference: PathNode, avoid_tiles: set[tuple[MapKey, int, int]] | None = None
) -> tuple[MapKey, tuple[int, int]]:
    """
    :return: The tile on `route` that is closest to `reference` (on foot) on which wild Pokémon
             appear and that has a neighbour on which they do, too, to walk back and forth on.
    """

    def is_spot(node: PathNode) -> bool:
        if node.map != route:
            return False
        gb_map = get_gb_map(route)
        tile = gb_map.tile(node.x, node.y)
        if tile is None or not tile.has_encounters:
            return False
        for direction in Direction:
            neighbour = gb_map.tile(node.x + direction.dx, node.y + direction.dy)
            if neighbour is not None and neighbour.has_encounters:
                return True
        return False

    try:
        path = find_path(reference, is_spot, blocked=avoid_tiles)
    except NoPathFound:
        raise BotModeError(f"Could not find any grass on {get_gb_map(route).name}.")
    destination = path[-1].to if len(path) > 0 else reference
    return destination.map, destination.coordinates


def grass_directions(spot_map: MapKey, spot: tuple[int, int]) -> list[str]:
    """:return: The directions in which a neighbouring tile of `spot` has wild encounters."""
    gb_map = get_gb_map(spot_map)
    result = []
    for direction in (Direction.Left, Direction.Right, Direction.Up, Direction.Down):
        neighbour = gb_map.tile(spot[0] + direction.dx, spot[1] + direction.dy)
        if neighbour is not None and neighbour.has_encounters:
            result.append(direction.button)
    return result


class Gen2StartTheGameMode(BotMode):
    # The rival battle (and any trainer that spots the player on the way) is fought.
    fights_trainer_battles = True
    # A fifth move does not pause the opening, `new_move: stop` counts as `learn_best` here.
    learns_moves_by_itself = True

    @staticmethod
    def name() -> str:
        return "Start the Game"

    @staticmethod
    def is_selectable() -> bool:
        # It starts a new game, so it can be started from the title screen, too.
        return context.rom is not None and context.rom.is_crystal

    def __init__(self):
        super().__init__()
        self._prepared = False
        self._resume_starter = False
        self._training = False
        self._needs_healing = False
        self._tour = TrainerTour(train=self._train_for_tour)

    # -----------------------------------------------------------------------------------------
    # Battles
    # -----------------------------------------------------------------------------------------

    def on_battle_started(self, encounter: EncounterInfo | None) -> BattleAction | None:
        if encounter is None:
            # Trainer battles: the rival, or a trainer who spotted the player.
            return BattleAction.Fight
        if not self._training:
            # Runs away, unless it is a shiny (or matches a custom catch filter.)
            return handle_encounter(encounter)
        action = handle_encounter(encounter, enable_auto_battle=True)
        if action is BattleAction.Fight and lead_is_too_weak_to_fight():
            return BattleAction.RunAway
        return action

    def on_battle_ended(self, outcome) -> None:
        if self._training and lead_is_too_weak_to_fight():
            self._needs_healing = True

    def on_trainer_battle_ended(self, outcome) -> None:
        self._tour.on_trainer_battle_ended(outcome)

    # -----------------------------------------------------------------------------------------
    # Main loop
    # -----------------------------------------------------------------------------------------

    def on_start(self) -> None:
        if not context.rom.is_crystal:
            raise BotModeError("'Start the Game' only knows the story of Pokémon Crystal.")
        replace = context.replace_save_once
        context.replace_save_once = False
        if replace:
            for marker in (STARTER_MARKER, STORY_MARKER, NEW_GAME_MARKER):
                (context.profile.path / marker).unlink(missing_ok=True)
        else:
            self._check_nothing_is_lost()
        self._prepared = True

    def _check_nothing_is_lost(self) -> None:
        """Raises unless the mode can carry on the game that is running, or start one without replacing any."""
        profile = context.profile.path
        if context.emulator.initial_save_size not in (0, SRAM_SIZE, SRAM_SIZE + 48):
            raise BotModeError(PROTECTED)
        started = game_has_started()
        if started:
            self._check_game_is_at_the_start()
        player_data = read_symbol("wGameData", size=PLAYER_DATA_SIZE)
        player = bytes(player_data[:2]) if started else None
        try:
            is_own_game = is_own_new_game(profile, player_data)
            self._resume_starter = check_progress(profile, context.emulator.read_save_data(), player, is_own_game)
            in_introduction = not started and not is_before_new_game(player_data)
            if in_introduction and not is_own_game and not self._resume_starter:
                raise BotModeError(PROTECTED)
        except (OSError, UnicodeError, BotModeError) as error:
            unreadable = not started and context.emulator.state_load_failed
            raise BotModeError(UNREADABLE_STATE if unreadable else PROTECTED) from error
        if not started and not self._resume_starter and context.emulator.state_load_failed:
            raise BotModeError(UNREADABLE_STATE)

    @staticmethod
    def _remember_progress() -> str:
        signature = checkpoint(context.emulator.read_save_data(), read_symbol("wPlayerID", size=2))
        write_atomically(context.profile.path / STORY_MARKER, signature)
        return signature

    def on_game_saved(self) -> None:
        self._remember_progress()

    def run(self) -> Generator:
        if not self._prepared:
            self.on_start()
        if not game_has_started():
            yield from self._start_or_continue_game()
        elif self._resume_starter:
            yield from self._resume_interrupted_attempt()
        yield from play_through_script()
        self._check_game_is_at_the_start()
        self._remember_progress()

        while True:
            step = self._next_step()
            if step is None:
                break
            yield from step
            yield from play_through_script()

        yield from self._go_catching()

    def _resume_interrupted_attempt(self) -> Generator:
        # A state may have been captured between receiving the gift and inspecting its stats.
        if get_current_position()[0] != ELMS_LAB or get_party_count() > 1 or not context.config.new_game.shiny_starter:
            raise BotModeError(PROTECTED)
        if get_party_count():
            starter = yield from read_gift_pokemon_when_complete(in_box=False)
            if starter is None or EncounterInfo.create(starter, EncounterType.Gift).is_of_interest:
                raise BotModeError("Check the interrupted starter in Manual before resetting. It may be a match.")
        yield from soft_reset_to_overworld()

    def _next_step(self) -> Generator | None:
        """:return: What to do next, from how far the story has got. `None` once the hunt can start."""
        map_key, _ = get_current_position()
        lead = get_lead()
        if lead is None:
            if map_key == ELMS_LAB and get_scene("wElmsLabSceneID") == SCENE_ELMSLAB_CANT_LEAVE:
                return self._get_starter()
            return self._go_to_elm()
        if not has_event("EVENT_GOT_MYSTERY_EGG_FROM_MR_POKEMON"):
            return self._get_egg()
        if get_scene("wCherrygroveCitySceneID") == SCENE_CHERRYGROVECITY_MEET_RIVAL:
            if lead.level < context.config.new_game.starter_level:
                return self._train()
            if not party_is_fully_healed():
                return self._heal_before_rival()
        if not has_event("EVENT_GAVE_MYSTERY_EGG_TO_ELM"):
            # The rival battle happens on the way, in Cherrygrove City.
            return self._return_egg()
        if get_scene("wElmsLabSceneID") == SCENE_ELMSLAB_AIDE_GIVES_POKE_BALLS:
            return self._get_poke_balls()
        if context.config.new_game.trainers_before_hunt != "none":
            return self._tour.next_step()
        return None

    def _check_game_is_at_the_start(self) -> None:
        map_key, _ = get_current_position()
        is_story_map = map_key[0] in STORY_MAP_GROUPS or map_key in STORY_DUNGEONS
        if read_symbol("wJohtoBadges", size=1)[0] != 0 or not is_story_map:
            raise BotModeError("This game is past the start of the story. Use a fresh profile for Start the Game.")

    # -----------------------------------------------------------------------------------------
    # Walking
    # -----------------------------------------------------------------------------------------

    def _avoid_tiles(self) -> set[tuple[MapKey, int, int]]:
        # Until the starter is strong enough, the rival must not be met.
        lead = get_lead()
        if (
            get_scene("wCherrygroveCitySceneID") == SCENE_CHERRYGROVECITY_MEET_RIVAL
            and lead is not None
            and lead.level < context.config.new_game.starter_level
        ):
            return set(RIVAL_TRIGGERS)
        return set()

    def _walk(
        self,
        is_destination: Callable[[PathNode], bool],
        description: str,
        stop_condition: Callable[[], bool] | None = None,
    ) -> Generator:
        yield from navigate_to(
            is_destination,
            description,
            stop_condition=stop_condition,
            avoid_tiles=self._avoid_tiles(),
            while_interrupted=play_through_script,
        )

    def _walk_to(self, map_key: MapKey, tiles: set[tuple[int, int]], description: str) -> Generator:
        yield from self._walk(lambda node: node.map == map_key and node.coordinates in tiles, description)

    def _walk_to_map(self, map_key: MapKey, description: str) -> Generator:
        yield from self._walk(lambda node: node.map == map_key, description)

    def _talk_to(self, map_key: MapKey, position: tuple[int, int], description: str) -> Generator:
        """Walks to the tile below a person or object, faces it and presses A."""
        yield from self._walk_to(map_key, {(position[0], position[1] + 1)}, description)
        yield from face_direction(Direction.Up)
        yield from tap_and_wait("A", 10, hold_frames=2)
        yield from play_through_script()

    def _walk_in_grass(self, directions: list[str], stop_condition: Callable[[], bool]) -> Generator:
        """
        Walks back and forth until `stop_condition` is true, like the Spin mode, but goes through texts
        and phone calls that come up in the meantime.
        """
        direction_index = 0
        direction = directions[0]
        failed_attempts = 0
        while not stop_condition():
            if not player_can_move():
                yield from play_through_script()
                continue
            moved = yield from Gen2SpinMode._walk_until_step_completes(direction)
            if moved:
                failed_attempts = 0
                direction = {"Left": "Right", "Right": "Left", "Up": "Down", "Down": "Up"}[direction]
            elif get_battle_mode() == 0 and not is_script_running():
                failed_attempts += 1
                if failed_attempts > 8:
                    raise BotModeError("The player seems to be stuck and cannot walk back and forth.")
                direction_index = (direction_index + 1) % len(directions)
                direction = directions[direction_index]
        context.emulator.reset_held_buttons()

    # -----------------------------------------------------------------------------------------
    # The steps of the story
    # -----------------------------------------------------------------------------------------

    def _start_or_continue_game(self) -> Generator:
        """
        Resets the game and starts a new one, or continues the saved game if the bot was soft
        resetting for the starter (and was restarted in the meantime.)
        """
        trainer_id = None if self._resume_starter else context.config.new_game.trainer_id
        if trainer_id is not None:
            yield from self._start_game_with_trainer_id(trainer_id)
        else:
            yield from self._open_main_menu()
            yield from self._choose_menu_entry()
        # The gender, the clock, Prof. Oak's speech and the player's name, until the player
        # wakes up in their room (or, when continuing, the summary of the saved game.)
        yield from play_through_script()

    @staticmethod
    def _open_main_menu(intro_delay: int = 0) -> Generator:
        context.emulator.reset_held_buttons()
        context.emulator.reset()
        yield
        yield from wait_frames(intro_delay)

        # START skips the intro and the title screen, and does nothing in the main menu.
        for frame in range(MAX_FRAMES_UNTIL_MAIN_MENU):
            new_game = find_text_on_screen("NEW GAME")
            if new_game is not None and get_cursor_row_for_column(new_game[0]) is not None:
                break
            mash_button("Start", frame)
            yield
        else:
            raise BotModeError("The main menu did not show up after resetting the game.")
        context.emulator.reset_held_buttons()
        yield from wait_frames(10)

    def _choose_menu_entry(self) -> Generator:
        if self._resume_starter:
            if find_text_on_screen("CONTINUE") is None:
                raise BotModeError("Expected the saved starter hunt. CONTINUE is missing. Check the game in Manual.")
            console.print("[cyan]Continuing the saved game to soft reset for the starter.[/]")
            if not (yield from select_menu_entry("CONTINUE")):
                raise BotModeError("Could not select CONTINUE in the main menu.")
        else:
            console.print("[cyan]Starting a new game.[/]")
            self._soft_reset_marker().unlink(missing_ok=True)
            if not (yield from select_menu_entry("NEW GAME")):
                raise BotModeError("Could not select NEW GAME in the main menu.")
            yield from wait_frames(FRAMES_UNTIL_PLAYER_ID)
            self._remember_new_game()

    def _start_game_with_trainer_id(self, trainer_id: int) -> Generator:
        console.print(f"[cyan]Starting a new game with trainer ID {trainer_id:05}. This can take a long time.[/]")
        self._soft_reset_marker().unlink(missing_ok=True)
        for intro_delay in random.sample(INTRO_DELAYS, MAX_MENU_VISITS):
            yield from self._open_main_menu(intro_delay)
            new_game = find_text_on_screen("NEW GAME")
            if new_game is None or not (yield from move_cursor_to_row(new_game[1], new_game[0])):
                raise BotModeError("Could not select NEW GAME in the main menu.")
            if not (yield from choose_new_game_with_trainer_id(trainer_id)):
                console.print(f"[cyan]Trainer ID {trainer_id:05} did not come up. Resetting to try other ones.[/]")
                continue
            # Also when it is the wrong one, so that the mode can be started again from here.
            self._remember_new_game()
            if read_trainer_id() == trainer_id:
                console.print(f"[bold green]The trainer ID is {trainer_id:05}.[/]")
                return
            console.print(f"[yellow]Got trainer ID {read_trainer_id():05} instead of {trainer_id:05}. Resetting.[/]")
        raise BotModeError(f"Could not get trainer ID {trainer_id:05}. Try again, or leave `trainer_id` empty.")

    @staticmethod
    def _remember_new_game() -> None:
        identity = player_identity(read_symbol("wGameData", size=PLAYER_DATA_SIZE))
        write_atomically(context.profile.path / NEW_GAME_MARKER, identity)

    def _go_to_elm(self) -> Generator:
        if get_scene("wPlayersHouse1FSceneID") == SCENE_PLAYERSHOUSE1F_MEET_MOM:
            # Mom hands over the Pokégear (and asks for the day of the week) when the player walks
            # past her.
            console.print("[cyan]Going downstairs to Mom.[/]")
            yield from self._walk_to(PLAYERS_HOUSE_1F, MOM_TRIGGERS, "Mom")
            return
        console.print("[cyan]Walking to Prof. Elm's lab.[/]")
        # Prof. Elm's speech starts when the player enters the lab.
        yield from self._walk_to_map(ELMS_LAB, "Prof. Elm's lab")

    def _get_starter(self) -> Generator:
        starter = context.config.new_game.starter
        ball = STARTER_POKE_BALLS[starter]
        console.print(f"[cyan]Going to {starter}'s Poké Ball.[/]")
        yield from self._walk_to(ELMS_LAB, {(ball[0], ball[1] + 1)}, f"{starter}'s Poké Ball")
        yield from face_direction(Direction.Up)

        if context.config.new_game.shiny_starter:
            signature = yield from self._save()
            write_atomically(self._soft_reset_marker(), signature)
            first_attempt = True
            while context.bot_mode != "Manual":
                if not first_attempt:
                    yield from soft_reset_to_overworld()
                first_attempt = False
                if (yield from self._receive_starter()):
                    break
            else:
                return
            # The starter's stats screen is still open.
            yield from close_menus()
            self._soft_reset_marker().unlink(missing_ok=True)
        else:
            yield from self._receive_starter()

        # 'Give a nickname?' (NO) and Prof. Elm's directions.
        yield from play_through_script()
        yield from self._save()

    def _receive_starter(self) -> Generator[None, None, bool]:
        """
        Talks to the Poké Ball and takes the starter.

        :return: Whether to keep it (it is shiny, matches a custom catch filter, or `shiny_starter`
                 is off.) If not, the game is reset.
        """
        party_count = get_party_count()
        frame = 0
        while get_party_count() <= party_count:
            frame += 1
            if frame > MAX_FRAMES_UNTIL_STARTER:
                context.emulator.reset_held_buttons()
                raise BotModeError("Talking to the Poké Ball did not give the starter.")
            # A shows the Pokémon, answers YES to 'You'll take it?' and confirms the texts. The
            # starter is in the party before the game asks for a nickname.
            mash_button("A", frame)
            yield
        context.emulator.reset_held_buttons()

        starter = yield from read_gift_pokemon_when_complete(in_box=False)
        if starter is None:
            raise BotModeError("Could not read the starter's data.")
        if context.config.new_game.shiny_starter:
            # The starter only shows whether it is shiny on its stats screen, so look there (like a
            # player would) before deciding to reset.
            yield from check_gift_on_stats_screen(get_party_count() - 1, starter.is_shiny)
        encounter = EncounterInfo.create(starter, EncounterType.Gift)
        handle_encounter(
            encounter, disable_auto_catch=True, do_not_log_battle_action=True, do_not_switch_to_manual=True
        )
        if encounter.is_of_interest:
            reason = "shiny" if starter.is_shiny else f"custom catch filter: {encounter.catch_filters_result}"
            console.print(f"[bold yellow]Keeping this {starter.species.name} ({reason}).[/]")
            return True
        return not context.config.new_game.shiny_starter

    def _get_egg(self) -> Generator:
        console.print("[cyan]Walking to Mr. Pokémon's house for the Mystery Egg.[/]")
        # The egg (and the Pokédex from Prof. Oak) are handed over when the player comes in.
        yield from self._walk_to_map(MR_POKEMONS_HOUSE, "Mr. Pokémon's house")

    def _train(self) -> Generator:
        spot_map, spot = find_grass_spot(ROUTE_30, CATCHING_ROUTES["Route 30"][1], self._avoid_tiles())
        yield from self._train_at(spot_map, spot, context.config.new_game.starter_level)

    def _train_for_tour(self, target_level: int) -> Generator:
        """Trains on the way: next to Cherrygrove City or next to Violet City, whichever is closer."""
        spots = [find_grass_spot(*CATCHING_ROUTES["Route 30"]), find_grass_spot(ROUTE_36, current_node())]
        distances = {
            spot: path_length_to(lambda node, spot=spot: (node.map, node.coordinates) == spot) for spot in spots
        }
        reachable = [spot for spot in spots if distances[spot] is not None]
        if len(reachable) == 0:
            raise BotModeError("Could not find a way to any grass to train the starter in.")
        yield from self._train_at(*min(reachable, key=distances.get), target_level)

    def _train_at(self, spot_map: MapKey, spot: tuple[int, int], target_level: int) -> Generator:
        avoid_tiles = self._avoid_tiles()
        directions = grass_directions(spot_map, spot)
        spot_name = f"the grass on {get_gb_map(spot_map).name}"
        console.print(f"[cyan]Training the starter to level {target_level} in {spot_name} {spot}.[/]")

        def should_stop() -> bool:
            lead = get_lead()
            return self._needs_healing or lead is None or lead.level >= target_level

        self._training = True
        try:
            while get_lead() is not None and get_lead().level < target_level:
                if self._needs_healing or lead_is_too_weak_to_fight():
                    yield from heal_in_pokemon_center(avoid_tiles=avoid_tiles, while_interrupted=play_through_script)
                    self._needs_healing = False
                yield from self._walk_to(spot_map, {spot}, spot_name)
                yield from self._walk_in_grass(directions, should_stop)
        finally:
            self._training = False
        console.print(f"[cyan]The starter has reached level {get_lead().level}.[/]")

    def _heal_before_rival(self) -> Generator:
        console.print("[cyan]Healing before the rival battle.[/]")
        # The Pokémon Center is on this side of the rival (who waits on the way to Route 29.)
        yield from heal_in_pokemon_center(avoid_tiles=set(RIVAL_TRIGGERS), while_interrupted=play_through_script)

    def _return_egg(self) -> Generator:
        if get_scene("wElmsLabSceneID") == SCENE_ELMSLAB_MEET_OFFICER:
            # The rival battle (in Cherrygrove City) and the officer, who asks for the rival's name,
            # are on the way.
            console.print("[cyan]Walking back to Prof. Elm's lab.[/]")
            yield from self._walk_to(ELMS_LAB, OFFICER_TRIGGERS, "Prof. Elm's lab")
            return
        console.print("[cyan]Bringing the Mystery Egg to Prof. Elm.[/]")
        yield from self._talk_to(ELMS_LAB, ELM, "Prof. Elm")

    def _get_poke_balls(self) -> Generator:
        # Elm's aide hands them over when the player walks towards the exit.
        yield from self._walk_to(ELMS_LAB, AIDE_TRIGGERS, "the lab's exit")

    def _go_catching(self) -> Generator:
        route_name = context.config.new_game.catching_route
        route, reference = CATCHING_ROUTES[route_name]
        spot_map, spot = find_grass_spot(route, reference)
        console.print(f"[cyan]Walking to the grass on {route_name} {spot}.[/]")
        # On Route 29, the catching tutorial is declined on the way (see `answer_for_question()`.)
        yield from self._walk_to(spot_map, {spot}, f"the grass on {route_name}")
        yield from self._save()

        (context.profile.path / STORY_MARKER).unlink(missing_ok=True)
        self._soft_reset_marker().unlink(missing_ok=True)
        if context.config.new_game.trainers_before_hunt != "none":
            turn_on_rematch_round()
        then = context.config.new_game.then
        console.print(f"[bold cyan]The game is ready for catching Pokémon. Switching to {then} mode.[/]")
        context.message = f"Start the Game: done, ready to catch Pokémon on {route_name}."
        if then == "Manual":
            context.set_manual_mode()
        else:
            context.bot_mode = then

    def _save(self) -> Generator[None, None, str]:
        """Saves the game. A wild battle can get in the way (in the grass), so it tries again after that."""
        for _ in range(SAVE_ATTEMPTS):
            yield from play_through_script()
            if (yield from save_game()):
                return self._remember_progress()
        raise BotModeError("Could not save the game.")

    @staticmethod
    def _soft_reset_marker() -> Path:
        return context.profile.path / SOFT_RESET_MARKER
