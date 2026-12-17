# Building clean Pokémon Gold and Silver ROMs from pret

The bot only accepts known-good dumps (see `GB_ROMS` in `modules/roms.py`). If you don't have
one, you can build byte-identical Gold and Silver ROMs from the
[pret/pokegold](https://github.com/pret/pokegold) disassembly, the same way as
[Crystal](building-crystal-rom.md). It pins **rgbds 1.0.4**, so the tools from the Crystal build
can be reused. The build also writes `pokegold.sym` and `pokesilver.sym`, which are the same as the
files in `modules/data/symbols/`.

## Windows without WSL (portable tools)

With `build/tools/rgbds` and `build/tools/w64devkit` set up as described in
[the Crystal guide](building-crystal-rom.md), run this from Git Bash:

```bash
git clone https://github.com/pret/pokegold.git build/pokegold
cd build/pokegold
export PATH="$PWD/../tools/w64devkit/bin:$PWD/../tools/rgbds:$PATH"
make -j8 gold silver
sha1sum pokegold.gbc pokesilver.gbc
```

Check the hashes, then copy the ROMs into `roms/`:

| File             | Game                    | SHA1                                       |
|------------------|-------------------------|--------------------------------------------|
| `pokegold.gbc`   | Pokémon Gold (US/EU)    | `d8b8a3600a465308c9953dfa04f0081c05bdcb94` |
| `pokesilver.gbc` | Pokémon Silver (US/EU)  | `49b163f7e57702bc939d642a18f591de55d92dae` |

On Linux, macOS or WSL, follow pokegold's own `INSTALL.md` instead.
