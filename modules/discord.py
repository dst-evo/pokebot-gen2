import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Callable

from discord_webhook import DiscordEmbed, DiscordWebhook
from pypresence import Presence

from modules.console import console
from modules.context import context
from modules.discord_sender import DiscordSender
from modules.shutdown import on_shutdown
from modules.version import pokebot_name, pokebot_version

if TYPE_CHECKING:
    from requests import Response

# How long Discord may take to accept a connection, and to answer.
TIMEOUT = 10

RICH_PRESENCE_INTERVAL = 15
RICH_PRESENCE_LONGEST_BREAK = 300


@dataclass
class DiscordMessageEmbed:
    title: str | None = None
    description: str | None = None
    fields: dict[str, str] | None = None
    thumbnail: Path | None = None
    image: Path | None = None
    footer: str | None = None
    colour: str = "FFFFFF"


@dataclass
class DiscordMessage:
    webhook_url: str = field(default=None, repr=False)
    content: str = None
    image: Path = None
    embed: DiscordMessageEmbed | None = None
    delay: int | None = None
    # Goes out before all others, and is tried until it has been sent.
    is_urgent: bool = False
    on_delivered: Callable[[], None] | None = None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def has_all_pictures(self) -> bool:
        """Some, such as the GIF of an encounter, are still being written when the message is created."""
        pictures = [self.image]
        if self.embed is not None:
            pictures += [self.embed.thumbnail, self.embed.image]
        return all(_is_readable(picture) for picture in pictures if picture is not None)


def discord_send(message: DiscordMessage) -> None:
    """Can be called at any time and from any thread. Nothing is sent if there is no webhook for the message."""
    message.webhook_url = message.webhook_url or context.config.discord.global_webhook_url
    if not message.webhook_url:
        return
    if message.delay is None:
        message.delay = 0 if message.is_urgent else context.config.discord.delay
    discord_sender.send(message)


def send_alert(text: str, on_delivered: Callable[[], None] | None = None) -> bool:
    """:return: False if alerts are off or there is no webhook for them."""
    settings = context.config.discord.bot_stopped
    url = settings.webhook_url or context.config.discord.global_webhook_url
    if not settings.enable or not url:
        return False
    ping = {"role": f"\n📢 <@&{settings.ping_id}>", "user": f"\n📢 <@{settings.ping_id}>"}.get(settings.ping_mode, "")
    discord_send(
        DiscordMessage(webhook_url=url, content=f"{text}{ping}"[:2000], is_urgent=True, on_delivered=on_delivered)
    )
    return True


def _is_readable(picture: Path) -> bool:
    try:
        return picture.stat().st_size > 0
    except OSError:
        return False


def _post_message(message: DiscordMessage) -> "Response":
    """
    Sends a message once. The webhook object is only good for one try, as it forgets its files.

    This does not use its `execute()`, which can wait for hours if there is a rate limit, and fails on answers that
    are not JSON, such as those of a proxy.
    """
    webhook = DiscordWebhook(url=message.webhook_url, content=message.content, timeout=TIMEOUT)

    def add_picture(picture: Path | None, name: str | None = None) -> str | None:
        if picture is None:
            return None
        name = f"{name}{'.gif' if picture.suffix == '.gif' else '.png'}" if name else picture.name
        try:
            webhook.add_file(file=picture.read_bytes(), filename=name)
        except OSError:
            console.print(f"[bold red]Discord Warning:[/] [red]{picture} can't be read, so it is not sent.[/]")
            return None
        return f"attachment://{name}"

    add_picture(message.image)
    if message.embed is not None:
        embed = DiscordEmbed(title=message.embed.title, color=message.embed.colour)
        if message.embed.description:
            embed.description = message.embed.description
        for key, value in (message.embed.fields or {}).items():
            embed.add_embed_field(name=key, value=value, inline=False)
        if (thumbnail := add_picture(message.embed.thumbnail, "thumb")) is not None:
            embed.set_thumbnail(url=thumbnail)
        if (image := add_picture(message.embed.image, "embed")) is not None:
            embed.set_image(url=image)
        embed.set_footer(
            text=message.embed.footer
            or f"ID: {context.config.discord.bot_id} | {context.rom.game_name}\n{pokebot_name} {pokebot_version}"
        )
        embed.set_timestamp(message.created_at)
        webhook.add_embed(embed)
    return webhook.api_post_request()


discord_sender = DiscordSender(_post_message)
on_shutdown("Discord", discord_sender.close)


def discord_rich_presence_loop(stop: Event) -> None:
    """Shows what the bot does in the user's Discord profile, whenever Discord runs on this computer."""
    from modules.main import submit_to_work_queue
    from modules.player import get_player_avatar

    rpc: Presence | None = None
    pause = RICH_PRESENCE_INTERVAL
    start = time.time()

    # The Gen 3 bot showed the box legendary; there are no Game Boy images in the Discord app yet.
    large_image = None

    while not stop.is_set():
        location = "N/A"
        try:
            # Rich Presence may be the only consumer when HTTP is disabled.
            avatar = submit_to_work_queue(get_player_avatar).result(timeout=2)
            if avatar is not None:
                location = avatar.map_location.name.replace("_", " ").title()
        except Exception:
            # A paused emulator may not service the work queue before the timeout.
            pass

        # Each of these is left out while it is not known, such as before the game has started.
        details = []

        try:
            global_stats = context.stats.get_global_stats()
            total_encounters = global_stats.totals.total_encounters
            shiny_encounters = global_stats.totals.shiny_encounters
            details.append(f"{total_encounters:,} ({shiny_encounters:,}✨)")
        except Exception:
            pass

        try:
            encounter_rate = context.stats.encounter_rate
            details.append(f"{encounter_rate:,}/h")
        except Exception:
            pass

        try:
            current_fps = context.emulator.get_current_fps()
            if current_fps > 0:
                details.append(f"{current_fps:,}fps ({current_fps / 59.727500569606:0.1f}×)")
        except Exception:
            pass

        try:
            if rpc is None:
                # A new one each time, as the old one can't be connected again.
                rpc = Presence("1125400717054713866")
                rpc.connect()
            rpc.update(
                state=f"{location} | {context.rom.short_game_name}",
                details=" | ".join(details),
                large_image=large_image,
                start=int(start),
                buttons=[{"label": "⏬ Download PokéBot Gen2", "url": "https://github.com/dst-evo/pokebot-gen2"}],
            )
            pause = RICH_PRESENCE_INTERVAL
        except Exception as error:
            if pause == RICH_PRESENCE_INTERVAL:
                console.print(f"[yellow]Discord Rich Presence is not available right now:[/] {type(error).__name__}")
            _close_quietly(rpc)
            rpc = None
            pause = min(RICH_PRESENCE_LONGEST_BREAK, pause * 2)

        stop.wait(pause)
    _close_quietly(rpc)


def _close_quietly(rpc: Presence | None) -> None:
    if rpc is None:
        return
    try:
        if rpc.sock_writer is not None:
            rpc.sock_writer.close()
        rpc.loop.close()
    except Exception:
        # It is of no use any more anyway.
        pass
