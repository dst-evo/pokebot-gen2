"""Time Capsule party validation shared by the standalone command and its tests."""

from dataclasses import dataclass


class TradeError(RuntimeError):
    pass


@dataclass(frozen=True)
class Member:
    # These fields survive conversion in *both* directions, unlike species
    # indices, catch rates, held items, HP, friendship and calculated stats.
    species: int
    trainer_id: bytes
    experience: bytes
    dvs: int
    moves: bytes

    @property
    def shiny(self) -> bool:
        return self.dvs & 0x2FFF == 0x2AAA

    @classmethod
    def parse(cls, data: bytes, gen1: bool) -> "Member":
        if gen1:
            from modules.pokemon_gen1 import internal_index_to_dex_number

            species = internal_index_to_dex_number(data[0])
            moves, owner, dvs = 8, 12, 27
        else:
            species = data[0]
            moves, owner, dvs = 2, 6, 21
            if data[1] == 0x9E or 0xB5 <= data[1] <= 0xBD:
                raise TradeError("Remove all mail from the Gen 2 party.")
        if not 1 <= species <= 151:
            raise TradeError("Only Gen 1 species can use the Time Capsule.")
        attacks = data[moves : moves + 4]
        if not attacks[0] or max(attacks) > 165:
            raise TradeError("All party members need valid Gen 1 moves.")
        return cls(
            species,
            data[owner : owner + 2],
            data[owner + 2 : owner + 5],
            int.from_bytes(data[dvs : dvs + 2], "big"),
            attacks,
        )


Party = tuple[Member, ...]


@dataclass(frozen=True)
class Offer:
    party: Party
    slot: int  # zero-based, as stored by the games

    @property
    def selected(self) -> Member:
        if not 0 <= self.slot < len(self.party):
            raise TradeError(f"Slot {self.slot + 1} is outside the party of {len(self.party)}.")
        return self.party[self.slot]

    def after_swap(self, other: "Offer") -> Party:
        return self.party[: self.slot] + self.party[self.slot + 1 :] + (other.selected,)


def check_unique(first: Party, second: Party, *members: Member) -> None:
    for member in members:
        if (first + second).count(member) != 1:
            raise TradeError("Could not identify each offer exactly once across the two parties.")


def verify_swap(first: Offer, second: Offer, left: Party, right: Party) -> None:
    check_unique(left, right, first.selected, second.selected)
    if left != first.after_swap(second) or right != second.after_swap(first):
        raise TradeError("The saved parties do not match the requested swap.")
