"""Time Capsule safety and serial protocol checks. No game files required."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import trade
from modules.profile_lock import ProfileBusy, lock_profile
from modules.time_capsule import Member, Offer, TradeError, check_unique, verify_swap
from modules.time_capsule.saves import BATTERY, PENDING, STATE, Snapshot, install
from tests.test_smoke import requires_libmgba


def member(species, dvs=0x2AAA, move=33, item=0):
    data = bytearray(48)
    data[:3] = bytes([species, item, move])
    data[21:23] = dvs.to_bytes(2, "big")
    return Member.parse(data, False)


class TestParty(unittest.TestCase):
    def test_party_restrictions(self):
        for args in (
            {"species": 152},
            {"species": 0},
            {"species": 25, "move": 166},
            *({"species": 25, "item": item} for item in (0x9E, 0xB5, 0xBD)),
        ):
            with self.subTest(args=args), self.assertRaises(TradeError):
                member(**args)
        self.assertEqual(member(151, move=165, item=0xB4).moves[0], 165)

    def test_conversion_preserves_shininess(self):
        data = bytearray(44)
        data[0], data[8] = 84, 33
        data[27:29] = bytes.fromhex("2AAA")
        shiny = Member.parse(data, True)
        self.assertTrue(shiny.shiny)
        self.assertEqual(shiny, member(25))
        self.assertFalse(member(25, 0x0AAA).shiny)
        self.assertFalse(member(25, 0x2AA9).shiny)

    def test_slots_and_duplicate_offers(self):
        mon = member(25)
        with self.assertRaises(TradeError):
            check_unique((mon,), (mon,), mon)
        for slot in (-1, 1):
            with self.assertRaises(TradeError):
                _ = Offer((mon,), slot).selected

    def test_reload_checks_both_parties_including_dvs(self):
        first = Offer((member(1), member(25)), 1)
        second = Offer((member(135), member(149)), 0)
        left, right = (member(1), member(135)), (member(149), member(25))
        verify_swap(first, second, left, right)
        for invalid in (right + (member(25),), (member(149), member(25, 0xAAAA)), (member(150), member(25))):
            with self.assertRaises(TradeError):
                verify_swap(first, second, left, invalid)


@requires_libmgba
class TestLink(unittest.TestCase):
    def test_latch_both_bytes_only_when_peer_waits_for_clock(self):
        from modules.time_capsule.cable import Port

        a = SimpleNamespace(io=[0, 0xAA, 0], sio=SimpleNamespace(pendingSB=0), transfers=0)
        b = SimpleNamespace(io=[0, 0x55, 0], sio=SimpleNamespace(pendingSB=0), receive=Mock())
        a.peer = b
        self.assertEqual(Port.writeSC(a, 0x81), 0x81)
        b.io[2] = 0x80
        Port.writeSC(a, 0x80)
        b.receive.assert_not_called()
        self.assertEqual((a.sio.pendingSB, b.sio.pendingSB), (0, 0))
        Port.writeSC(a, 0x81)
        self.assertEqual((a.sio.pendingSB, b.sio.pendingSB), (0x55, 0xAA))
        b.receive.assert_called_once()

    def test_egg_is_rejected_even_when_underlying_species_is_compatible(self):
        from modules.time_capsule.game import Game

        game = Mock(gen1=False)
        game.read.side_effect = [bytes([1]), bytes([25]) + bytes(47), bytes([0xFD, 0xFF])]
        with self.assertRaisesRegex(TradeError, "Egg"):
            Game.party(game)

    def test_wrong_peer_selection_stops_before_yes(self):
        from modules.time_capsule.session import select

        first = Offer((member(25),), 0)
        second = Offer((member(135), member(149)), 1)
        left, right, link = Mock(), Mock(), Mock()
        left.read.return_value = b"\x00\x00"  # Expected (0, 1)
        with self.assertRaisesRegex(TradeError, "party slots"):
            select(link, left, right, first, second)
        link.advance.assert_not_called()


class TestProfiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        profiles = patch.object(trade, "PROFILES_DIRECTORY", root)
        profiles.start()
        self.addCleanup(profiles.stop)
        self.paths = root / "yellow", root / "crystal"
        for path in self.paths:
            path.mkdir()
            (path / BATTERY).write_bytes(path.name.encode())
            (path / STATE).write_bytes(b"old state")
        self.before = tuple(Snapshot.read(path) for path in self.paths)

    def test_tool_refuses_either_busy_profile_and_releases_first(self):
        for path in self.paths:
            with lock_profile(path), self.assertRaisesRegex(ProfileBusy, "is in use"):
                trade.execute("yellow", "crystal", 1, 1, True)
            # Leftover lock files never block the next invocation.
            with lock_profile(self.paths[0]), lock_profile(self.paths[1]):
                pass

    @requires_libmgba
    def test_bot_lock_lifetime_and_failed_startup(self):
        from modules.libmgba import LibmgbaEmulator

        path = self.paths[0]
        profile = SimpleNamespace(path=path)
        with patch.object(LibmgbaEmulator, "_load_profile") as load:
            with lock_profile(path), self.assertRaisesRegex(ProfileBusy, "is in use"):
                LibmgbaEmulator(profile, Mock())
            load.assert_not_called()
            bot = LibmgbaEmulator(profile, Mock())
            with self.assertRaises(ProfileBusy):
                trade.execute("yellow", "crystal", 1, 1, True)
            with patch.object(bot, "create_save_state", side_effect=OSError), self.assertRaises(OSError):
                bot.shutdown()
            load.side_effect = ValueError
            with self.assertRaises(ValueError):
                LibmgbaEmulator(profile, Mock())
            with lock_profile(path):
                pass

    @requires_libmgba
    def test_dry_run_and_failed_verification_never_install(self):
        for path in self.paths:
            (path / BATTERY).write_bytes(b"x" * 32768)
        before = tuple(Snapshot.read(path) for path in self.paths)
        rom = SimpleNamespace(is_gen1=True, is_gen2=True, language=SimpleNamespace(value="E"))
        with (
            patch.object(trade, "load_profile", return_value=SimpleNamespace(rom=rom)),
            patch("modules.time_capsule.session.trade") as run,
            patch.object(trade, "install") as install_pair,
        ):
            trade.execute("yellow", "crystal", 2, 1, False)
            self.assertEqual(run.call_args.args[2], (1, 0))
            run.side_effect = TradeError("verification failed")
            with self.assertRaisesRegex(TradeError, "verification failed"):
                trade.execute("yellow", "crystal", 2, 1, True)
            install_pair.assert_not_called()
        self.assertEqual(tuple(Snapshot.read(path) for path in self.paths), before)

    def test_unfinished_trade_blocks_startup(self):
        (self.paths[0] / PENDING).write_text("restore both backups")
        with self.assertRaisesRegex(ProfileBusy, "Interrupted trade"):
            lock_profile(self.paths[0])

    def test_install_preserves_both_backups_and_archives_old_states(self):
        install(self.before, (b"left", b"right"))
        for entry, updated in zip(self.before, (b"left", b"right")):
            self.assertEqual(Snapshot.read(entry.path), Snapshot(entry.path, updated, None))
            (backup,) = (entry.path / "backups").iterdir()
            self.assertEqual((backup / BATTERY).read_bytes(), entry.battery)
            self.assertEqual((backup / STATE).read_bytes(), entry.state)
            self.assertFalse((entry.path / PENDING).exists())

    def test_external_change_prevents_replacement(self):
        (self.paths[1] / STATE).write_bytes(b"changed")
        with self.assertRaisesRegex(TradeError, "changed"):
            install(self.before, (b"left", b"right"))
        self.assertEqual(Snapshot.read(self.paths[0]), self.before[0])
        self.assertEqual((self.paths[1] / STATE).read_bytes(), b"changed")

    def test_second_rename_failure_rolls_back_saves_and_states(self):
        replace = os.replace

        def fail_second(source, destination):
            if destination == self.paths[1] / BATTERY:
                raise OSError("second battery unavailable")
            replace(source, destination)

        with patch("os.replace", side_effect=fail_second), self.assertRaisesRegex(OSError, "second battery"):
            install(self.before, (b"left", b"right"))
        for entry in self.before:
            self.assertEqual(Snapshot.read(entry.path), entry)
            self.assertFalse((entry.path / PENDING).exists())

    def test_failed_rollback_leaves_both_profiles_blocked(self):
        replace = os.replace

        def fail_second_and_restore(source, destination):
            if destination == self.paths[1] / BATTERY or source.name == BATTERY:
                raise OSError("disk unavailable")
            replace(source, destination)

        with (
            patch("os.replace", side_effect=fail_second_and_restore),
            self.assertRaisesRegex(TradeError, "BOTH backup"),
        ):
            install(self.before, (b"left", b"right"))
        for entry in self.before:
            with self.assertRaises(ProfileBusy):
                lock_profile(entry.path)
            (backup,) = (entry.path / "backups").iterdir()
            self.assertEqual((backup / BATTERY).read_bytes(), entry.battery)
