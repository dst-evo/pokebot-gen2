🏠 [Wiki Home](../Readme.md)

# 🎮 Default Key Mappings

The emulator is controlled with these keys. Change them in
[`profiles/keys.yml`](../../modules/config/templates/keys.yml).

## Controlling the Game Boy

The section in `keys.yml` is still called `gba`, because the bot comes from the Game Boy Advance version.

- **Arrow keys** = D-pad
- **X** = A button
- **Z** = B button
- **Enter/Return** = Start
- **Backspace** = Select

The Game Boy has no L and R buttons, so the `L` (**A**) and `R` (**S**) keys do nothing in these games.

## Controlling the emulator

- **Plus** and **minus** zoom in and out.
- **V** turns the video output on and off. Off is faster.
- **B** turns the sound on and off.
- **0** runs the emulator unthrottled, as fast as your CPU allows.
- **1** to **7** set the speed to 1×, 2×, 3×, 4×, 8×, 16× or 32×.
- **Ctrl+R** resets the game, like switching the Game Boy off and on.
- **Ctrl+S** makes a save state in the profile's `states/` folder.
- **Ctrl+L** opens a window to load an earlier save state.
- **F12** saves a screenshot into the profile's `screenshots/` folder.
- **Ctrl+Q** closes the bot.

## Controlling the bot

- **Tab** switches between Manual mode and the last mode you used.
- **Ctrl+C** reloads the config files.
- **Ctrl+P** turns on stepping mode, where you advance one frame at a time. It is meant for bot development.
