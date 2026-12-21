"""
Pokémon Crystal's phone rematch trainers and fly destinations.

The tables are made by `utility/generate_crystal_rematch_trainers.py` from the pret/pokecrystal
disassembly; see there for where each value comes from. The gifts (`gift_bit`, `gift_name`) and
`keep_in_phone` are added by hand (`data/events/engine_flags.asm`, `wDailyPhoneItemFlags`). `docs/rematch-round-plan.md` explains
how the game decides when a trainer is ready for a rematch.
"""

from dataclasses import dataclass
from typing import Literal

from modules.map_gb import Coordinates, MapKey
from modules.memory import get_event_flag, read_symbol

# `VAR_WEEKDAY` (`wCurDay` modulo 7) counts from Sunday.
WEEKDAY_NAMES = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")

# Phone IDs that the bot never deletes (besides the trainers marked `keep_in_phone`): Mom and Elm
# cannot be deleted at all, and Bill, Buena and the gift-only callers are not the bot's business.
PHONE_MOM = 1
PHONE_ELM = 4


@dataclass(frozen=True)
class RematchTrainer:
    name: str
    # `PHONE_*` in `constants/phone_constants.asm`, as stored in `wPhoneList`.
    phone_id: int
    # Bit in `wDailyRematchFlags` (`ENGINE_*_READY_FOR_REMATCH`), and also in
    # `wDailyPhoneTimeOfDayFlags` (set once the trainer has been called in their weekly slot.)
    rematch_bit: int
    map_key: MapKey
    # The trainer's `object_event` position.
    position: Coordinates
    # Calling the trainer on this weekday (0 = Sunday) at this time of day sets up a rematch.
    call_weekday: int
    call_time: Literal["morning", "day", "night"]
    # Event flag that is set once the trainer has been beaten (they only give their number then.)
    beaten_flag: str
    # WRAM symbol that counts the won rematches (it decides which team the trainer uses.)
    fight_count_symbol: str
    # The event or engine flag that unlocks each rematch team after the first one.
    gates: tuple[str, ...]
    # Prize money for each team (4 × class base reward × level of the last Pokémon.)
    payouts: tuple[int, ...]
    # Bit in `wDailyPhoneItemFlags` for a gift that the trainer hands over when talked to.
    gift_bit: int | None = None
    gift_name: str | None = None
    # Never deleted from the phone to make room for another trainer.
    keep_in_phone: bool = False

    @property
    def short_name(self) -> str:
        return self.name.split()[-1]


REMATCH_TRAINERS: tuple[RematchTrainer, ...] = (
    RematchTrainer(
        "Schoolboy Jack",
        5,
        0,
        (3, 15),
        (27, 23),
        1,
        "morning",
        "EVENT_BEAT_SCHOOLBOY_JACK",
        "wJackFightCount",
        gates=(
            "ENGINE_FLYPOINT_OLIVINE",
            "EVENT_CLEARED_RADIO_TOWER",
            "EVENT_BEAT_ELITE_FOUR",
            "EVENT_RESTORED_POWER_TO_KANTO",
        ),
        payouts=(480, 544, 992, 1056, 1184),
    ),  # NationalPark
    RematchTrainer(
        "Sailor Huey",
        7,
        1,
        (3, 43),
        (9, 3),
        3,
        "night",
        "EVENT_BEAT_SAILOR_HUEY",
        "wHueyFightCount",
        gates=("EVENT_CLEARED_RADIO_TOWER", "EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(720, 1120, 1360, 1520),
    ),  # OlivineLighthouse2F
    RematchTrainer(
        "Cooltrainer Gaven",
        11,
        2,
        (24, 1),
        (9, 38),
        4,
        "morning",
        "EVENT_BEAT_COOLTRAINERM_GAVEN",
        "wGavenFightCount",
        gates=("EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(1536, 1680, 1872),
    ),  # Route26
    RematchTrainer(
        "Cooltrainer Beth",
        12,
        3,
        (24, 1),
        (5, 8),
        5,
        "day",
        "EVENT_BEAT_COOLTRAINERF_BETH",
        "wBethFightCount",
        gates=("EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(1728, 1872, 2064),
    ),  # Route26
    RematchTrainer(
        "Bird Keeper Jose",
        13,
        4,
        (24, 2),
        (58, 13),
        6,
        "night",
        "EVENT_BEAT_BIRD_KEEPER_JOSE2",
        "wJoseFightCount",
        gates=("EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(816, 864, 960),
        gift_bit=1,
        gift_name="Star Piece",
    ),  # Route27
    RematchTrainer(
        "Cooltrainer Reena",
        14,
        5,
        (24, 2),
        (72, 10),
        0,
        "morning",
        "EVENT_BEAT_COOLTRAINERF_REENA",
        "wReenaFightCount",
        gates=("EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(1488, 1632, 1824),
    ),  # Route27
    RematchTrainer(
        "Youngster Joey",
        15,
        6,
        (26, 1),
        (2, 28),
        1,
        "day",
        "EVENT_BEAT_YOUNGSTER_JOEY",
        "wJoeyFightCount",
        gates=(
            "ENGINE_FLYPOINT_GOLDENROD",
            "ENGINE_FLYPOINT_OLIVINE",
            "EVENT_CLEARED_RADIO_TOWER",
            "EVENT_BEAT_ELITE_FOUR",
        ),
        payouts=(64, 240, 336, 480, 592),
    ),  # Route30
    RematchTrainer(
        "Bug Catcher Wade",
        16,
        7,
        (26, 2),
        (21, 13),
        2,
        "night",
        "EVENT_BEAT_BUG_CATCHER_WADE",
        "wWadeFightCount",
        gates=(
            "ENGINE_FLYPOINT_GOLDENROD",
            "ENGINE_FLYPOINT_MAHOGANY",
            "EVENT_CLEARED_RADIO_TOWER",
            "EVENT_BEAT_ELITE_FOUR",
        ),
        payouts=(32, 144, 224, 384, 544),
        gift_bit=2,
        gift_name="Berry",
    ),  # Route31
    RematchTrainer(
        "Fisher Ralph",
        17,
        8,
        (10, 1),
        (12, 56),
        3,
        "morning",
        "EVENT_BEAT_FISHER_RALPH",
        "wRalphFightCount",
        gates=(
            "ENGINE_FLYPOINT_ECRUTEAK",
            "ENGINE_FLYPOINT_LAKE_OF_RAGE",
            "EVENT_BEAT_ELITE_FOUR",
            "EVENT_RESTORED_POWER_TO_KANTO",
        ),
        payouts=(400, 680, 760, 1280, 1560),
    ),  # Route32
    RematchTrainer(
        "Picnicker Liz",
        18,
        9,
        (10, 1),
        (10, 30),
        4,
        "day",
        "EVENT_BEAT_PICNICKER_LIZ",
        "wLizFightCount",
        gates=(
            "ENGINE_FLYPOINT_ECRUTEAK",
            "EVENT_CLEARED_ROCKET_HIDEOUT",
            "EVENT_CLEARED_RADIO_TOWER",
            "EVENT_BEAT_ELITE_FOUR",
        ),
        payouts=(180, 300, 420, 520, 640),
    ),  # Route32
    RematchTrainer(
        "Hiker Anthony",
        19,
        10,
        (8, 6),
        (6, 13),
        5,
        "night",
        "EVENT_BEAT_HIKER_ANTHONY",
        "wAnthonyFightCount",
        gates=(
            "ENGINE_FLYPOINT_OLIVINE",
            "EVENT_CLEARED_RADIO_TOWER",
            "EVENT_BEAT_ELITE_FOUR",
            "EVENT_RESTORED_POWER_TO_KANTO",
        ),
        payouts=(352, 576, 928, 1024, 1088),
    ),  # Route33
    RematchTrainer(
        "Camper Todd",
        20,
        11,
        (11, 1),
        (13, 7),
        6,
        "morning",
        "EVENT_BEAT_CAMPER_TODD",
        "wToddFightCount",
        gates=(
            "ENGINE_FLYPOINT_CIANWOOD",
            "ENGINE_FLYPOINT_BLACKTHORN",
            "EVENT_BEAT_ELITE_FOUR",
            "EVENT_RESTORED_POWER_TO_KANTO",
        ),
        payouts=(280, 460, 520, 640, 680),
    ),  # Route34
    RematchTrainer(
        "Picnicker Gina",
        21,
        12,
        (11, 1),
        (10, 26),
        0,
        "day",
        "EVENT_BEAT_PICNICKER_GINA",
        "wGinaFightCount",
        gates=(
            "ENGINE_FLYPOINT_MAHOGANY",
            "EVENT_CLEARED_RADIO_TOWER",
            "EVENT_BEAT_ELITE_FOUR",
            "EVENT_RESTORED_POWER_TO_KANTO",
        ),
        payouts=(240, 340, 580, 640, 760),
        gift_bit=3,
        gift_name="Leaf Stone",
        keep_in_phone=True,
    ),  # Route34
    RematchTrainer(
        "Bug Catcher Arnie",
        23,
        13,
        (10, 2),
        (16, 7),
        2,
        "morning",
        "EVENT_BEAT_BUG_CATCHER_ARNIE",
        "wArnieFightCount",
        gates=(
            "ENGINE_FLYPOINT_LAKE_OF_RAGE",
            "ENGINE_FLYPOINT_BLACKTHORN",
            "EVENT_BEAT_ELITE_FOUR",
            "EVENT_RESTORED_POWER_TO_KANTO",
        ),
        payouts=(240, 304, 448, 576, 640),
    ),  # Route35
    RematchTrainer(
        "Schoolboy Alan",
        24,
        14,
        (10, 3),
        (31, 14),
        3,
        "day",
        "EVENT_BEAT_SCHOOLBOY_ALAN",
        "wAlanFightCount",
        gates=(
            "ENGINE_FLYPOINT_OLIVINE",
            "ENGINE_FLYPOINT_BLACKTHORN",
            "EVENT_BEAT_ELITE_FOUR",
            "EVENT_RESTORED_POWER_TO_KANTO",
        ),
        payouts=(512, 544, 800, 960, 1120),
        gift_bit=4,
        gift_name="Fire Stone",
        keep_in_phone=True,
    ),  # Route36
    RematchTrainer(
        "Lass Dana",
        26,
        15,
        (1, 12),
        (15, 3),
        4,
        "night",
        "EVENT_BEAT_LASS_DANA",
        "wDanaFightCount",
        gates=(
            "ENGINE_FLYPOINT_CIANWOOD",
            "EVENT_CLEARED_RADIO_TOWER",
            "EVENT_BEAT_ELITE_FOUR",
            "EVENT_RESTORED_POWER_TO_KANTO",
        ),
        payouts=(432, 504, 696, 768, 864),
        gift_bit=5,
        gift_name="Thunderstone",
        keep_in_phone=True,
    ),  # Route38
    RematchTrainer(
        "Schoolboy Chad",
        27,
        16,
        (1, 12),
        (4, 1),
        5,
        "morning",
        "EVENT_BEAT_SCHOOLBOY_CHAD",
        "wChadFightCount",
        gates=(
            "ENGINE_FLYPOINT_MAHOGANY",
            "EVENT_CLEARED_RADIO_TOWER",
            "EVENT_BEAT_ELITE_FOUR",
            "EVENT_RESTORED_POWER_TO_KANTO",
        ),
        payouts=(608, 608, 992, 1088, 1216),
    ),  # Route38
    RematchTrainer(
        "Fisher Tully",
        29,
        17,
        (2, 5),
        (40, 10),
        0,
        "night",
        "EVENT_BEAT_FISHER_TULLY",
        "wTullyFightCount",
        gates=("EVENT_CLEARED_ROCKET_HIDEOUT", "EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(720, 920, 1280, 1480),
        gift_bit=7,
        gift_name="Water Stone",
        keep_in_phone=True,
    ),  # Route42
    RematchTrainer(
        "Pokemaniac Brent",
        30,
        18,
        (9, 5),
        (13, 20),
        1,
        "morning",
        "EVENT_BEAT_POKEMANIAC_BRENT",
        "wBrentFightCount",
        gates=("EVENT_CLEARED_ROCKET_HIDEOUT", "EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(1140, 1500, 2160, 2460),
    ),  # Route43
    RematchTrainer(
        "Picnicker Tiffany",
        31,
        19,
        (9, 5),
        (9, 25),
        2,
        "day",
        "EVENT_BEAT_PICNICKER_TIFFANY",
        "wTiffanyFightCount",
        gates=("EVENT_CLEARED_RADIO_TOWER", "EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(400, 620, 740, 860),
        gift_bit=8,
        gift_name="Pink Bow",
    ),  # Route43
    RematchTrainer(
        "Bird Keeper Vance",
        32,
        20,
        (2, 6),
        (51, 5),
        3,
        "night",
        "EVENT_BEAT_BIRD_KEEPER_VANCE",
        "wVanceFightCount",
        gates=("EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(600, 768, 912),
    ),  # Route44
    RematchTrainer(
        "Fisher Wilton",
        33,
        21,
        (2, 6),
        (35, 3),
        4,
        "morning",
        "EVENT_BEAT_FISHER_WILTON",
        "wWiltonFightCount",
        gates=("EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(1000, 1280, 1520),
        gift_bit=9,
        gift_name="item",
    ),  # Route44
    RematchTrainer(
        "Hiker Parry",
        35,
        22,
        (5, 8),
        (5, 28),
        5,
        "day",
        "EVENT_BEAT_HIKER_PARRY",
        "wParryFightCount",
        gates=("EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(928, 1056, 1216),
    ),  # Route45
    RematchTrainer(
        "Picnicker Erin",
        36,
        23,
        (5, 9),
        (2, 13),
        6,
        "night",
        "EVENT_BEAT_PICNICKER_ERIN",
        "wErinFightCount",
        gates=("EVENT_BEAT_ELITE_FOUR", "EVENT_RESTORED_POWER_TO_KANTO"),
        payouts=(320, 640, 720),
    ),  # Route46
)

TRAINERS_BY_PHONE_ID = {trainer.phone_id: trainer for trainer in REMATCH_TRAINERS}


@dataclass(frozen=True)
class Flypoint:
    # Index in pokecrystal's `Flypoints` (`FLY_*`), which is what the fly map's cursor counts.
    index: int
    name: str
    # Bit in `wVisitedSpawns` (`SPAWN_*`.)
    spawn: int
    map_key: MapKey
    # Where the player lands.
    coordinates: Coordinates

    @property
    def is_kanto(self) -> bool:
        return self.index >= KANTO_FLYPOINT


KANTO_FLYPOINT = 12

FLYPOINTS = (
    Flypoint(0, "New Bark Town", 14, (24, 4), (13, 6)),
    Flypoint(1, "Cherrygrove City", 15, (26, 3), (29, 4)),
    Flypoint(2, "Violet City", 16, (10, 5), (31, 26)),
    Flypoint(3, "Azalea Town", 18, (8, 7), (15, 10)),
    Flypoint(4, "Goldenrod City", 20, (11, 2), (15, 28)),
    Flypoint(5, "Ecruteak City", 22, (4, 9), (23, 28)),
    Flypoint(6, "Olivine City", 21, (1, 14), (13, 22)),
    Flypoint(7, "Cianwood City", 19, (22, 3), (23, 44)),
    Flypoint(8, "Mahogany Town", 23, (2, 7), (15, 14)),
    Flypoint(9, "Lake Of Rage", 24, (9, 6), (21, 29)),
    Flypoint(10, "Blackthorn City", 25, (5, 10), (21, 30)),
    Flypoint(11, "Silver Cave", 26, (19, 2), (23, 20)),
    Flypoint(12, "Pallet Town", 2, (13, 2), (5, 6)),
    Flypoint(13, "Viridian City", 3, (23, 3), (23, 26)),
    Flypoint(14, "Pewter City", 4, (14, 2), (13, 26)),
    Flypoint(15, "Cerulean City", 5, (7, 17), (19, 22)),
    Flypoint(16, "Vermilion City", 7, (12, 3), (9, 6)),
    Flypoint(17, "Rock Tunnel", 6, (7, 14), (11, 2)),
    Flypoint(18, "Lavender Town", 8, (18, 4), (5, 6)),
    Flypoint(19, "Celadon City", 10, (21, 4), (29, 10)),
    Flypoint(20, "Saffron City", 9, (25, 2), (9, 30)),
    Flypoint(21, "Fuchsia City", 11, (17, 5), (19, 28)),
    Flypoint(22, "Cinnabar Island", 12, (6, 8), (11, 12)),
    Flypoint(23, "Indigo Plateau", 13, (16, 1), (9, 6)),
)


# Engine flags that the rematch gates use: the fly points (`ENGINE_FLYPOINT_*` are the bits of
# `wVisitedSpawns`.)
_FLYPOINT_FLAGS = {
    "ENGINE_FLYPOINT_" + flypoint.name.upper().replace(" ", "_"): flypoint.spawn for flypoint in FLYPOINTS
}


def flag_is_set(flags: bytes, bit: int) -> bool:
    return bool(flags[bit // 8] & (1 << (bit % 8)))


def has_visited_spawn(spawn: int) -> bool:
    return flag_is_set(read_symbol("wVisitedSpawns", size=4), spawn)


def gate_is_open(gate: str) -> bool:
    if gate in _FLYPOINT_FLAGS:
        return has_visited_spawn(_FLYPOINT_FLAGS[gate])
    return get_event_flag(gate)


def rematch_team(trainer: RematchTrainer, fight_count: int | None = None) -> int:
    """
    :return: The team (0 = the first rematch team) that the trainer would use in the next rematch.
             Like the map scripts, this starts at the fight count and falls back to lower teams
             whose gate is not open yet.
    """
    if fight_count is None:
        fight_count = read_symbol(trainer.fight_count_symbol, size=1)[0]
    for team in range(min(fight_count, len(trainer.gates)), 0, -1):
        if gate_is_open(trainer.gates[team - 1]):
            return team
    return 0


def rematch_payout(trainer: RematchTrainer) -> int:
    return trainer.payouts[rematch_team(trainer)]
