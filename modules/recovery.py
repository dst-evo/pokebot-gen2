"""
Carrying on after a crash without losing or repeating anything.

Every few minutes, while the player stands around in the overworld, the bot notes the position of the game (see
`modules/recovery_files.py`.) It also does so right before it throws the first ball at a Pokémon it wants to keep, and
right after that battle. After a crash, `choose_starting_position()` decides from those files, the save game and the
stats what the game can go on with. If they contradict each other, the bot keeps all of them, starts the game from its
own save and leaves the rest to the user.

A catch takes three steps that can't happen at once, as the game's files and the stats database are written separately:

1. The position after the battle is noted as `ended`, together with the outcome.
2. The stats database gets the outcome. If the bot dies before that, `Recovery.reconcile()` does it on the next start.
   The database refuses to count the same catch twice.
3. The note is marked as `recorded`, and the game is saved if `save_after_catching` asks for it.
"""

import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from modules.background_writer import BackgroundWriter
from modules.battery_save import SRAM_SIZE, battery_digest, saved_game_digest
from modules.console import console
from modules.durable_files import write_atomically
from modules.recovery_files import (
    COUNTED_CATCH_KEY,
    Generation,
    OpenEncounter,
    Position,
    RecoveryError,
    RecoveryFiles,
    digest,
    rom_identity,
)
from modules.save_backups import write_labelled_copy

if TYPE_CHECKING:
    from modules.battle_state import BattleOutcome
    from modules.encounter import EncounterInfo
    from modules.profiles import Profile
    from modules.stats import StatsDatabase

SECONDS_BETWEEN_CHECKPOINTS = 3 * 60
SECONDS_UNTIL_WARNING = 5 * 60
# How long a checkpoint that must not be skipped waits for the ones before it.
WRITE_TIMEOUT = 20


@dataclass(frozen=True)
class StartingPosition:
    # None means that the game starts with its title screen and the save game.
    state: bytes | None = None
    # The battery to put back, or None if the one in the profile is right.
    save: bytes | None = None
    encounter: OpenEncounter | None = None
    context: dict | None = None
    # Whether the state is one that was noted while the bot ran, rather than `current_state.ss1`.
    is_checkpoint: bool = False
    # Why the user has to look at it first. The bot must then not press any button.
    problem: str | None = None


def choose_starting_position(profile: "Profile") -> StartingPosition:
    """Decides what to start the game with. It only reads, except for a copy of files that contradict each other."""
    try:
        position = find_starting_position(profile)
    except RecoveryError as error:
        return _needs_a_decision(profile, RecoveryFiles(profile.path), str(error))
    battery = _read_if_exists(profile.path / "current_save.sav") or b""
    return replace(position, save=None) if battery[:SRAM_SIZE] == position.save else position


def find_starting_position(profile: "Profile") -> StartingPosition:
    """
    Finds the newest position that the save game and the stats agree with. It only reads.

    :return: The position. For a checkpoint, `save` is always the one that belongs to it.
    :raises RecoveryError: if the files are damaged or contradict each other.
    """
    files = RecoveryFiles(profile.path)
    current_state = _read_if_exists(profile.path / "current_state.ss1")
    generations = files.generations()
    if not generations:
        return StartingPosition(state=current_state)

    newest = generations[0]
    if newest.current_state != (digest(current_state) if current_state is not None else None):
        # The bot was stopped normally, or somebody put another state or save there. Either is newer.
        encounter = newest.encounter
        already_over = encounter is not None and encounter.stage == "ended"
        return StartingPosition(
            state=current_state, encounter=replace(encounter, needs_save=False) if already_over else None
        )
    if newest.rom != rom_identity(profile.rom.file):
        raise RecoveryError("The last position is from another ROM.")

    generation, position = _newest_readable(files, generations)
    _check_against_stats(profile, generation)

    battery = _read_if_exists(profile.path / "current_save.sav") or b""
    if saved_game_digest(battery, profile.rom) != saved_game_digest(position.save, profile.rom):
        raise RecoveryError("The game was saved after the last position that the bot could go back to.")
    return StartingPosition(
        state=position.state,
        save=position.save,
        encounter=generation.encounter,
        context=generation.context,
        is_checkpoint=True,
    )


def _newest_readable(files: RecoveryFiles, generations: list[Generation]) -> tuple[Generation, Position]:
    newest = generations[0]
    try:
        return newest, files.read(newest)
    except RecoveryError:
        # The one before is only as good if no battle that matters has ended in the meantime.
        if (
            len(generations) < 2
            or newest.encounter is not None
            or generations[1].encounter is not None
            or newest.last_finished_encounter != generations[1].last_finished_encounter
        ):
            raise
    return generations[1], files.read(generations[1])


def _check_against_stats(profile: "Profile", generation: Generation) -> None:
    """:raises RecoveryError: if the stats already have a catch that the noted position is from before."""
    is_over, last_catch = _read_stats(profile.path, generation.encounter)
    if is_over:
        raise RecoveryError(
            f"The stats already have the end of the battle against {generation.encounter.name}, but the last position "
            "is from before it."
        )
    known = (
        generation.last_counted_catch,
        generation.last_finished_encounter,
        generation.encounter.id if generation.encounter is not None else None,
    )
    if last_catch is not None and last_catch not in known:
        raise RecoveryError("The stats already have a catch that the last position is from before.")


def _read_stats(profile_path: Path, encounter: OpenEncounter | None) -> tuple[bool, str | None]:
    """:return: Whether the stats know how the open `encounter` ended, and the ID of the last catch they have counted."""
    from modules.stats_paths import stats_database_path

    try:
        database = stats_database_path(profile_path)
        if not database.is_file():
            return False, None
        with closing(sqlite3.connect(f"{database.absolute().as_uri()}?mode=ro", uri=True)) as connection:
            query = "SELECT value FROM base_data WHERE data_key = ?"
            row = connection.execute(query, (COUNTED_CATCH_KEY + profile_path.name,)).fetchone()
            last_catch = row[0] if row is not None else None
            if encounter is None or encounter.stage != "open":
                return False, last_catch
            if encounter.encounter_id is None:
                return last_catch == encounter.id, last_catch
            query = "SELECT outcome IS NOT NULL FROM encounters WHERE encounter_id = ?"
            row = connection.execute(query, (encounter.encounter_id,)).fetchone()
    except (OSError, RuntimeError, sqlite3.Error) as error:
        raise RecoveryError(f"The stats could not be read to check the last battle ({error}).") from error
    return row is not None and bool(row[0]), last_catch


def _needs_a_decision(profile: "Profile", files: RecoveryFiles, reason: str) -> StartingPosition:
    try:
        copy = files.keep_a_copy(profile.path / "backups")
        kept = f" Everything was kept in backups/{copy.name}." if copy is not None else ""
    except OSError as error:
        kept = f" Copying the files to backups/ failed, too ({error})."
    return StartingPosition(
        problem=f"{reason}{kept} The game starts from its own save. Check the party and the PC boxes, "
        "then pick a bot mode again."
    )


def _read_if_exists(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def put_battery_back(profile: "Profile", save: bytes) -> None:
    """
    Replaces the game's save with the one that belongs to the state. Only to be used while no emulator has it open.

    :raises OSError: if that failed. The save is then as it was before.
    """
    path = profile.path / "current_save.sav"
    battery = _read_if_exists(path) or b""
    if battery and battery_digest(battery, profile.rom) != battery_digest(save, profile.rom):
        write_labelled_copy(profile.path / "saves", battery, "_before-recovery")
    # The clock that mGBA appends goes on from where it was.
    write_atomically(path, save + battery[SRAM_SIZE:])


class Recovery:
    """Notes the position of the running game. Everything in here must be called from the main thread."""

    def __init__(
        self,
        profile: "Profile",
        capture: Callable[[], Position],
        writer: BackgroundWriter,
        start: StartingPosition | None = None,
    ):
        start = start or StartingPosition()
        self._profile = profile
        self._files = RecoveryFiles(profile.path)
        self._capture = capture
        self._writer = writer
        self._rom = rom_identity(profile.rom.file)
        current_state = _read_if_exists(profile.path / "current_state.ss1")
        self._current_state = digest(current_state) if current_state is not None else None
        try:
            self._generations = self._files.generations()
        except RecoveryError:
            self._generations = []
        self._last_finished = self._generations[0].last_finished_encounter if self._generations else None
        self._last_counted_catch = self._generations[0].last_counted_catch if self._generations else None
        self._last_checkpoint = time.monotonic()
        self._has_warned = False
        # Without waiting for the first three minutes to pass.
        self._is_due = True
        self.problem = start.problem
        self.encounter = start.encounter
        self.context = start.context or {}
        # Whether the first battle may be one from before the start, which the stats may already have the end of.
        self.may_replay_a_battle = start.state is not None
        self.save_is_missing = start.encounter is not None and start.encounter.needs_save

    @property
    def seconds_since_checkpoint(self) -> float:
        return time.monotonic() - self._last_checkpoint

    # --- Checkpoints ---------------------------------------------------------------------------

    def on_frame(self, is_safe: Callable[[], bool], warn: Callable[[str], None]) -> None:
        """Call this between two frames. It notes the position if it is time to and `is_safe()`."""
        age = self.seconds_since_checkpoint
        if not self._is_due and age < SECONDS_BETWEEN_CHECKPOINTS:
            return
        if is_safe():
            self._is_due = False
            self._note_position(wait=False)
        elif age >= SECONDS_UNTIL_WARNING and not self._has_warned:
            self._has_warned = True
            warn(
                f"No safe moment to note the position for {int(age / 60)} minutes. "
                "After a crash, the game would go back that far."
            )

    def note_position(self, wait: bool = True) -> bool:
        """
        Notes the position right now.

        :param wait: Whether to wait until it is on the disk.
        :return: Whether that worked. Without `wait`, it is always True.
        """
        return self._note_position(wait)

    def on_current_state_replaced(self, content: bytes) -> None:
        self._current_state = digest(content)
        self._note_position(wait=True)

    def on_game_saved(self) -> None:
        """
        The save is newer than the noted position now, and the two don't fit together. So the next
        safe moment is used.
        """
        self._is_due = True
        if self.encounter is not None and self.encounter.stage == "recorded":
            self.encounter = None
            self.save_is_missing = False

    def forget_encounter(self) -> None:
        """After the user has loaded another position."""
        self.encounter = None
        self.save_is_missing = False
        self.may_replay_a_battle = True
        # What the modes have remembered belongs to the other position.
        self.context = {}

    def _note_position(self, wait: bool) -> bool:
        from modules.context import context

        position = self._capture()
        details = {
            "profile": self._profile.path.name,
            "rom": self._rom,
            "current_state": self._current_state,
            "bot_mode": context.bot_mode,
            "emulation_speed": context.emulation_speed if context.emulator is not None else 1,
            "context": self.context,
            "encounter": self.encounter,
            "last_finished_encounter": self._last_finished,
            "last_counted_catch": self._last_counted_catch,
        }
        self._last_checkpoint = time.monotonic()
        self._has_warned = False

        def publish() -> None:
            self._generations = self._files.publish(position, self._generations, **details)

        if not wait:
            self._writer.submit("checkpoint", publish)
            return True
        return self._write_now(publish)

    def _write_now(self, job: Callable[[], None]) -> bool:
        try:
            if not self._writer.flush(WRITE_TIMEOUT):
                raise OSError("the disk does not answer")
            job()
        except OSError as error:
            report_write_error("checkpoint", error)
            # What is on the disk is out of date, so the next safe moment is used.
            self._is_due = True
            return False
        return True

    # --- Battles that must not be repeated -----------------------------------------------------

    def on_encounter_started(self, encounter: "EncounterInfo") -> None:
        """Call this before the first ball, for a Pokémon that the bot or the user is going to catch."""
        current = self.encounter
        if current is not None and current.stage == "open" and encounter.is_repeat:
            # The same battle as before the restart.
            encounter.recovery_id = current.id
            return
        self._open(encounter)
        self.note_position()

    def on_encounter_ended(self, encounter: "EncounterInfo", outcome: "BattleOutcome", needs_save: bool) -> None:
        """Call this as soon as the battle is over, before the stats get the outcome."""
        if encounter.recovery_id is None:
            # Nobody meant to catch it (e.g. a Pokémon caught by hand in Manual mode.)
            self._open(encounter)
        if self.encounter is None or self.encounter.id != encounter.recovery_id:
            return
        self.encounter = replace(self.encounter, stage="ended", outcome=outcome.value, needs_save=needs_save)
        self._last_finished = self.encounter.id
        self.note_position()

    def _open(self, encounter: "EncounterInfo") -> None:
        from modules.stats import _summary_key

        logged = encounter.logged_encounter
        encounter.recovery_id = uuid.uuid4().hex
        self.encounter = OpenEncounter(
            id=encounter.recovery_id,
            stage="open",
            name=encounter.pokemon.species_name_for_stats,
            encounter_id=logged.encounter_id if logged is not None else None,
            summary_key=_summary_key(encounter.pokemon),
        )

    def on_encounter_recorded(self) -> None:
        """Call this once the stats have the outcome."""
        if self.encounter is None or self.encounter.stage != "ended":
            return
        from modules.battle_state import BattleOutcome

        ended = self.encounter
        if ended.outcome == BattleOutcome.Caught.value:
            self._last_counted_catch = ended.id
        self.encounter = replace(ended, stage="recorded") if ended.needs_save else None
        changes = {"encounter": self.encounter, "last_counted_catch": self._last_counted_catch}

        def update() -> None:
            # If the position after the battle could not be written, the newest one is from before the catch. It must
            # keep saying so, or the battle would be repeated after a crash.
            noted = self._generations[0].encounter if self._generations else None
            if noted is not None and noted.id == ended.id and noted.stage == "ended":
                self._generations = self._files.update_newest(self._generations, **changes)

        self._write_now(update)

    def reconcile(self, stats: "StatsDatabase") -> None:
        """Finishes what the last run could not: telling the stats how a battle ended."""
        self._last_counted_catch = stats.last_counted_catch()
        encounter = self.encounter
        if encounter is None or encounter.stage != "ended":
            return
        if stats.log_recovered_outcome(encounter):
            console.print(f"[yellow]The end of the battle against {encounter.name} is now in the stats.[/]")
        self.on_encounter_recorded()


def running_recovery() -> Recovery | None:
    """:return: The one of the running game, or None if nothing is noted (e.g. in tests.)"""
    from modules.context import context

    recovery = getattr(context.emulator, "recovery", None)
    return recovery if isinstance(recovery, Recovery) else None


def report_write_error(kind: str, error: Exception) -> None:
    what = "The save game could not be backed up" if kind == "backup" else "The position could not be noted"
    console.print(f"[bold red]{what}: {error}[/]")
