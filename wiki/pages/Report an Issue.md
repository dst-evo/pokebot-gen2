🏠 [Wiki Home](../Readme.md)

# 🆘 Reporting an Issue

1. Read the wiki page for the bot mode or config file you're having trouble with, and check that you followed every
   step. [Bot Modes](Bot%20Modes.md) lists what each mode needs before it starts.
2. If it still doesn't work, open an issue in the
   [PokéBot Gen2 repository](https://github.com/dst-evo/pokebot-gen2/issues).

Please include:

- The game and revision (for example Crystal 1.1 or Yellow), the bot mode, and where the player stands.
- The console output, or a screenshot of it, including any error message.
- The config file involved. **Remove `webhook_url` values and passwords first**, since anyone who has them can post
  to your Discord channel or control OBS.
- What you expected, and what the bot did instead. A short screen recording helps a lot.
- If the bot got stuck in a particular spot, the save state from `profiles/<profile name>/states/` (or the
  `current_state.ss1`), so the problem can be reproduced.

This bot is a fork of [40Cakes' PokéBot](https://github.com/40Cakes/pokebot-gen3). Please don't take Gen 1 or
Gen 2 questions to their Discord; they support the Gen 3 bot.
