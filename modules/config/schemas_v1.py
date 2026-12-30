"""Contains default schemas for configuration files."""

from __future__ import annotations

from typing import Any, Literal

from confz import BaseConfig
from pydantic import BeforeValidator, ConfigDict, Field, field_validator, model_validator
from pydantic.types import Annotated, ClassVar, NonNegativeInt, PositiveInt


class Battle(BaseConfig):
    """Schema for the catch_block configuration."""

    filename: ClassVar = "battle.yml"
    auto_catch: bool = True
    encounter_method: Literal["spin", "sweet_scent", "fastest"] = "spin"
    weaken_before_catching: bool = True
    switch_to_weaken: bool = False
    save_after_catching: bool = False
    switch_box_before_resets: bool = False
    hp_threshold: Annotated[float, Field(ge=0, le=100)] = 20
    lead_cannot_battle_action: Literal["stop", "flee", "rotate"] = "flee"
    faint_action: Literal["stop", "flee", "rotate"] = "flee"
    new_move: Literal["stop", "cancel", "learn_best"] = "stop"
    stop_evolution: bool = True
    trainer_battles: Literal["stop", "fight"] = "stop"
    trainer_healing_items: Literal["always", "except_rematches", "never"] = "except_rematches"
    training_strategy: Literal["lead", "lowest_level"] = "lead"
    switch_strategy: Literal["first_available", "lowest_level"] = "first_available"
    banned_moves: list[str] = [
        "None",
        # 2-turn
        "Bounce",
        "Dig",
        "Dive",
        "Fly",
        "Sky Attack",
        "Razor Wind",
        "Doom Desire",
        "Solar Beam",
        "Skull Bash",
        # Inconsistent
        "Fake Out",
        "False Swipe",
        "Nature Power",
        "Present",
        "Destiny Bond",
        "Wrap",
        "Snore",
        "Spit Up",
        "Bide",
        "Bind",
        "Counter",
        "Future Sight",
        "Mirror Coat",
        "Grudge",
        "Snatch",
        "Spite",
        "Curse",
        "Endeavor",
        "Revenge",
        "Assist",
        "Focus Punch",
        "Eruption",
        "Flail",
        "Dream Eater",
        # Ends battle
        "Roar",
        "Whirlwind",
        "Selfdestruct",
        "Perish Song",
        "Explosion",
        "Memento",
    ]
    avoided_pokemon: list[str] = []
    targeted_pokemon: list[str] = []


class CatchBlock(BaseConfig):
    """Schema for the catch_block configuration."""

    filename: ClassVar = "catch_block.yml"
    block_list: list[str] = ["MissingNo"]


class Cheats(BaseConfig):
    """Schema for the cheat configuration."""

    filename: ClassVar = "cheats.yml"
    random_soft_reset_rng: bool = False


class Clock(BaseConfig):
    """Schema for the clock configuration."""

    filename: ClassVar = "clock.yml"
    gen2_time_of_day: Literal["real", "morning", "day", "night"] = "real"


class Breeding(BaseConfig):
    filename: ClassVar = "breeding.yml"
    method: Literal["check_at_drop_off", "hatch_all"] = "check_at_drop_off"
    second_parent: Annotated[int, Field(ge=1, le=6)] = 1


class Safari(BaseConfig):
    filename: ClassVar = "safari.yml"
    area: Literal["center", "east", "north", "west"] = "center"
    keep_money: Annotated[int, Field(ge=0, le=999999)] = 5000
    minimum_balls: Annotated[int, Field(ge=1, le=30)] = 10


class BugContest(BaseConfig):
    filename: ClassVar = "bug_contest.yml"
    freeze_clock: bool = False
    strategy: Literal["shiny", "prize"] = "shiny"


class MoneyMaker(BaseConfig):
    """Limits for one Crystal Money Maker session."""

    filename: ClassVar = "money_maker.yml"
    target_money: Annotated[int, Field(ge=0, le=999999)] = 0
    max_runs: NonNegativeInt = 0
    heal_below_percent: Annotated[int, Field(ge=0, le=100)] = 50
    healing_items: Annotated[int, Field(ge=0, le=99)] = 10
    revives: Annotated[int, Field(ge=0, le=99)] = 5
    keep_money: Annotated[int, Field(ge=0, le=999999)] = 20000
    max_losses_in_a_row: NonNegativeInt = 3


class Rematch(BaseConfig):
    """Schema for the rematch round (Crystal): phone rematches, berries and buying Poké Balls while hunting."""

    filename: ClassVar = "rematch.yml"
    enable: bool = False
    # Leave the hunt to buy Poké Balls when fewer than this are left.
    poke_balls_minimum: Annotated[int, Field(ge=0, le=99)] = 10
    # On every round, buy Poké Balls up to this many (as far as the money goes.)
    poke_balls_target: Annotated[int, Field(ge=1, le=99)] = 50
    # Trainers and trees further away than this many steps (flying counts as 30) are left alone.
    max_walk_steps: Annotated[int, Field(ge=10, le=2000)] = 150
    # At even intervals, the last one at 23:45: 4 means 5:45, 11:45, 17:45 and 23:45.
    rounds_per_day: Annotated[int, Field(ge=1, le=12)] = 4
    pick_berries: bool = True
    # Spin catches a Pidgey and trains it up to the level of the strongest Pokémon in the party, or to
    # `pidgey_level` if that is lower.
    catch_pidgey: bool = True
    pidgey_level: Annotated[int, Field(ge=2, le=100)] = 100

    @model_validator(mode="after")
    def check_ball_numbers(self) -> "Rematch":
        if self.poke_balls_minimum > self.poke_balls_target:
            raise ValueError("`poke_balls_minimum` cannot be more than `poke_balls_target`.")
        return self


# Characters that Crystal's naming screen can type (`NameInputUpper` and `NameInputLower` in
# pokecrystal's `data/text/name_input_chars.asm`), and the longest name it accepts.
NAME_PATTERN = r"^[A-Za-z\-?!/.,×():;\[\] ]+$"
NAME_MAX_LENGTH = 7


def reject_boolean(value: Any) -> Any:
    """YAML reads `false`, `off` and `no` as a boolean, which Pydantic would take for the number 0 (or 1.)"""
    if isinstance(value, bool):
        raise ValueError("This has to be a number. To turn it off, leave it empty.")
    return value


class NewGame(BaseConfig):
    """Schema for the 'Start the Game' bot mode's settings."""

    filename: ClassVar = "new_game.yml"
    player_name: Annotated[str, Field(min_length=1, max_length=NAME_MAX_LENGTH, pattern=NAME_PATTERN)] = "GOLD"
    rival_name: Annotated[str, Field(min_length=1, max_length=NAME_MAX_LENGTH, pattern=NAME_PATTERN)] = "SILVER"
    player_gender: Literal["boy", "girl"] = "boy"
    daylight_saving_time: bool = False
    trainer_id: Annotated[int, Field(ge=0, le=65535), BeforeValidator(reject_boolean)] | None = None
    starter: Literal["Cyndaquil", "Totodile", "Chikorita"] = "Cyndaquil"
    shiny_starter: bool = True
    starter_level: Annotated[int, Field(ge=5, le=100)] = 7
    trainers_before_hunt: Literal["none", "phone", "all"] = "phone"
    catching_route: Literal["Route 29", "Route 30"] = "Route 29"
    then: Literal["Spin", "Manual"] = "Spin"

    @model_validator(mode="after")
    def check_names(self) -> "NewGame":
        for field_name in ("player_name", "rival_name"):
            name = getattr(self, field_name)
            if name.strip() == "":
                raise ValueError(f"`{field_name}` cannot be only spaces.")
        return self


class Discord(BaseConfig):
    """Schema for the discord configuration."""

    filename: ClassVar = "discord.yml"
    rich_presence: bool = False
    delay: int = 0
    bot_id: str = "PokéBot Gen2"
    global_webhook_url: str = ""
    # On by default, because it only does something if there is a webhook.
    bot_stopped: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook(enable=True))
    shiny_pokemon_encounter: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook())
    blocked_shiny_encounter: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook())
    pokemon_encounter_milestones: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook(interval=10000))
    shiny_pokemon_encounter_milestones: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook(interval=5))
    total_encounter_milestones: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook(interval=25000))
    phase_summary: DiscordWebhook = Field(
        default_factory=lambda: DiscordWebhook(first_interval=8192, consequent_interval=5000)
    )
    anti_shiny_pokemon_encounter: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook())
    custom_filter_pokemon_encounter: DiscordWebhook = Field(default_factory=lambda: DiscordWebhook())

    def is_anything_enabled(self) -> bool:
        return (
            self.rich_presence
            or self.shiny_pokemon_encounter.enable
            or self.blocked_shiny_encounter.enable
            or self.pokemon_encounter_milestones.enable
            or self.shiny_pokemon_encounter_milestones.enable
            or self.total_encounter_milestones.enable
            or self.phase_summary.enable
            or self.anti_shiny_pokemon_encounter.enable
            or self.custom_filter_pokemon_encounter.enable
        )


class DiscordWebhook(BaseConfig):
    """Schema for the different webhooks sections contained in the Discord config."""

    # This allows `ping_id` to just be an integer, even though it is treated like a string later on.
    model_config = ConfigDict(coerce_numbers_to_str=True)

    enable: bool = False
    first_interval: PositiveInt | None = 0
    consequent_interval: PositiveInt | None = 0
    interval: PositiveInt = 0
    ping_mode: Literal["user", "role", None] = None
    ping_id: str | None = None
    webhook_url: str | None = None


class Keys(BaseConfig):
    """Schema for the key configuration."""

    filename: ClassVar = "keys.yml"
    # Old name -> new name, for settings that were renamed (older files still use the old name).
    renamed: ClassVar = {"gba": "gb"}
    gb: KeysGB = Field(default_factory=lambda: KeysGB())
    emulator: KeysEmulator = Field(default_factory=lambda: KeysEmulator())

    @model_validator(mode="before")
    @classmethod
    def rename_gba(cls, values):
        """Older `keys.yml` files call the `gb` section `gba` (and have the GBA's L and R, which are ignored)."""
        if isinstance(values, dict) and "gba" in values:
            values = dict(values)
            legacy = values.pop("gba")
            values.setdefault("gb", legacy)
        return values


class KeysEmulator(BaseConfig):
    """Schema for the emulator keys section in the Keys config."""

    zoom_in: str = "plus"
    zoom_out: str = "minus"
    toggle_manual: str = "Tab"
    toggle_video: str = "v"
    toggle_audio: str = "b"
    set_speed_1x: str = "1"
    set_speed_2x: str = "2"
    set_speed_3x: str = "3"
    set_speed_4x: str = "4"
    set_speed_8x: str = "5"
    set_speed_16x: str = "6"
    set_speed_32x: str = "7"
    set_speed_unthrottled: str = "0"
    reset: str = "Ctrl+R"
    reload_config: str = "Ctrl+C"
    exit: str = "Ctrl+Q"
    save_state: str = "Ctrl+S"
    load_state: str = "Ctrl+L"
    toggle_stepping_mode: str = "Ctrl+P"
    screenshot: str = "F12"


class KeysGB(BaseConfig):
    """Schema for the Game Boy's buttons in the Keys config."""

    Up: str = "Up"
    Down: str = "Down"
    Left: str = "Left"
    Right: str = "Right"
    A: str = "x"
    B: str = "z"
    Start: str = "Return"
    Select: str = "BackSpace"


class Logging(BaseConfig):
    """Schema for the logging configuration."""

    filename: ClassVar = "logging.yml"
    renamed: ClassVar = {"save_pk3": "save_pk2"}
    save_pk2: LoggingSavePK2 = Field(default_factory=lambda: LoggingSavePK2())
    create_save_state_for_shiny: bool = True
    log_encounters: bool = True
    log_encounters_to_console: bool = True
    desktop_notifications: bool = True
    shiny_gifs: bool = True
    shared_stats_database: str = ""

    @model_validator(mode="before")
    @classmethod
    def rename_save_pk3(cls, values):
        """Older `logging.yml` files call the `save_pk2` section `save_pk3`."""
        if isinstance(values, dict) and "save_pk3" in values:
            values = dict(values)
            legacy = values.pop("save_pk3")
            values.setdefault("save_pk2", legacy)
        return values


class LoggingSavePK2(BaseConfig):
    """Schema for the save_pk2 section in the Logging config.

    On Gen 2 games this creates .pk2 files, on Gen 1 games .pk1 files, on Gen 3 games .pk3 files.
    """

    shiny: bool = True
    custom: bool = True
    roamer: bool = True


class HTTP(BaseConfig):
    """Schema for the HTTP configuration."""

    filename: ClassVar = "http.yml"
    http_server: HTTPServer = Field(default_factory=lambda: HTTPServer())
    webrtc: WebRTC = Field(default_factory=lambda: WebRTC())
    live_view: LiveView = Field(default_factory=lambda: LiveView())


class OBS(BaseConfig):
    """Schema for the OBS configuration."""

    filename: ClassVar = "obs.yml"
    discord_delay: NonNegativeInt = 0
    discord_webhook_url: str | None = None
    replay_buffer: bool = False
    replay_buffer_delay: NonNegativeInt = 0
    screenshot: bool = False
    shiny_delay: NonNegativeInt = 0
    obs_websocket: OBSWebsocket = Field(default_factory=lambda: OBSWebsocket())


class Stream(BaseConfig):
    """Schema for the stream configuration (the bot streams the game itself through ffmpeg)."""

    filename: ClassVar = "stream.yml"
    enable: bool = False
    # "youtube", "twitch", an RTMP URL or a .flv file name. The keys are in `profiles/`, see stream_output.py.
    destinations: list[str] = ["youtube"]
    # The stream overlay around the game. Without it, the game sits on a colour or a picture.
    overlay: bool = True
    # The game's sound, also if the bot itself runs without (`--no-audio`). Otherwise a silent track.
    sound: bool = True
    fps: Annotated[int, Field(ge=1, le=60)] = 30
    resolution: Literal["720p", "1080p"] = "1080p"
    game_position: Literal["left", "center", "right"] = "left"
    background_color: Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")] = "#101418"
    # A picture under the game, scaled to the whole frame. Relative paths start in `profiles/`.
    background_image: str = ""
    video_bitrate: Annotated[int, Field(ge=500, le=20000)] = 4500
    encoder_preset: Literal["ultrafast", "superfast", "veryfast", "faster", "fast", "medium"] = "veryfast"

    @field_validator("destinations")
    @classmethod
    def check_destinations(cls, destinations: list[str]) -> list[str]:
        destinations = [destination.strip() for destination in destinations]
        if not destinations or len(set(destinations)) != len(destinations):
            raise ValueError("`destinations` needs at least one entry, and each only once.")
        for destination in destinations:
            is_url = destination.startswith(("rtmp://", "rtmps://"))
            if destination not in ("youtube", "twitch") and not is_url and not destination.endswith(".flv"):
                raise ValueError(
                    f"`{destination}` is not a destination. Use youtube, twitch, an rtmp:// or rtmps:// URL, "
                    "or a file name ending in .flv."
                )
        return destinations


class OBSWebsocket(BaseConfig):
    """Schema for the obs_websocket section in the OBS config."""

    host: str = "127.0.0.1"
    password: str = "password"
    port: Annotated[int, Field(gt=0, lt=65536)] = 4455


class HTTPServer(BaseConfig):
    """Schema for the http_server section in the HTTP config."""

    enable: bool = True
    ip: str = "127.0.0.1"
    port: Annotated[int, Field(gt=0, lt=65536)] = 8888
    # Host names (besides IP addresses, localhost and this machine's name) the server answers to.
    allowed_hosts: list[str] = []


class LiveView(BaseConfig):
    """Schema for the live_view section in the HTTP config (the dashboard's optional video feed)."""

    enable: bool = False
    fps: Annotated[float, Field(gt=0, le=30)] = 2


class WebRTC(BaseConfig):
    """Schema for the webrtc section in the HTTP config."""

    enabled: bool = False
    turn: WebRTCTurn | None = None


class WebRTCTurn(BaseConfig):
    """Schema for the webrtc.turn section in the HTTP config."""

    urls: list[str]
    secret: str

    @model_validator(mode="after")
    def check_turn_settings(self) -> "WebRTCTurn":
        if len(self.urls) == 0:
            raise ValueError("`urls` must contain at least one TURN server URL.")
        for url in self.urls:
            if not url.startswith(("turn:", "turns:")):
                raise ValueError(f"TURN server URL '{url}' must start with 'turn:' or 'turns:'.")
        return self


class ProfileMetadata(BaseConfig):
    """Schema for the metadata configuration file part of profiles."""

    filename: ClassVar = "metadata.yml"
    version: PositiveInt = 1
    rom: ProfileMetadataROM = Field(default_factory=lambda: ProfileMetadataROM())


class ProfileMetadataROM(BaseConfig):
    """Schema for the rom section of the metadata config."""

    file_name: str = ""
    game_code: str = ""
    revision: NonNegativeInt = 0
    language: Literal["E", "F", "D", "I", "J", "S"] = ""
