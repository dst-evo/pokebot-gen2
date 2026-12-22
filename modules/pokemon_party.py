from typing import Generator

from modules.context import context
from modules.memory import read_symbol, get_event_var
from modules.pokemon import Pokemon, Move, Species, Ability


class PartyPokemon(Pokemon):
    def __init__(self, data: bytes, index: int):
        super().__init__(data)
        self.index = index


class Party:
    def __init__(self, pokemon: list[PartyPokemon], active_index: int = 0):
        self.active_index = active_index
        self._pokemon = pokemon

    def __eq__(self, other):
        if isinstance(other, Party):
            return len(other._pokemon) == len(self._pokemon) and all(
                [other[n] == self[n] for n in range(len(self._pokemon))]
            )
        else:
            return NotImplemented

    def __ne__(self, other):
        if isinstance(other, Party):
            return len(other._pokemon) != len(self._pokemon) or any(
                [other[n] != self[n] for n in range(len(self._pokemon))]
            )
        else:
            return NotImplemented

    def __contains__(self, item):
        if isinstance(item, Pokemon):
            return item in self._pokemon
        elif isinstance(item, Species):
            return any([pokemon.species is item for pokemon in self._pokemon])
        else:
            return NotImplemented

    def __iter__(self) -> Generator[PartyPokemon, None, None]:
        yield from self._pokemon

    def __len__(self) -> int:
        return len(self._pokemon)

    def __getitem__(self, item: int | slice):
        return self._pokemon[item]

    @property
    def contains_eggs(self) -> bool:
        return any([pokemon.is_egg for pokemon in self._pokemon])

    @property
    def eggs(self) -> list[PartyPokemon]:
        return [pokemon for pokemon in self._pokemon if pokemon.is_egg]

    @property
    def non_eggs(self) -> list[PartyPokemon]:
        return [pokemon for pokemon in self._pokemon if not pokemon.is_egg]

    @property
    def non_fainted_pokemon(self) -> list[PartyPokemon]:
        return list(filter(lambda pokemon: not pokemon.is_egg and pokemon.current_hp > 0, self._pokemon))

    @property
    def first_non_fainted(self) -> PartyPokemon | None:
        non_fainted_pokemon = self.non_fainted_pokemon
        if len(non_fainted_pokemon) > 0:
            return self.non_fainted_pokemon[0]
        else:
            return None

    def has_pokemon_with_move(self, move: Move | str, with_pp_remaining: bool = False) -> bool:
        return any(pokemon.knows_move(move, with_pp_remaining) and not pokemon.is_egg for pokemon in self._pokemon)

    def first_pokemon_with_move(self, move: Move | str, with_pp_remaining: bool = False) -> PartyPokemon | None:
        for pokemon in self._pokemon:
            if not pokemon.is_egg and pokemon.knows_move(move, with_pp_remaining):
                return pokemon
        return None

    def has_pokemon_with_ability(self, ability: Ability | str) -> bool:
        ability_name = ability.name if isinstance(ability, Ability) else str(ability)
        return any(pokemon.ability.name == ability_name and not pokemon.is_egg for pokemon in self._pokemon)

    def first_pokemon_with_ability(self, ability: Ability | str) -> PartyPokemon | None:
        ability_name = ability.name if isinstance(ability, Ability) else str(ability)
        for pokemon in self._pokemon:
            if not pokemon.is_egg and pokemon.ability.name == ability_name:
                return pokemon
        return None

    def get_index_for_pokemon(self, pokemon: Pokemon) -> int:
        for party_index, party_pokemon in enumerate(self._pokemon):
            if pokemon.data[:4] == party_pokemon.data[:4]:
                return party_index
        raise RuntimeError("This Pokémon is not in the player's party.")

    def to_list(self) -> list[dict]:
        return [pokemon.to_dict() for pokemon in self._pokemon]


def get_party_size() -> int:
    return len(get_party())


def get_party() -> Party:
    """
    :return: The player's party of Pokémon.
    """

    if context.state_cache.party.age_in_frames == 0:
        return context.state_cache.party.value

    if context.rom.is_gen1:
        from modules.pokemon_gen1 import get_party_gen1

        party = Party(get_party_gen1())
        context.state_cache.party = party
        return party

    if context.rom.is_gen2:
        from modules.pokemon_gen2 import get_party_gen2

        party = Party(get_party_gen2())
        context.state_cache.party = party
        return party

    def read_party_pokemon(party_index: int) -> PartyPokemon | None:
        party_pokemon = PartyPokemon(read_symbol("gPlayerParty", offset=party_index * 100, size=100), party_index)
        return party_pokemon if not party_pokemon.is_empty and party_pokemon.is_valid else None

    list_of_pokemon = []
    number_of_pokemon_in_party = read_symbol("gPlayerPartyCount", size=1)[0]
    for index in range(number_of_pokemon_in_party):
        pokemon = read_party_pokemon(index)

        # It's possible for party data to be written while we are trying to read it, in which case
        # the checksum would be wrong and `parse_pokemon()` returns `None`.
        #
        # In order to still get a valid result, we will 'peek' into next frame's memory by
        # (1) advancing the emulation by one frame, (2) reading the memory, (3) restoring the previous
        # frame's state, so we don't mess with frame accuracy.
        if pokemon is None:
            retries = 5
            with context.emulator.peek_frame():
                while retries > 0 and pokemon is None:
                    retries -= 1
                    pokemon = read_party_pokemon(index)
                    if pokemon is None:
                        context.emulator._core.run_frame()
        if pokemon is None:
            if read_symbol("gPlayerParty", offset=index * 100, size=100).count(b"\x00") >= 99:
                continue
            else:
                raise RuntimeError(f"Party Pokémon #{index + 1} was invalid for two frames in a row.")

        list_of_pokemon.append(pokemon)

    party = Party(list_of_pokemon)
    context.state_cache.party = party

    return party


def trainer_active_index() -> int:
    return read_symbol("wEnemyMonPartyPos" if context.rom.is_gen1 else "wCurOTMon", size=1)[0]


def _trainer_party() -> Party | None:
    from modules.pokemon_gen1 import PokemonGen1
    from modules.pokemon_gen2 import PokemonGen2

    gen1 = context.rom.is_gen1
    count = read_symbol("wEnemyPartyCount" if gen1 else "wOTPartyCount", size=1)[0]
    active = trainer_active_index()
    if not 0 <= active < count <= 6:
        return None
    length = 44 if gen1 else 48
    cls = PokemonGen1 if gen1 else PokemonGen2
    data = read_symbol("wEnemyMons" if gen1 else "wOTPartyMons", size=count * length)
    party = [cls.from_party_struct(data[i : i + length]) for i in range(0, len(data), length)]
    # The party record lags HP, status and PP changes until the opponent switches.
    party[active] = cls.from_battle_struct(read_symbol("wEnemyMon", size=29 if gen1 else 32))
    return Party(party, active_index=active)


def gb_opponent_info() -> dict | None:
    """Keep the active Pokémon at the top level for existing /opponent clients."""
    from modules.memory import get_gb_battle_mode

    party = get_opponent_party()
    if not party:
        return None
    info = party[party.active_index].to_dict()
    if get_gb_battle_mode() == 2:
        info.update(active_index=party.active_index, party=party.to_list())
    return info


def get_opponent_party() -> Party | None:
    """
    Gets the opponent's party (obviously only makes sense to check when in a battle.)
    :return: The full party of the opponent, or `None` if there is no valid opponent at the moment.
    """
    if context.state_cache.opponent.age_in_frames == 0:
        return context.state_cache.opponent.value

    if context.rom.is_gb:
        from modules.memory import get_gb_battle_mode
        from modules.pokemon_gen2 import get_wild_opponent

        mode = get_gb_battle_mode()
        if mode == 2:
            party = _trainer_party()
        elif mode == 1:
            party = Party([get_wild_opponent()])
        else:
            return None
        context.state_cache.opponent = party
        return party

    list_of_pokemon = []
    data = read_symbol("gEnemyParty")
    for index in range(6):
        offset = index * 100
        pokemon = PartyPokemon(data[offset : offset + 100], index)
        if pokemon is None:
            if index == 0:
                return None
            else:
                continue
        list_of_pokemon.append(pokemon)

    party = Party(list_of_pokemon)
    context.state_cache.opponent = party

    return party


def get_current_repel_level() -> int:
    """
    :return: The minimum level that wild encounters can have, given the current Repel
             state and the level of the first non-fainted Pokémon.
    """
    first_non_fainted_party_member = get_party().first_non_fainted
    if first_non_fainted_party_member is None:
        return 0
    else:
        return get_party().first_non_fainted.level if get_event_var("REPEL_STEP_COUNT") > 0 else 0
