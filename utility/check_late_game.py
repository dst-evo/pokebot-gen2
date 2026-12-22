"""Opt-in English Crystal Rev 1 regression using a disposable copy of a Silver Cave battery."""

import argparse
import json
import runpy
import shutil
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch


def check(condition, explanation):
    if not condition:
        raise RuntimeError(explanation)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rom", type=Path, required=True)
    parser.add_argument("--save", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="pokebot-crystal-") as tmp:
        work = Path(tmp)
        for directory in ("modules", "mgba"):
            shutil.copytree(root / directory, work / directory, ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("pokebot.py", "installation.py", "requirements.py"):
            shutil.copy2(root / name, work / name)
        for directory in ("plugins", "roms", ".git"):
            (work / directory).mkdir()
        shutil.copyfile(args.rom, work / "roms/Crystal.gbc")
        shutil.copyfile(args.save, work / "battery.sav")
        shutil.copyfile(__file__, work / "check.py")
        subprocess.run(
            [sys.executable, "-u", "-c", "import check; check.run_copy()"], cwd=work, timeout=600, check=True
        )
        check((work / "passed").is_file(), "The emulator stopped before all checks passed.")


def run_copy():
    # Only called inside the temporary installation. No imports of the player's plugins or profile.
    from installation import mgba_works
    from requirements import get_requirements_hash
    from modules.battle_state import BattleOutcome
    from modules.clock_gen2 import _get_current_rtc_time
    from modules.context import context
    from modules.gui.headless import PokebotHeadless
    from modules.memory import write_symbol
    from modules.modes.gen2 import _rematch as rematch
    from modules.modes.gen2._fly import fly_to, travel_to_location
    from modules.modes.gen2._soft_reset import soft_reset_to_overworld
    from modules.modes.gen2.spin import Gen2SpinMode
    from modules.modes.gen2.start_the_game import find_grass_spot
    from modules.roms import list_available_roms, ROMLanguage
    from modules.save_import import migrate_save_state

    check(mgba_works(Path.cwd()), "Install the local mGBA binding first.")
    Path(".last-requirements-check").write_text(get_requirements_hash())
    (rom,) = list_available_roms()
    check(
        rom.is_crystal and rom.language == ROMLanguage.English and rom.revision == 1, "Expected English Crystal Rev 1."
    )
    with Path("battery.sav").open("rb") as file:
        profile = migrate_save_state(file, "Regression", rom)
    for section, settings in {
        "http": "http_server:\n  enable: false\nlive_view:\n  enable: false",
        "logging": "desktop_notifications: false\nlog_encounters_to_console: false",
        "rematch": "enable: true\npoke_balls_minimum: 90\npoke_balls_target: 99",
        "clock": "gen2_time_of_day: real",
    }.items():
        (profile.path / f"{section}.yml").write_text(settings + "\n")

    def snapshot(stage):
        node = rematch.current_node()
        print(
            json.dumps(
                dict(
                    stage=stage,
                    map=node.map,
                    tile=node.coordinates,
                    weekday=rematch.read_weekday(),
                    time=rematch.get_game_time(),
                    phone=list(rematch.read_phone_list()),
                    called=rematch.read_called_flags().hex(),
                    rematches=rematch.read_rematch_flags().hex(),
                    gifts=rematch.read_phone_item_flags().hex(),
                    money=rematch.read_money(),
                    balls=rematch.count_all_balls(),
                )
            ),
            flush=True,
        )

    original_run = Gen2SpinMode.run
    original_round = Gen2SpinMode.run_rematch_round
    original_frame = PokebotHeadless.on_frame
    liz = next(t for t in rematch.REMATCH_TRAINERS if t.name == "Picnicker Liz")

    def prepare(mode):
        check(
            not context.config.http.http_server.enable and not context.config.http.live_view.enable,
            "HTTP must be disabled in the test copy.",
        )
        yield from soft_reset_to_overworld()
        start = rematch.current_node()
        snapshot("start")
        check(start.map == (19, 2) and start.coordinates == (23, 20), "Expected the Silver Cave hunting tile.")
        rr = mode.rematch_round
        rr.set_up(start.map)
        check(rr.enabled and rematch.has_phone(), "This regression needs phone service, Fly and rematches.")
        # Set up the call window and shortage only in the disposable emulator. Never set outcome flags.
        h, m = rematch.get_game_time()
        delta = ((liz.call_weekday - rematch.read_weekday()) * 1440 + 720 - h * 60 - m) % (7 * 1440)
        context.emulator._core.rtc.use_fixed(_get_current_rtc_time() + timedelta(minutes=delta))
        if liz.phone_id not in rematch.read_phone_list():
            rr.running = True
            try:
                yield from fly_to(rematch.reachable_flypoints()[2])
                yield from rr._register(rematch.Visit(liz, False, False, register=True))
                yield from rematch.wait_until_player_can_move()
                check(
                    liz.phone_id in rematch.read_phone_list() and liz not in rr.due_calls(),
                    "Expected a registered contact with no call on her own route.",
                )
                yield from travel_to_location(start.map, start.coordinates)
            finally:
                rr.running = False
        yield from rematch.wait_until_player_can_move()
        yield from travel_to_location(*find_grass_spot(start.map, start))
        yield from rematch.wait_until_player_can_move()
        write_symbol("wMoney", (100).to_bytes(3, "big"))
        snapshot("scheduled")
        check(rr.due_calls() == [liz], "Expected only Liz to be due from Silver Cave.")
        yield from original_run(mode)

    def observe(mode, spot_map, spot_coordinates):
        rr = mode.rematch_round
        balls = rematch.count_all_balls()
        with (
            patch.object(rematch, "call_contact", wraps=rematch.call_contact) as calls,
            patch.object(rr, "on_trainer_battle_ended", wraps=rr.on_trainer_battle_ended) as results,
            patch.object(rematch, "buy_poke_balls", wraps=rematch.buy_poke_balls) as purchases,
        ):
            yield from original_round(mode, spot_map, spot_coordinates)
        snapshot("returned")
        calls.assert_called_once_with(liz.phone_id, liz.name)
        results.assert_called_once_with(BattleOutcome.Won)
        purchases.assert_called_once()
        current = rematch.current_node()
        check((current.map, current.coordinates) == (spot_map, spot_coordinates), "Did not return to hunting tile.")
        check(not rr.pending_visits() and not rr.due_calls() and not rr.wants_to_start(), "Repeated call or visit.")
        check(rematch.count_all_balls() == balls + 1 and rematch.read_money() == 35, "Unexpected prize or purchase.")
        Path("passed").touch()
        print("Scheduled rematch passed.", flush=True)
        raise SystemExit(0)

    frames = 0

    def watch(gui):
        nonlocal frames
        original_frame(gui)
        frames += 1
        if frames > 100000 or context.bot_mode == "Manual":
            raise SystemExit(f"Regression stopped at frame {frames}. {context.message}")

    with (
        patch.object(Gen2SpinMode, "run", prepare),
        patch.object(Gen2SpinMode, "run_rematch_round", observe),
        patch.object(PokebotHeadless, "on_frame", watch),
    ):
        sys.argv = [
            "pokebot.py",
            "Regression",
            "--headless",
            "--no-audio",
            "--bot-mode",
            "Spin",
            "--emulation-speed",
            "0",
        ]
        runpy.run_path("pokebot.py", run_name="__main__")


if __name__ == "__main__":
    main()
