from functools import cached_property

from modules.context import context
from modules.pokemon import Species, get_species_by_national_dex


class Pokedex:
    def __init__(self, data, seen1, seen2):
        self._data = data
        self._seen1 = seen1
        self._seen2 = seen2

    def __eq__(self, other):
        if isinstance(other, Pokedex):
            return other._data == self._data and other._seen1 == self._seen1 and other._seen2 == self._seen2
        else:
            return NotImplemented

    def __ne__(self, other):
        if isinstance(other, Pokedex):
            return other._data != self._data or other._seen1 != self._seen1 or other._seen2 != self._seen2
        else:
            return NotImplemented

    @property
    def is_national_dex_enabled(self) -> bool:
        return self._data[2] == 0xDA

    @cached_property
    def seen_species(self) -> list[Species]:
        result = []
        for index in range(412):
            offset = index // 8
            mask = 1 << (index % 8)

            is_seen = self._data[0x44 + offset] & mask
            if is_seen and (self._seen1[offset] & mask) == is_seen and (self._seen2[offset] & mask) == is_seen:
                result.append(get_species_by_national_dex(index + 1))
        return result

    @cached_property
    def owned_species(self) -> list[Species]:
        result = []
        for index in range(412):
            offset = index // 8
            mask = 1 << (index % 8)

            is_seen = self._data[0x10 + offset] & mask
            if is_seen and (self._seen1[offset] & mask) == is_seen and (self._seen2[offset] & mask) == is_seen:
                result.append(get_species_by_national_dex(index + 1))
        return result

    def to_dict(self) -> dict[str, list[dict]]:
        seen = [
            {
                "national_dex_number": species.national_dex_number,
                "name": species.name,
            }
            for species in self.seen_species
        ]
        owned = [
            {
                "national_dex_number": species.national_dex_number,
                "name": species.name,
            }
            for species in self.owned_species
        ]
        return {"seen": seen, "owned": owned}


def get_pokedex() -> Pokedex:
    if context.state_cache.pokedex.age_in_frames == 0:
        return context.state_cache.pokedex.value

    # Not ported to Gen 1/2 yet (the Gen 3 save block reader has been removed.)
    return None
