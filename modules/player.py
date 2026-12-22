from dataclasses import dataclass
from typing import Literal

from modules.context import context
from modules.game import decode_string
from modules.map_gb import Coordinates, MapKey
from modules.map_gen2 import Gen2MapLocation
from modules.memory import decrypt16, decrypt32, game_has_started, read_symbol, unpack_uint16, unpack_uint32
from modules.pokemon import Item, get_item_by_index

MovementType = Literal["walking", "cycling", "surfing", "unknown"]
_GEN1_MOVEMENT: dict[int, MovementType] = {0: "walking", 1: "cycling", 2: "surfing"}
# Gen 2 uses a separate state for surfing on Pikachu.
_GEN2_MOVEMENT: dict[int, MovementType] = {0: "walking", 1: "cycling", 4: "surfing", 8: "surfing"}


@dataclass(frozen=True)
class PlayerAvatar:
    """One immutable frame of Game Boy map and movement data, safe to share across threads."""

    map_location: Gen2MapLocation
    local_coordinates: Coordinates
    facing_direction: str
    movement_type: MovementType
    is_moving: bool

    @property
    def map_group_and_number(self) -> MapKey:
        return self.map_location.value

    @property
    def is_on_bike(self) -> bool:
        return self.movement_type == "cycling"

    @property
    def is_in_water(self) -> bool:
        return self.movement_type == "surfing"

    def to_dict(self) -> dict:
        return {
            "map_group_and_number": self.map_group_and_number,
            "map_name": self.map_location.name,
            "local_coordinates": self.local_coordinates,
            "facing": self.facing_direction,
            "movement_type": self.movement_type,
            "is_moving": self.is_moving,
            "on_bike": self.is_on_bike,
            "flags": {"OnFoot": self.movement_type == "walking", "Surfing": self.is_in_water},
        }


class Player:
    def __init__(self, save_block_1: bytes, save_block_2: bytes, encryption_key: int | None = None):
        self._save_block_1 = save_block_1
        self._save_block_2 = save_block_2
        self._encryption_key = encryption_key

    def __eq__(self, other):
        if isinstance(other, Player):
            return other._save_block_1 == self._save_block_1 and other._save_block_2 == self._save_block_2
        else:
            return NotImplemented

    def __ne__(self, other):
        if isinstance(other, Player):
            return other._save_block_1 != self._save_block_1 or other._save_block_2 != self._save_block_2
        else:
            return NotImplemented

    @property
    def name(self) -> str:
        return decode_string(self._save_block_2[:8])

    @property
    def gender(self) -> Literal["male", "female"]:
        return "male" if self._save_block_2[8] == 0 else "female"

    @property
    def trainer_id(self) -> int:
        return unpack_uint16(self._save_block_2[0x0A:0x0C])

    @property
    def secret_id(self) -> int:
        return unpack_uint16(self._save_block_2[0x0C:0x0E])

    @property
    def money(self) -> int:
        return decrypt32(unpack_uint32(self._save_block_1[:4]), self._encryption_key)

    @property
    def coins(self) -> int:
        return decrypt16(unpack_uint16(self._save_block_1[4:6]), self._encryption_key)

    @property
    def registered_item(self) -> Item | None:
        item_index = unpack_uint16(self._save_block_1[6:8])
        if item_index == 0 or item_index > 376:
            return None
        else:
            return get_item_by_index(item_index)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "gender": self.gender,
            "trainer_id": self.trainer_id,
            "secret_id": self.secret_id,
            "money": self.money,
            "coins": self.coins,
            "registered_item": self.registered_item.name if self.registered_item is not None else None,
        }


def get_player() -> Player:
    if context.state_cache.player.age_in_frames == 0:
        return context.state_cache.player.value

    # Not ported to Gen 1/2 yet (the Gen 3 save block reader has been removed.)
    return None


def get_player_avatar() -> PlayerAvatar | None:
    from modules.modes.gen2._navigation import get_facing_direction

    if context.state_cache.player_avatar.age_in_frames == 0:
        return context.state_cache.player_avatar.value

    avatar = None
    if game_has_started():
        if context.rom.is_gen1:
            from modules import map_gen1 as maps

            movement = _GEN1_MOVEMENT.get(read_symbol("wWalkBikeSurfState", size=1)[0], "unknown")
            moving = read_symbol("wWalkCounter", size=1)[0] != 0
        else:
            from modules import map_gen2 as maps

            movement = _GEN2_MOVEMENT.get(read_symbol("wPlayerState", size=1)[0], "unknown")
            # Turning in place sets a step timer too, but leaves wPlayerWalking at STANDING.
            moving = (
                read_symbol("wPlayerWalking", size=1)[0] != 0xFF and read_symbol("wPlayerStepDuration", size=1)[0] > 0
            )
        avatar = PlayerAvatar(
            maps.get_current_map(), maps.get_player_coordinates(), get_facing_direction().name, movement, moving
        )

    context.state_cache.player_avatar = avatar
    return avatar


def player_avatar_is_controllable() -> bool:
    from modules.modes.gen2._navigation import player_can_move

    return player_can_move()


def player_avatar_is_standing_still() -> bool:
    avatar = get_player_avatar()
    return avatar is not None and not avatar.is_moving and player_avatar_is_controllable()


def get_player_location() -> tuple[Gen2MapLocation, Coordinates]:
    avatar = get_player_avatar()
    if avatar is None:
        raise RuntimeError("The player avatar is not active.")
    return avatar.map_location, avatar.local_coordinates


def player_is_at(map: MapKey | Gen2MapLocation, coordinates: Coordinates) -> bool:
    avatar = get_player_avatar()
    key = map.value if isinstance(map, Gen2MapLocation) else map
    return avatar is not None and avatar.map_group_and_number == key and avatar.local_coordinates == coordinates
