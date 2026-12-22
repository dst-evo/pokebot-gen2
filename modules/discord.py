import asyncio
import time
from asyncio import Queue, set_event_loop, new_event_loop, AbstractEventLoop
from dataclasses import dataclass
from json import JSONDecodeError
from pathlib import Path

from discord_webhook import DiscordEmbed, DiscordWebhook
from pypresence import Presence
from requests.exceptions import RequestException

from modules.console import console
from modules.context import context
from modules.version import pokebot_name, pokebot_version

_event_loop: AbstractEventLoop | None = None
_message_queue: Queue["DiscordMessage"] = Queue()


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
    webhook_url: str = None
    content: str = None
    image: Path = None
    embed: DiscordMessageEmbed | None = None
    delay: int | None = None


def discord_send(message: DiscordMessage) -> None:
    if not message.webhook_url and not context.config.discord.global_webhook_url:
        return
    elif not message.webhook_url:
        message.webhook_url = context.config.discord.global_webhook_url

    if message.delay is None:
        message.delay = context.config.discord.delay

    asyncio.run_coroutine_threadsafe(_message_queue.put(message), _event_loop)


async def _process_message(message: DiscordMessage) -> None:
    webhook = DiscordWebhook(url=message.webhook_url, content=message.content, timeout=10, rate_limit_retry=True)

    # If one of the image files do not yet exist (which can happen as things like the
    # encounter GIF or the TCG cards are generated in a separate thread) delay
    # processing the message for a bit to allow those threads to catch up.
    # This will wait up to 5 seconds. If the image does not exist after that, it will
    # proceed without it.
    allowed_wait_time_in_seconds = 5

    async def wait_for_image_file_to_exist(image_file: Path) -> bool:
        nonlocal allowed_wait_time_in_seconds
        while (not image_file.exists() or image_file.stat().st_size == 0) and allowed_wait_time_in_seconds > 0:
            await asyncio.sleep(0.5)
            allowed_wait_time_in_seconds -= 0.5

        if not image_file.exists():
            console.print(
                f"[bold red]Discord Warning:[/] [red]The image file {str(image_file)} does not exist. Sending the message without that image.[/]"
            )
            return False
        else:
            return True

    if message.image is not None:
        if await wait_for_image_file_to_exist(message.image):
            with message.image.open("rb") as file:
                webhook.add_file(file=file.read(), filename=message.image.name)

    if message.embed is not None:
        embed = DiscordEmbed(title=message.embed.title, color=message.embed.colour)

        if message.embed.description:
            embed.description = message.embed.description

        if message.embed.fields is not None:
            for key, value in message.embed.fields.items():
                embed.add_embed_field(name=key, value=value, inline=False)

        if message.embed.thumbnail is not None:
            filename = "thumb.gif" if message.embed.thumbnail.name.endswith(".gif") else "thumb.png"
            if await wait_for_image_file_to_exist(message.embed.thumbnail):
                with message.embed.thumbnail.open("rb") as file:
                    webhook.add_file(file=file.read(), filename=filename)
                embed.set_thumbnail(url=f"attachment://{filename}")

        if message.embed.image is not None:
            filename = "embed.gif" if message.embed.image.name.endswith(".gif") else "embed.png"
            if await wait_for_image_file_to_exist(message.embed.image):
                with message.embed.image.open("rb") as file:
                    webhook.add_file(file=file.read(), filename=filename)
                embed.set_image(url=f"attachment://{filename}")

        if message.embed.footer:
            embed.set_footer(text=message.embed.footer)
        else:
            embed.set_footer(
                text=f"ID: {context.config.discord.bot_id} | {context.rom.game_name}\n{pokebot_name} {pokebot_version}"
            )

        embed.set_timestamp()
        webhook.add_embed(embed)

    if message.delay is not None and message.delay > 0:
        await asyncio.sleep(message.delay)

    # If sending the webhook doesn't succeed, we will try again two more times.
    # HTTP 429 (rate limited) is already waited out inside `execute()` (`rate_limit_retry=True`).
    max_attempts = 3
    tries_remaining = max_attempts
    while tries_remaining > 0:
        try:
            response = webhook.execute()
            if response.status_code < 400:
                return
            if response.status_code < 500 and response.status_code != 429:
                # A client error (deleted webhook, bad token, malformed payload) will not go
                # away by sending the same request again.
                console.print(
                    f"[bold red]Discord Warning:[/] [red]Discord refused the message (HTTP {response.status_code}). Check the webhook URL in discord.yml.[/]"
                )
                return
        except (RequestException, JSONDecodeError):
            # The `JSONDecodeError` needs to be handled because the `discord-webhook`
            # library still passes the response content into `json.loads()` even if
            # the response code looks like an error.
            pass

        tries_remaining -= 1
        if tries_remaining > 0:
            await asyncio.sleep(5.0)

    console.print(
        f"[bold red]Discord Warning:[/] [red]Could not send the message to Discord after {max_attempts} attempts.[/]"
    )


def discord_rich_presence_loop() -> None:
    from modules.main import submit_to_work_queue
    from modules.player import get_player_avatar

    rpc = Presence("1125400717054713866")
    rpc.connect()
    start = time.time()

    # The Gen 3 bot showed the box legendary; there are no Game Boy images in the Discord app yet.
    large_image = None

    while True:
        location = "N/A"
        try:
            # Rich Presence may be the only consumer when HTTP is disabled.
            avatar = submit_to_work_queue(get_player_avatar).result(timeout=2)
            if avatar is not None:
                location = avatar.map_location.name.replace("_", " ").title()
        except Exception:
            # A paused emulator may not service the work queue before the timeout.
            pass

        details = []

        try:
            global_stats = context.stats.get_global_stats()
            total_encounters = global_stats.totals.total_encounters
            shiny_encounters = global_stats.totals.shiny_encounters
            details.append(f"{total_encounters:,} ({shiny_encounters:,}✨)")
        except:
            pass

        try:
            encounter_rate = context.stats.encounter_rate
            details.append(f"{encounter_rate:,}/h")
        except:
            pass

        try:
            current_fps = context.emulator.get_current_fps()
            if current_fps > 0:
                details.append(f"{current_fps:,}fps ({current_fps / 59.727500569606:0.1f}×)")
        except:
            pass

        try:
            rpc.update(
                state=f"{location} | {context.rom.short_game_name}",
                details=" | ".join(details),
                large_image=large_image,
                start=int(start),
                buttons=[{"label": "⏬ Download PokéBot Gen3", "url": "https://github.com/40Cakes/pokebot-gen3"}],
            )
        except Exception as error:
            console.print(f"[yellow]Setting Discord Rich Presence failed:[/] {str(error)}")

        time.sleep(15)


async def _handle_message_queue() -> None:
    while True:
        message = await _message_queue.get()
        try:
            await _process_message(message)
        except Exception as error:
            # The message includes a webhook URL and can contain non-serialisable attachments.
            console.print(f"[red]Discord message failed ({type(error).__name__}). Continuing with the queue.[/]")
        finally:
            _message_queue.task_done()


def discord_message_thread() -> None:
    global _event_loop

    _event_loop = new_event_loop()
    set_event_loop(_event_loop)

    _event_loop.create_task(_handle_message_queue())
    _event_loop.run_forever()
