"""Game Boy avatar memory, frame caching and stream notifications."""

import unittest
from dataclasses import FrozenInstanceError, replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules import player
from modules.context import context
from modules.map_gen2 import Gen2MapLocation
from modules.memory import GameState
from modules.state_cache import StateCache


class TestPlayerAvatar(unittest.TestCase):
    def setUp(self):
        self.frame = 1
        self.memory = {}
        self.rom = SimpleNamespace(is_gen1=False)
        self.enterContext(patch.object(context, "profile", SimpleNamespace(rom=self.rom)))
        self.enterContext(patch.object(context, "state_cache", StateCache()))
        emulator = Mock()
        emulator.get_frame_count.side_effect = lambda: self.frame
        self.enterContext(patch.object(context, "emulator", emulator))
        self.enterContext(patch("modules.map_gen1.get_map_name", return_value="PalletTown"))
        self.enterContext(patch("modules.map_gen2.get_map_name", return_value="Route29"))

        def read(name, size=1):
            self.assertEqual(size, 1)
            return bytes([self.memory[name]])

        for module in (
            "modules.memory",
            "modules.player",
            "modules.map_gen1",
            "modules.map_gen2",
            "modules.modes.gen2._navigation",
            "modules.modes.gen2._util",
        ):
            self.enterContext(patch(module + ".read_symbol", read))

    def sample(self, **data):
        self.memory.update(data)
        self.frame += 1
        return player.get_player_avatar()

    def test_yellow_directions_movement_and_map_zero(self):
        self.rom.is_gen1 = True
        self.memory.update(hMapROMBank=1, wCurMap=0, wXCoord=7, wYCoord=5)
        for direction, facing in enumerate(("Down", "Up", "Left", "Right")):
            for state, movement in ((0, "walking"), (1, "cycling"), (2, "surfing")):
                avatar = self.sample(
                    wWalkBikeSurfState=state, wWalkCounter=7, wSpritePlayerStateData1FacingDirection=direction * 4
                )
                self.assertEqual(avatar.map_group_and_number, (0, 0))
                self.assertEqual(avatar.local_coordinates, (7, 5))
                self.assertEqual(avatar.to_dict()["facing"], facing)
                self.assertEqual(avatar.movement_type, movement)
                self.assertEqual(avatar.is_on_bike, state == 1)
                self.assertEqual(avatar.is_in_water, state == 2)
                self.assertTrue(avatar.is_moving)
                self.assertFalse(self.sample(wWalkCounter=0).is_moving)

    def test_crystal_directions_movement_and_turning_in_place(self):
        self.memory.update(wMapGroup=24, wMapNumber=3, wXCoord=17, wYCoord=4)
        for direction, facing in enumerate(("Down", "Up", "Left", "Right")):
            for state, movement in ((0, "walking"), (1, "cycling"), (4, "surfing"), (8, "surfing"), (255, "unknown")):
                avatar = self.sample(
                    wPlayerState=state, wPlayerDirection=direction * 4 + 1, wPlayerWalking=6, wPlayerStepDuration=3
                )
                self.assertEqual(avatar.map_group_and_number, (24, 3))
                self.assertEqual(avatar.local_coordinates, (17, 4))
                self.assertEqual(avatar.to_dict()["facing"], facing)
                self.assertEqual(avatar.movement_type, movement)
                self.assertTrue(avatar.is_moving)
                self.assertFalse(self.sample(wPlayerWalking=255, wPlayerStepDuration=1).is_moving)
                self.assertFalse(self.sample(wPlayerStepDuration=0).is_moving)

    def test_unchanged_frames_are_cached_and_reset_clears_location(self):
        self.assertIsNone(self.sample(wMapGroup=0))
        avatar = self.sample(
            wMapGroup=24,
            wMapNumber=3,
            wXCoord=17,
            wYCoord=4,
            wPlayerState=0,
            wPlayerDirection=4,
            wPlayerWalking=255,
            wPlayerStepDuration=0,
        )
        with self.assertRaises(FrozenInstanceError):
            avatar.is_moving = True
        first_frame = self.frame
        self.sample()
        self.assertEqual(context.state_cache.player_avatar.frame, first_frame)
        self.assertEqual(context.state_cache.player_avatar.age_in_frames, 0)
        self.memory.clear()
        self.assertEqual(player.get_player_avatar(), avatar)
        self.assertIsNone(self.sample(wMapGroup=0))
        self.assertIsNone(context.state_cache.player_avatar.value)
        reset_frame = self.frame
        self.assertIsNone(self.sample())
        self.assertEqual(context.state_cache.player_avatar.frame, reset_frame)
        self.rom.is_gen1 = True
        self.assertIsNone(self.sample(hMapROMBank=0))

    def test_watcher_sends_only_changed_snapshots_including_reset(self):
        from modules.web import http_stream as stream

        avatar = player.PlayerAvatar(Gen2MapLocation(24, 3, "Route29"), (17, 4), "Left", "walking", False)
        moving = replace(avatar, is_moving=True)
        moved = replace(avatar, local_coordinates=(16, 4))
        samples = iter([avatar, replace(avatar), moving, moved, None, None])
        clients = [object()]
        cache = context.state_cache
        cache.game_state = GameState.OVERWORLD

        def tick(_):
            try:
                value = next(samples)
            except StopIteration:
                clients.clear()
                return
            # A reset can reuse a frame number. Events must follow values.
            cache.reset()
            cache.game_state = GameState.OVERWORLD
            cache.player_avatar = value

        topics = dict.fromkeys(stream.DataSubscription.all_names(), 0)
        topics.update(PlayerAvatar=1, MapTile=1, Map=1)
        with (
            patch.object(context, "stats", SimpleNamespace(last_encounter=None, current_shiny_phase=None)),
            patch.object(stream, "subscribers", clients),
            patch.object(stream, "subscriptions", topics),
            patch.object(stream, "work_queue"),
            patch.object(stream, "submit_to_work_queue", side_effect=lambda fn: SimpleNamespace(result=fn)),
            patch.object(stream.gb_info, "get_map_dict", return_value={"map": {}, "tiles": []}) as read_map,
            patch.object(stream, "send_message") as send,
            patch.object(stream, "sleep", tick),
            patch.object(stream.console, "print_exception") as errors,
        ):
            stream.run_watcher()
            errors.assert_not_called()
        events = [
            call.kwargs["data"] for call in send.call_args_list if call.args[0] == stream.DataSubscription.PlayerAvatar
        ]
        self.assertEqual(events, [avatar.to_dict(), moving.to_dict(), moved.to_dict(), None])
        tiles = [call.kwargs["data"] for call in send.call_args_list if call.args[0] == stream.DataSubscription.MapTile]
        self.assertEqual(tiles, [(17, 4), (16, 4)])
        read_map.assert_called_once_with(24, 3)
        maps = [call.kwargs["data"] for call in send.call_args_list if call.args[0] == stream.DataSubscription.Map]
        self.assertEqual(maps, [{"map": {}, "tiles": [], "player_position": (17, 4)}])

    def test_rich_presence_reads_location_without_an_http_client(self):
        from modules import discord

        avatar = player.PlayerAvatar(Gen2MapLocation(24, 3, "Route29"), (17, 4), "Left", "walking", False)
        self.rom.short_game_name = "Crystal"
        for value, location in ((None, "N/A"), (avatar, "Route 29")):
            with (
                patch.object(discord, "Presence") as presence,
                patch("modules.main.submit_to_work_queue") as submit,
                patch.object(discord.time, "sleep", side_effect=StopIteration),
                self.assertRaises(StopIteration),
            ):
                submit.return_value.result.return_value = value
                discord.discord_rich_presence_loop()
            submit.assert_called_once_with(player.get_player_avatar)
            self.assertEqual(presence.return_value.update.call_args.kwargs["state"], f"{location} | Crystal")
