🏠 [Wiki Home](../Readme.md)

# 🔁 Time Capsule

`trade.py` swaps one party member from an English Gen 1 profile with one from an English Gen 2 profile. It runs two linked games in a separate process. The bot's existing `.pk1` export is still available independently.

## Prepare the games

1. Get the Pokédex in Red, Blue or Yellow. Save **in the game** inside a Pokémon Center with a Cable Club counter.
2. In Gen 2, meet Bill at the Ecruteak Pokémon Center and wait until the Time Capsule opens on a later day. Save in a Pokémon Center, ideally upstairs at the rightmost counter.
3. Check the **whole** Gen 2 party. Remove Eggs, species introduced in Gen 2, moves introduced in Gen 2 and all mail. Remove held items you want to keep. Choose a return Pokémon you can part with. Avoid trade evolutions because a species change will fail verification.
4. Fully close both profiles. The command uses the last in-game battery saves, so any progress available only in an emulator save state will not be part of the trade. Keep other emulators and older bot versions closed throughout.

## Run and verify

From the repository root, with the bot's Python environment active, try a dry run first. Replace the profile names and **one-based** party slots. This example sends the first Pokémon in Yellow and the second in Crystal.

```sh
python trade.py --from yellow --to crystal --offer 1 --return-slot 2
```

Check the species numbers, DVs and shiny indicators in the output. The dry run performs a complete trade on copies and leaves both saves and resume states in place. Repeat with `--apply` to run the checks again and install the new saves.

```sh
python trade.py --from yellow --to crystal --offer 1 --return-slot 2 --apply
```

The command locks both profiles and loads separate in-memory copies of `current_save.sav`. Each game walks to its counter, saves through the clerk and enters the trade room. Before confirming, both games must show the requested selections and matching parties received over the link. The games save the trade. Gen 1 leaves with RESET and Gen 2 saves again outside the room.

Two fresh emulator cores must then load the battery images and reach the overworld. Verification covers both complete parties in order, including species, original trainer ID, experience, moves and DVs. Each offered Pokémon must be identifiable exactly once across those parties. DVs determine shininess. Indistinguishable offers, unexpected evolutions, timeouts and changed original files prevent installation. The check does not search PC boxes.

## Backups and recovery

On a successful `--apply`, each profile retains its old battery save and any old `current_state.ss1` in `backups/before_time_capsule_<timestamp>/`. Both backup folders have the same timestamp. Start the bot from the new battery save. Loading an old state would undo one side of the trade.

The operating system can replace one file atomically at a time. If the second update fails, the command attempts to roll back the first. A crash in the middle can leave a `.time-capsule-pending` file. Both the bot and the command refuse to open a marked profile. Keep both games closed, read the file for the paired backup locations and restore both original saves and any archived resume states before removing the pending files. An empty `.profile.lock` file is harmless. Its operating-system lock expires automatically when the process closes.

## Link timing and coverage

The experiment used two local mGBA Game Boy cores and disposable English game saves. A Yellow-to-Crystal trial swapped a shiny Pikachu (DVs `2AAA`) for Dragonite in 6,794 linked frames and 1,899 serial transfers. Both new batteries loaded successfully with the expected parties. The Gen 2 battery retained its clock record. Red and Blue also completed swaps into Crystal. A separate trial used slot six in two full parties. Gold and Silver use the same path but have not been verified end to end.

The timing sweep varied how many mGBA `runLoop` calls the first core made before the second caught up. Whole frames failed. Batches of 1, 2, 4–10, 12 and 16 calls completed and verified. Among 17–32, 64 and 128, only 28 completed that trial. Other sizes timed out or produced inconsistent party data. This is not a reliable cutoff. The command uses **one event at a time** and always checks both batteries before installation.

Run the ROM-free checks with `python -m unittest tests.test_time_capsule`. The serial-driver and bot integration tests require the bot's mGBA bindings.
