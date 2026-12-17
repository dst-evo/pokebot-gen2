These symbol tables come from pret's disassemblies of [Pokémon Crystal](https://github.com/pret/pokecrystal)
(`make crystal`, `make crystal11` and `make crystal_au` produce one `.sym` file each),
[Pokémon Gold and Silver](https://github.com/pret/pokegold) (`make gold silver`),
[Pokémon Yellow](https://github.com/pret/pokeyellow) and [Pokémon Red and Blue](https://github.com/pret/pokered).

| File                  | ROM                          |
|-----------------------|------------------------------|
| `pokecrystal.sym`     | Pokémon Crystal 1.0 (US/EU)  |
| `pokecrystal11.sym`   | Pokémon Crystal 1.1 (US/EU)  |
| `pokecrystal_au.sym`  | Pokémon Crystal (Australia)  |
| `pokegold.sym`        | Pokémon Gold (US/EU)         |
| `pokesilver.sym`      | Pokémon Silver (US/EU)       |
| `pokeyellow.sym`      | Pokémon Yellow (US/EU)       |
| `pokered.sym`         | Pokémon Red (US/EU)          |
| `pokeblue.sym`        | Pokémon Blue (US/EU)         |

Format of the symbol tables (`bank:address name`, with no sizes):
```
00:0008 FarCall
---
00      - ROM or RAM bank (base 16)
0008    - address within the Game Boy's memory map (base 16)
...     - name of the symbol
```

The Gen 3 tables (Emerald, Ruby, Sapphire, FireRed, LeafGreen), their patches and the script that downloaded them
have been removed from this fork. They are still in [upstream](https://github.com/40Cakes/pokebot-gen3/tree/main/modules/data/symbols).
