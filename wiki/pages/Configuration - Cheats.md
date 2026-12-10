🏠 [Wiki Home](../Readme.md)

# 💎 Cheats Config

[`profiles/cheats.yml`](../../modules/config/templates/cheats.yml)

Neither setting in this file has an effect in the Game Boy games. Both come from the Gen 3 bot:

`random_soft_reset_rng` - in Gen 3, made soft resets jump to an unused RNG value instead of waiting for one. The Game
Boy Soft Resets and Rock Smash modes always vary their timing and skip RNG states they have already used, without
this setting (see [Bot Modes](Bot%20Modes.md#-soft-resets)).

`faster_pickup` - in Gen 3, read Pickup items from memory instead of the party menu. Gen 1 and Gen 2 have no Pickup.
