import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.battle_state import BattleOutcome
from modules.modes import BattleAction, BotModeError
from modules.modes.gen2 import _box_names, _storage, _gs_ball_event as event, _gs_ball_glitch as glitch, celebi
from modules.modes.gen2 import get_gb_bot_modes
from tests.gen2_fixtures import crystal_rom, gold_silver_rom


def finished(result=None):
    def generator(*args, **kwargs):
        return result
        yield

    return generator


def mon(species, hp=10, item=0, egg=False, moves=()):
    return SimpleNamespace(species_id=species, current_hp=hp, held_item_id=item, is_egg=egg, move_ids=moves)


class TestBoxNames(unittest.TestCase):
    def test_every_code_name_can_be_typed(self):
        for name in (*glitch.PROGRAM.values(), glitch.JUMP):
            self.assertEqual(len(name), 8)
            self.assertTrue(_box_names.can_type(name))

    def test_name_ends_at_the_terminator(self):
        self.assertEqual(_box_names.trim_name(b"\x81\x8e\x97\x50\xfb"), b"\x81\x8e\x97")
        self.assertEqual(_box_names.trim_name(b"\x81" * 9), b"\x81" * 9)

    def test_names_the_keyboard_does_not_have(self):
        self.assertFalse(_box_names.can_type(b""))
        self.assertFalse(_box_names.can_type(b"\x81\x00"))
        self.assertFalse(_box_names.can_type(b"\x81" * 9))

    def test_space_stays_on_the_current_page(self):
        self.assertEqual(_box_names.find_key(0x7F, True), (True, 8, 2))
        self.assertEqual(_box_names.find_key(0x7F, False), (False, 8, 2))
        self.assertEqual(_box_names.find_key(0xEA, False), (True, 0, 3))

    def test_cursor_takes_the_short_way_around(self):
        self.assertEqual(_box_names.shortest_turn(0, 8, 9, "Left", "Right"), "Left")
        self.assertEqual(_box_names.shortest_turn(0, 4, 9, "Left", "Right"), "Right")
        self.assertEqual(_box_names.shortest_turn(4, 0, 6, "Up", "Down"), "Down")

    def test_only_wrong_names_are_typed(self):
        names = {1: b"\x80", 2: b"\x81"}
        stored = {1: b"\x80", 2: b"\x8f"}

        def rename(box, name):
            stored[box] = name
            return iter(())

        with (
            patch.object(_box_names, "context"),
            patch.object(_box_names, "read_box_name", side_effect=lambda box: stored[box]),
            patch.object(_box_names, "open_storage_system", finished()),
            patch.object(_box_names, "_open_box_list", finished()),
            patch.object(_box_names, "_leave_pc", finished()),
            patch.object(_box_names, "_rename_box", side_effect=rename) as rename_box,
        ):
            list(_box_names.rename_boxes(names))
        rename_box.assert_called_once_with(2, b"\x81")


class TestGlitch(unittest.TestCase):
    spearow = mon(glitch.SPEAROW)

    def test_only_a_never_used_slot_works(self):
        self.assertTrue(glitch.is_unused_slot(0, bytes(11)))
        self.assertTrue(glitch.is_unused_slot(0, b"\xff" * 11))
        self.assertFalse(glitch.is_unused_slot(1, bytes(11)))
        self.assertFalse(glitch.is_unused_slot(0, b"\x80\x50" + bytes(9)))

    def test_uses_the_next_box_if_box_14_was_used(self):
        nicknames = {14: b"\x80\x50" + bytes(9), 13: bytes(11), 12: bytes(11), 1: b"\x80\x50" + bytes(9)}
        with (
            patch.object(glitch, "get_current_box_number", return_value=1),
            patch.object(glitch, "get_box_counts", return_value=[0] * 14),
            patch.object(glitch, "_first_nickname", side_effect=nicknames.get),
        ):
            self.assertEqual(glitch.find_copy_box(), 13)

    def test_deposits_the_last_pokemon_that_can_be_spared(self):
        other = mon(16)
        self.assertEqual(glitch.deposit_index([self.spearow, other, mon(155)]), 2)
        self.assertEqual(glitch.deposit_index([self.spearow, other, mon(155, egg=True)]), 1)
        cutter = mon(155, moves=(15, 33))
        self.assertEqual(glitch.deposit_index([self.spearow, other, cutter]), 1)
        self.assertEqual(glitch.deposit_index([self.spearow, cutter]), 1)
        self.assertIsNone(glitch.deposit_index([self.spearow]))
        # The PC refuses to take the last one that can battle.
        self.assertIsNone(glitch.deposit_index([mon(glitch.SPEAROW, hp=0), other]))

    def test_requirements(self):
        good = [self.spearow, mon(155)]
        for party, box, message in [
            ([mon(155), mon(16)], 14, "Spearow"),
            ([mon(glitch.SPEAROW, egg=True), mon(16)], 14, "Spearow"),
            ([self.spearow], 14, "one more"),
            ([*good, mon(16, item=0xB5)], 14, "mail"),
            (good, None, "box 12, 13 or 14"),
        ]:
            with (
                self.subTest(message=message),
                patch.object(glitch, "get_party_gen2", return_value=party),
                patch.object(glitch, "find_copy_box", return_value=box),
                self.assertRaisesRegex(BotModeError, message),
            ):
                glitch.check_glitch_requirements()
        with (
            patch.object(glitch, "get_party_gen2", return_value=good),
            patch.object(glitch, "find_copy_box", return_value=14),
        ):
            glitch.check_glitch_requirements()

    def make_copy(self, results):
        """:param results: (Pokémon in the box, whether it is the glitched copy) after each reset."""
        delays, noted = [], []
        state = iter(results)
        current = {}

        def load(_):
            current["count"], current["glitched"] = next(state)
            return iter(())

        def wait(frames):
            delays.append(frames)
            return iter(())

        with (
            patch.object(glitch, "context"),
            patch.object(glitch, "face_direction", finished()),
            patch.object(glitch, "open_storage_system", finished()),
            patch.object(glitch, "get_party_gen2", return_value=[self.spearow, mon(16)]),
            patch.object(glitch, "get_party_identities", return_value=[b"spearow", b"pidgey"]),
            # The original has to be known before it leaves the party.
            patch.object(glitch, "_deposit", side_effect=lambda index: self.assertTrue(noted) or iter(())),
            patch.object(glitch, "_start_saving", finished()),
            patch.object(glitch, "wait_frames", side_effect=wait),
            patch.object(glitch, "_load_save", side_effect=load),
            patch.object(glitch, "_has_glitched_copy", side_effect=lambda: current["glitched"]),
            patch.object(glitch, "get_current_box_count", side_effect=lambda: current["count"]),
        ):
            generator = glitch._make_copy(noted.append)
            try:
                while True:
                    next(generator)
            except StopIteration as stop:
                self.assertEqual(set(noted), {b"pidgey"})
                return stop.value, delays

    def test_waits_longer_until_the_copy_is_there(self):
        self.assertEqual(self.make_copy([(0, False), (0, False), (1, True)]), (True, [98, 99, 100]))

    def test_a_normal_copy_uses_up_the_box(self):
        self.assertEqual(self.make_copy([(0, False), (1, False)]), (False, [98, 99]))

    def test_gives_up_if_nothing_is_ever_stored(self):
        with self.assertRaisesRegex(BotModeError, "unchanged"):
            self.make_copy([(0, False)] * len(glitch.RESET_DELAYS))

    def release(self, original, party, box=(b"pidgey",), box_at_prompt=None):
        """:return: Whether the question about releasing it was answered with YES."""
        boxes = iter([list(box), list(box_at_prompt or box)])
        with (
            patch.object(glitch, "console"),
            patch.object(glitch, "get_current_box_number", return_value=14),
            patch.object(glitch, "_has_glitched_copy", return_value=True),
            patch.object(glitch, "get_current_box_identities", side_effect=lambda: next(boxes)),
            patch.object(glitch, "get_party_identities", return_value=party),
            patch.object(glitch, "open_party_member_menu", finished(True)),
            patch.object(glitch, "read_symbol", return_value=b"\x10"),
            patch.object(glitch, "_copy_can_be_listed", return_value=True),
            patch.object(glitch, "_wait_for_any_text", finished(True)),
            patch.object(glitch, "select_menu_entry", finished(True)),
            patch.object(glitch, "is_yes_no_menu_visible", return_value=True),
            patch.object(glitch, "answer_yes_no", side_effect=finished()) as answer,
            patch.object(glitch, "get_current_box_count", return_value=0),
            patch.multiple(
                glitch,
                close_menus=finished(),
                open_storage_system=finished(),
                tap_and_wait=finished(),
                wait_frames=finished(),
                _leave_pc=finished(),
            ),
        ):
            try:
                list(glitch.release_copy(original))
            finally:
                self.answered = answer.called

    def test_releases_a_copy_whose_original_is_in_the_party(self):
        self.release(b"pidgey", [b"spearow", b"pidgey"])
        self.assertTrue(self.answered)

    def test_never_releases_without_both_copies(self):
        party = [b"spearow", b"pidgey"]
        for name, arguments in {
            "original not in the party": (b"pidgey", [b"spearow"]),
            "another Pokémon in the box": (b"pidgey", party, (b"shiny",)),
            "more than one in the box": (b"pidgey", party, (b"pidgey", b"shiny")),
            "nothing was noted": (b"", party),
            "changed before the question": (b"pidgey", party, (b"pidgey",), (b"shiny",)),
        }.items():
            with self.subTest(name), self.assertRaisesRegex(BotModeError, "was not released"):
                self.release(*arguments)
            self.assertFalse(self.answered)

    def test_copy_is_only_listed_if_its_text_ends(self):
        def listed(text):
            data = bytes(11) + text
            with (
                patch.object(
                    glitch, "get_symbol", side_effect=lambda name: {"wStringBuffer1": (0, 1)}.get(name, (40, 1))
                ),
                patch.object(glitch, "read_symbol", return_value=data),
            ):
                return glitch._copy_can_be_listed()

        self.assertTrue(listed(b"\x00\x00\x80\x81\x50\x15"))
        self.assertFalse(listed(bytes(29)))
        self.assertFalse(listed(b"\x15\x00\x50"))


class TestEvent(unittest.TestCase):
    def next_part(self, flags, ball):
        called = []

        def part(name):
            def generator():
                called.append(name)
                return
                yield

            return generator

        names = ("go_to_shrine", "take_gs_ball_back", "hear_about_restless_forest", "give_gs_ball_to_kurt")
        patches = [patch.object(event, name, part(name)) for name in names]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        with (
            patch.object(event, "get_event_flag", side_effect=lambda flag: flag in flags),
            patch.object(event, "has_gs_ball", return_value=ball),
        ):
            generator = event.continue_gs_ball_event()
            try:
                while True:
                    next(generator)
            except StopIteration as stop:
                return called, stop.value

    def test_continues_from_the_event_flags(self):
        restless, kurt = event.FOREST_IS_RESTLESS, event.KURT_HAS_BALL
        self.assertEqual(self.next_part({restless}, True), (["go_to_shrine"], True))
        self.assertEqual(self.next_part({restless}, False), (["take_gs_ball_back"], False))
        self.assertEqual(self.next_part({kurt}, False), (["hear_about_restless_forest"], False))
        self.assertEqual(self.next_part(set(), True), (["give_gs_ball_to_kurt"], False))
        with self.assertRaisesRegex(BotModeError, "only once"):
            self.next_part({event.GOT_BALL}, False)

    def test_does_not_wait_for_kurt_with_a_stopped_clock(self):
        config = SimpleNamespace(clock=SimpleNamespace(gen2_time_of_day="night"))
        with (
            patch.object(
                event, "context", SimpleNamespace(config=config, message="", bot_mode_instance=SimpleNamespace())
            ),
            patch.object(event, "kurt_is_busy", return_value=True),
            self.assertRaisesRegex(BotModeError, "gen2_time_of_day"),
        ):
            next(event.wait_for_kurt())

    def test_only_owned_key_items_count(self):
        def items(count):
            return lambda name, size: (
                bytes([count]) if name == "wNumKeyItems" else bytes([7, event.GS_BALL]) + bytes(23)
            )

        with patch.object(event, "read_symbol", side_effect=items(2)):
            self.assertTrue(event.has_gs_ball())
        with patch.object(event, "read_symbol", side_effect=items(1)):
            self.assertFalse(event.has_gs_ball())


class TestCelebiMode(unittest.TestCase):
    @staticmethod
    def encounter(species=celebi.CELEBI, interesting=False):
        return SimpleNamespace(pokemon=SimpleNamespace(species_id=species), is_of_interest=interesting)

    def test_only_offered_for_crystal(self):
        self.assertIn(celebi.CelebiMode, get_gb_bot_modes(crystal_rom()))
        self.assertNotIn(celebi.CelebiMode, get_gb_bot_modes(gold_silver_rom()))

    def test_supported_games(self):
        for revision in (0, 1):
            celebi.check_game(crystal_rom(revision))
        for rom in (crystal_rom(1, australian=True), crystal_rom(2), gold_silver_rom()):
            with self.assertRaisesRegex(BotModeError, "1.0 and 1.1"):
                celebi.check_game(rom)

    def test_ordinary_celebi_is_repeated(self):
        mode = celebi.CelebiMode()
        mode._hunting = True
        self.assertEqual(mode.on_battle_started(self.encounter()), BattleAction.CustomAction)
        self.assertTrue(mode._repeat)

    def test_identical_celebi_in_a_row_count_separately(self):
        mode = celebi.CelebiMode()
        mode._hunting = True
        encounter = self.encounter()
        mode.on_battle_started(encounter)
        # `StatsDatabase` only merges an encounter with the last one if that has no outcome.
        self.assertIs(encounter.battle_outcome, BattleOutcome.Forfeited)

    def test_nothing_is_touched_if_the_event_can_not_be_finished(self):
        for missing, message in (("can_cut", "Cut"), ("has_ball", "Poké Balls"), ("well", "Slowpoke Well")):
            with (
                self.subTest(missing),
                patch.object(celebi, "get_current_map_key", return_value=(3, 2)),
                patch.object(celebi, "can_cut", return_value=missing != "can_cut"),
                patch.object(celebi, "has_ball", return_value=missing != "has_ball"),
                patch.object(event, "get_event_flag", return_value=missing != "well"),
                patch.object(celebi, "check_glitch_requirements") as next_step,
                self.assertRaisesRegex(BotModeError, message),
            ):
                next(celebi.CelebiMode()._switch_event_on())
            next_step.assert_not_called()

    def test_shiny_celebi_follows_the_catch_settings(self):
        mode = celebi.CelebiMode()
        mode._hunting = True
        with patch.object(celebi, "handle_encounter", return_value=BattleAction.Catch):
            self.assertEqual(mode.on_battle_started(self.encounter(interesting=True)), BattleAction.Catch)
        self.assertFalse(mode._repeat)
        mode.on_battle_ended(BattleOutcome.Caught)
        self.assertTrue(mode._caught)

    def test_other_wild_pokemon_are_left_to_the_listener(self):
        mode = celebi.CelebiMode()
        self.assertIsNone(mode.on_battle_started(self.encounter(species=16)))
        mode.on_battle_ended(BattleOutcome.Caught)
        self.assertFalse(mode._caught)

    def test_never_resets_a_celebi_that_is_not_from_the_hunt(self):
        with self.assertRaisesRegex(BotModeError, "Manual"):
            celebi.CelebiMode().on_battle_started(self.encounter())

    def test_catch_that_a_restart_missed_is_not_reset(self):
        # The battle ends without the listener recognising the encounter, so `_caught` stays False.
        in_battle = iter([1, 1, 0])
        with (
            patch.object(celebi, "context"),
            patch.object(celebi, "check_game"),
            patch.object(celebi, "game_has_started", return_value=True),
            patch.object(celebi, "get_battle_mode", side_effect=lambda: next(in_battle)),
            patch.object(celebi, "is_saved_at_shrine", return_value=True),
            patch.object(celebi, "get_current_position", return_value=celebi.SHRINE_POSITION),
            patch.object(celebi, "has_gs_ball", return_value=True),
            # Asked after the battle, not before it.
            patch.object(celebi, "has_unsaved_pokemon", side_effect=lambda: next(in_battle, None) is None),
            patch.object(celebi.CelebiMode, "_hunt") as hunt,
            self.assertRaisesRegex(BotModeError, "did not reset"),
        ):
            list(celebi.CelebiMode().run())
        hunt.assert_not_called()

    def test_reset_needs_a_save_at_the_shrine(self):
        mode = celebi.CelebiMode()
        mode._repeat = True
        with patch.object(celebi, "is_saved_at_shrine", return_value=False):
            self.assertFalse(mode._can_start_with_reset())
        with patch.object(celebi, "is_saved_at_shrine", return_value=True):
            self.assertTrue(mode._can_start_with_reset())

    def unsaved(self, live, saved, saved_trainer=b"\x12\x34"):
        """:param live, saved: Party and box, each a list of (species, original trainer ID, DVs)."""

        def pack(mons, capacity, struct_length):
            data = bytes([len(mons)]) + bytes(capacity + 1)
            for species, trainer, dvs in mons:
                struct = bytes([species]) + bytes(5) + trainer.to_bytes(2, "big") + bytes(13) + dvs.to_bytes(2, "big")
                data += struct.ljust(struct_length, b"\x07")
            return data.ljust(1 + capacity + 1 + capacity * struct_length, b"\x00")

        ram = {
            "wPlayerID": b"\x12\x34",
            "wPartyCount": pack(live[0], 6, 0x30),
            "sBoxCount": pack(live[1], 20, 0x20),
            "sBox14": pack(saved[1], 20, 0x20),
        }
        sram = {"wCurBox": bytes([13]), "wPlayerID": saved_trainer, "wPartyCount": pack(saved[0], 6, 0x30)}
        with (
            patch.object(celebi, "_read_saved", side_effect=lambda symbol, size=1: sram[symbol][:size]),
            patch.object(celebi, "read_symbol", side_effect=lambda symbol, size: ram[symbol][:size]),
            patch.object(_storage, "read_symbol", side_effect=lambda symbol, size: ram[symbol][:size]),
        ):
            return celebi.has_unsaved_pokemon()

    def test_every_pokemon_is_compared_with_the_save(self):
        lead, other, shiny = (155, 1, 0x1234), (16, 1, 0x5678), (16, 1, 0x2AAA)
        self.assertFalse(self.unsaved(([lead, other], []), ([lead, other], [])))
        # Deposited or reordered, but not saved.
        self.assertFalse(self.unsaved(([lead], [other]), ([other, lead], [])))
        # Released: the reset brings it back.
        self.assertFalse(self.unsaved(([lead], []), ([lead, other], [])))
        self.assertTrue(self.unsaved(([lead, other], [shiny]), ([lead, other], [])))
        self.assertTrue(self.unsaved(([lead, other], [other]), ([lead, other], [])))

    def test_unsaved_shiny_in_place_of_a_released_one_is_noticed(self):
        lead, other, shiny = (155, 1, 0x1234), (16, 1, 0x5678), (16, 1, 0x2AAA)
        self.assertTrue(self.unsaved(([lead, shiny], []), ([lead, other], [])))
        self.assertTrue(self.unsaved(([lead], [shiny]), ([lead], [other])))
        # A traded one with the same species and DVs.
        self.assertTrue(self.unsaved(([lead, (16, 2, 0x5678)], []), ([lead, other], [])))

    def test_save_of_another_trainer_is_noticed(self):
        lead = (155, 1, 0x1234)
        self.assertTrue(self.unsaved(([lead], []), ([lead], []), saved_trainer=b"\x00\x01"))

    def notes(self, names, saved_names=None):
        """Uses a temporary profile, in which every box has the name that `names` gives."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        saved = b"".join((saved_names or {}).get(box, b"\x81").ljust(9, b"\x50") for box in range(1, 15))
        for item in (
            patch.object(celebi, "context", SimpleNamespace(profile=SimpleNamespace(path=Path(directory.name)))),
            patch.object(celebi, "get_party_gen2", return_value=[mon(155), mon(glitch.SPEAROW)]),
            patch.object(celebi, "get_current_box_number", return_value=3),
            patch.object(celebi, "read_box_name", side_effect=lambda box: names.get(box, b"\x81")),
            patch.object(celebi, "_read_saved", return_value=saved),
        ):
            item.start()
            self.addCleanup(item.stop)
        return Path(directory.name) / celebi.BOXES_FILE

    def test_original_boxes_survive_a_second_attempt(self):
        names = {}
        file = self.notes(names)
        # Left over from an old attempt, but no box has a name of the glitch.
        file.write_text("{}")
        self.assertFalse(celebi.is_glitch_halfway())
        celebi.remember_boxes()
        celebi.remember_original(b"\x10\x00\x01\x12\x34")
        names[14] = glitch.JUMP
        celebi.remember_boxes()
        notes = celebi._read_notes()
        self.assertEqual((notes["active"], notes["spearow"]), (3, 1))
        self.assertEqual(notes["names"], {number: b"\x81" for number in range(1, 15)})
        self.assertEqual(notes["original"], b"\x10\x00\x01\x12\x34")

    def test_unreadable_notes_are_kept(self):
        file = self.notes({14: glitch.JUMP})
        for content in ("", "{", "[]", '{"active": 1}', '{"active": 1, "spearow": null, "names": {}}'):
            self.assert_notes_are_refused(file, content)
        with (
            patch.object(celebi, "read_file", return_value=None),
            self.assertRaisesRegex(BotModeError, "The file was kept"),
        ):
            list(celebi.CelebiMode._tidy_up_boxes())
        self.assertTrue(file.exists())

    def assert_notes_are_refused(self, file, content):
        file.write_text(content)
        steps = ("go_to_pc", "release_copy", "switch_to_box", "swap_with_lead", "rename_boxes", "save_game")
        mocks = {name: Mock(side_effect=finished(True)) for name in steps}
        with (
            self.subTest(content),
            patch.multiple(celebi, get_party_count=lambda: 2, **mocks),
            self.assertRaisesRegex(BotModeError, "The file was kept"),
        ):
            list(celebi.CelebiMode._tidy_up_boxes())
        self.assertEqual(file.read_text(), content)
        for name, mock in mocks.items():
            self.assertFalse(mock.called, name)

    def test_incomplete_or_damaged_notes_are_kept(self):
        file = self.notes({14: glitch.JUMP})
        names = {str(box): "81" for box in range(1, 15)}
        good = {"active": 3, "spearow": 1, "names": names, "original": "1000011234"}
        file.write_text(json.dumps(good))
        self.assertEqual(len(celebi._read_notes()["names"]), 14)
        without_box_14 = {box: name for box, name in names.items() if box != "14"}
        for damage in (
            {"names": without_box_14},
            {"names": {**names, "15": "81"}},
            {"names": {**names, "14": ""}},
            {"names": {**names, "14": "8"}},
            {"names": {**names, "14": "81" * 9}},
            {"names": {**names, "14": "00"}},
            {"names": {**names, "14": glitch.JUMP.hex()}},
            {"active": 0},
            {"active": 15},
            {"spearow": -1},
            {"spearow": 6},
            {"original": "10"},
        ):
            self.assert_notes_are_refused(file, json.dumps({**good, **damage}))
        # The same check protects a second attempt at the glitch.
        file.write_text(json.dumps({**good, "names": without_box_14}))
        with self.assertRaisesRegex(BotModeError, "The file was kept"):
            celebi.remember_boxes()

    def test_missing_notes_are_not_replaced_by_names_of_the_glitch(self):
        file = self.notes({14: glitch.JUMP})
        for step in (celebi.remember_boxes, lambda: list(celebi.CelebiMode._tidy_up_boxes())):
            with self.assertRaisesRegex(BotModeError, "is missing"):
                step()
        self.assertFalse(file.exists())

    def test_glitch_does_not_start_with_a_name_that_can_not_be_restored(self):
        file = self.notes({5: b"\x00"})
        with self.assertRaisesRegex(BotModeError, "box 5"):
            celebi.remember_boxes()
        self.assertFalse(file.exists())

    def test_notes_are_kept_until_the_old_names_are_saved(self):
        file = self.notes({}, saved_names={14: glitch.JUMP})
        celebi.remember_boxes()
        with (
            patch.multiple(
                celebi,
                go_to_pc=finished(),
                release_copy=finished(),
                switch_to_box=finished(),
                rename_boxes=finished(),
                get_party_count=lambda: 2,
            ),
            patch.object(celebi, "save_game", finished(False)),
            self.assertRaisesRegex(BotModeError, "Could not save"),
        ):
            list(celebi.CelebiMode._tidy_up_boxes())
        self.assertTrue(file.exists())

    def test_notes_of_an_older_game_are_removed(self):
        file = self.notes({})
        file.write_text("{}")
        list(celebi.CelebiMode._tidy_up_boxes())
        self.assertFalse(file.exists())


if __name__ == "__main__":
    unittest.main()
