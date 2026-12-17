# Building a clean Pokémon Crystal ROM from pret/pokecrystal

The bot only accepts known-good dumps (see `GB_ROMS` in `modules/roms.py`). If you don't have
one, you can build a byte-identical Crystal ROM from the
[pret/pokecrystal](https://github.com/pret/pokecrystal) disassembly. The build also writes the
matching `.sym` file, which is the same as `modules/data/symbols/pokecrystal.sym`.

## Windows without WSL (portable tools)

Everything goes into `build/`, which is ignored by git.

1. Download [`rgbds-win64.zip` v1.0.4](https://github.com/gbdev/rgbds/releases/tag/v1.0.4) (the
   version pokecrystal pins in `.rgbds-version`) and unzip it to `build/tools/rgbds/`.
2. Download [`w64devkit-x64-*.7z.exe`](https://github.com/skeeto/w64devkit/releases) (portable
   gcc + make) and extract it with `w64devkit-x64-*.7z.exe -y -o"build\tools"`.
3. Clone and build from Git Bash:

   ```bash
   git clone https://github.com/pret/pokecrystal.git build/pokecrystal
   cd build/pokecrystal
   export PATH="$PWD/../tools/w64devkit/bin:$PWD/../tools/rgbds:$PATH"
   make -j8 crystal crystal11
   sha1sum pokecrystal.gbc pokecrystal11.gbc
   ```

4. Check the hashes:
   - `pokecrystal.gbc` (Crystal 1.0, US/EU): `f4cd194bdee0d04ca4eac29e09b8e4e9d818c133`
   - `pokecrystal11.gbc` (Crystal 1.1): `f2f52230b536214ef7c9924f483392993e226cfb`

5. Copy the ROM into `roms/`. Save files (`.sav`) from 1.0 and 1.1 work with either revision.

On Linux, macOS or WSL, follow pokecrystal's own `INSTALL.md` instead.
