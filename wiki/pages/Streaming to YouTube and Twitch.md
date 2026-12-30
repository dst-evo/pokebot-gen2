🏠 [Wiki Home](../Readme.md)

# 🔴 Streaming to YouTube and Twitch

[`profiles/stream.yml`](../../modules/config/templates/stream.yml)

The bot can stream by itself, without OBS and without a second computer. It hands the game's screen to
[ffmpeg](https://ffmpeg.org/), which encodes it and sends it to YouTube, Twitch, both, or into a file. It also
works headless.

What the stream shows:

- The game with the [stream overlay](Configuration%20-%20OBS.md#what-viewers-see) around it, the same page as in
  OBS. It is updated once a second.
- Or, with `overlay: false`, the game on a background colour or a picture of your own.
- The game's sound, also when the bot itself runs without audio (`--no-audio`, or no sound device). Above 1× speed it
  is faster and higher, and unthrottled there is none. On Windows, or with `sound: false`, the stream has a silent
  track instead.

Viewers see what the bot does: at 8× speed the stream shows the newest frame at each step, and when you take
control on the dashboard's [Play page](Encounter%20Dashboard.md), they see you play.

The computer renders the overlay in a browser and encodes the video next to the bot, so it needs CPU and memory to
spare. [Try it out](#2-try-it-out-first) before you go live.

## 1. Set up the bot

1. Install ffmpeg (Linux: `sudo apt install ffmpeg`, otherwise [ffmpeg.org](https://ffmpeg.org/download.html)).
2. For the overlay, install Chromium (`sudo apt install chromium`; an installed Google Chrome works too) and leave
   the bot's [HTTP server](Configuration%20-%20HTTP%20Server.md) on. The overlay needs Linux or macOS. On Windows,
   set `overlay: false` or stream with [OBS](Configuration%20-%20OBS.md).
3. For the overlay's Pokémon font, see [Pokémon font](Configuration%20-%20OBS.md#pokémon-font). It has to be on the
   machine the bot runs on.
4. Choose where the stream goes in `profiles/stream.yml`:

   ```yaml
   destinations:
     - youtube
     - twitch
   ```

5. Put each stream key into its own file with only the key in it:

   ```bash
   (umask 077; cat > profiles/_stream_key)          # YouTube: paste the key, Enter, Ctrl+D
   (umask 077; cat > profiles/_stream_key_twitch)   # Twitch
   ```

   The keys are not in `stream.yml` on purpose: the dashboard's config editor shows the `.yml` files. The bot
   writes `****` instead of a key in everything it shows or logs.

## 2. Try it out first

Record into a file. Nothing goes live, and you see whether the computer is fast enough:

1. In `stream.yml`, set only a file name ending in `.flv` as the destination, and restart the bot:

   ```yaml
   destinations:
     - /tmp/test-stream.flv
   ```

2. Start the stream, wait five minutes, look at its state, and stop it:

   ```bash
   curl -s -X POST http://127.0.0.1:8888/stream_output -H 'Content-Type: application/json' -H 'X-Pokebot: 1' -d '{"enable": true}'
   curl -s http://127.0.0.1:8888/stream_output
   curl -s -X POST http://127.0.0.1:8888/stream_output -H 'Content-Type: application/json' -H 'X-Pokebot: 1' -d '{"enable": false}'
   ```

3. Open the file in VLC. Its length should match the time you recorded. In the meantime, check that the bot kept its
   speed on the dashboard, and that it did not say **"ffmpeg can't keep up"**.

If it is too slow, change one thing at a time: `encoder_preset: superfast` (then `ultrafast`), `resolution: 720p`,
a lower `fps`, and last `overlay: false`. Each start of the stream records into a new file (`test-stream.flv`,
`test-stream-2.flv`, ...), so nothing is overwritten.

## 3. Set up YouTube

1. Turn on live streaming for your channel in [YouTube Studio](https://studio.youtube.com) (**Create** > **Go
   live**). The first time, this can take up to 24 hours.
2. In **Go live** > **Stream**, copy the **stream key**. A reusable key (the default) stays the same for every
   stream.
3. Turn **Auto-start** on, so YouTube goes live as soon as it gets the stream. Turn **Auto-stop** off, so that a
   restart of the bot doesn't end the broadcast.
4. YouTube only keeps a recording of streams up to 12 hours long.

## 4. Set up Twitch

1. Copy the **primary stream key** in Twitch's Creator Dashboard, under **Settings** > **Stream**.
2. Twitch goes live as soon as it gets the stream. There is no separate button.
3. Twitch ends a broadcast after 48 hours. The bot connects again when that happens.
4. Twitch allows streaming to YouTube at the same time, as long as the picture on Twitch is not worse. The bot sends
   the same picture to both. Read Twitch's simulcasting guidelines for the rest, such as links and chat.

With two destinations, the stream is encoded once but uploaded twice: at the default `video_bitrate`, that is a bit
over 9 Mbit/s. If one of them fails, the other goes on, and the bot connects the failed one again every 5 seconds.

## 5. Settings (`stream.yml`)

| Setting                | Default       | What it does |
|------------------------|---------------|--------------|
| `enable`               | `false`       | Start streaming when the bot starts |
| `destinations`         | `youtube`     | A list of `youtube`, `twitch`, `rtmp://` or `rtmps://` URLs, or file names ending in `.flv`. `{stream_key}` in a URL is replaced by the key in `profiles/_stream_key_custom`. Don't write a key into the URL itself: it would show on the dashboard and in the messages. |
| `overlay`              | `true`        | Show the stream overlay around the game |
| `sound`                | `true`        | Send the game's sound (Linux and macOS). Otherwise the stream has a silent track. |
| `fps`                  | `30`          | Frames per second (1-60). 30 is plenty and costs half the CPU of 60. |
| `resolution`           | `1080p`       | `1080p` (1920×1080) or `720p` (1280×720). The overlay's small text is sharper at 1080p. |
| `game_position`        | `left`        | Without the overlay: `left`, `center` or `right` |
| `background_color`     | `#101418`     | Without the overlay: the background, as `#RRGGBB` |
| `background_image`     | `""`          | Without the overlay: a PNG or JPG under the game. Relative paths start in `profiles/`. |
| `video_bitrate`        | `4500`        | kbit/s. Twitch takes up to 6000. |
| `encoder_preset`       | `veryfast`    | x264's speed, `ultrafast` to `medium`. Faster presets use less CPU, but need more bitrate for the same picture. |

`stream.yml` can be edited on the dashboard's **Settings** page like the other config files. The bot reads it when
it starts, so restart the bot after changing it.

## 6. Starting at a set time

Start and stop the stream with the `curl` commands from step 2. To go live and start hunting at a set time, for
example at midnight on New Year's Day, schedule both with `systemd-run`. The times are the machine's local time.

```bash
# The stream goes live a minute before midnight ...
sudo systemd-run --on-calendar='2026-12-31 23:59:00' --timer-property=AccuracySec=1s \
  curl -s -X POST http://127.0.0.1:8888/stream_output -H 'Content-Type: application/json' -H 'X-Pokebot: 1' -d '{"enable": true}'

# ... and the hunt starts at midnight (pick your mode and speed)
sudo systemd-run --on-calendar='2027-01-01 00:00:00' --timer-property=AccuracySec=1s \
  curl -s -X POST http://127.0.0.1:8888/emulator -H 'Content-Type: application/json' -H 'X-Pokebot: 1' -d '{"bot_mode": "Spin", "emulation_speed": 1}'

# Check that both are waiting
systemctl list-timers --all | grep run-
```

These timers are gone after a reboot.

## When something goes wrong

- `GET /stream_output` shows the state (off, starting, live or retrying), the reason in `message`, and how
  often ffmpeg was restarted.
- If ffmpeg stops, the bot starts it again after 2 seconds, then 5, 10, 30 and every 60 seconds while it keeps
  failing. If the browser stops, it is started again the same way, and the stream shows the last overlay until then.
  The same happens once its memory has grown by more than 1000 MB. `overlay_browser` in `GET /stream_output`
  shows how old the overlay's newest picture is, and the browser's memory (on Linux).
- A recording goes on in a new file when ffmpeg had to be restarted. `destinations` in the state names the current one.
  Next to other destinations, a recording that fails (such as on a full disk) stops until the stream starts again.
- A recording that can't be created (such as in a missing folder) is left out, and the stream goes on with the other
  destinations. `message` names it, and it is tried again when ffmpeg starts the next time.
- With several destinations, the state stays `live` while one of them fails. `message` then names it for two
  minutes after the last error.
- **"The browser ended"** with a message about a sandbox: this Linux doesn't let that Chromium protect itself, which
  Ubuntu does with Chromium builds it doesn't know. Install Google Chrome or the system's own Chromium package.
- **YouTube says that the audio bitrate is too low**: that is the silent track (`sound: false`, Windows, or an
  unthrottled game). It does no harm.
- **YouTube reports a copyright claim**: it may recognise the game's music. Turn it off with `sound: false`.
- **"There is no stream key"**: the file named in the message is missing or empty.
- **YouTube says that it doesn't get enough video**: look at `pauses` and `longest_pause_seconds` in
  `GET /stream_output`. If they grow, the connection or the CPU can't keep up: use a network cable, or lower
  `video_bitrate` or `resolution`. Pauses of up to two seconds are caught up without losing sound.
- With `--no-video`, the bot turns video on while it streams, which costs some speed, and off again afterwards.
- Anyone who can run `ps` on the machine can see the stream keys in ffmpeg's command line. Don't stream from a
  machine you share with others.
