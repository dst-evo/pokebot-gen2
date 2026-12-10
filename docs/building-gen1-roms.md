# Building clean Pokémon Yellow, Red and Blue ROMs from pret

The bot only accepts known-good dumps (see `GB_ROMS` in `modules/roms.py`). If you don't have
one, you can build byte-identical ROMs from the [pret/pokeyellow](https://github.com/pret/pokeyellow)
and [pret/pokered](https://github.com/pret/pokered) disassemblies, the same way as
[Crystal](building-crystal-rom.md). Both pin **rgbds 1.0.4**, so the tools from the Crystal build
can be reused.

## Windows without WSL (portable tools)

With `build/tools/rgbds` and `build/tools/w64devkit` set up as described in
[the Crystal guide](building-crystal-rom.md), run this from Git Bash:

```bash
git clone https://github.com/pret/pokeyellow.git build/pokeyellow
cd build/pokeyellow
export PATH="$PWD/../tools/w64devkit/bin:$PWD/../tools/rgbds:$PATH"
make -j8 yellow
sha1sum pokeyellow.gbc
```

For Red and Blue:

```bash
git clone https://github.com/pret/pokered.git build/pokered
cd build/pokered
export PATH="$PWD/../tools/w64devkit/bin:$PWD/../tools/rgbds:$PATH"
make -j8 red blue
sha1sum pokered.gbc pokeblue.gbc
```

Check the hashes, then copy the ROMs into `roms/`:

| File             | Game                         | SHA1                                       |
|------------------|------------------------------|--------------------------------------------|
| `pokeyellow.gbc` | Pokémon Yellow (US/EU)       | `cc7d03262ebfaf2f06772c1a480c7d9d5f4a38e1` |
| `pokered.gbc`    | Pokémon Red (US/EU)          | `ea9bcae617fdf159b045185467ae58b2e4a48b9a` |
| `pokeblue.gbc`   | Pokémon Blue (US/EU)         | `d7037c83e1ae5b39bde3c30787637ba1d4c48ce2` |

On Linux, macOS or WSL, follow the repositories' own `INSTALL.md` instead.
