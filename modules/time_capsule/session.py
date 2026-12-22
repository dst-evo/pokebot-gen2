"""Drive two games from the Cable Club and Time Capsule counters to one verified trade."""

from . import Offer, TradeError, check_unique, verify_swap
from .cable import Cable
from .game import Game, UPSTAIRS


def enter(link: Cable, left: Game, right: Game):
    # The clerks request in-game saves, exchange greetings and send the
    # players to separate maps. TRADE CENTER is the default Gen 1 choice.
    for _ in range(300):
        link.advance(10, "A", "A", mash=True)
        if left.read("wCurMap")[0] == 239 and right.read("wMapGroup", 2) == bytes((20, 4)):
            break
    else:
        raise TradeError("Could not enter both trade rooms. Check the Cable Club and Bill's Time Capsule unlock.")
    link.advance(240)
    # Gen 1 is already seated. Walk two squares right and three up on
    # the Gen 2 side, then face one another across the table.
    link.advance(30, None, "Right")
    link.advance(20)
    link.advance(46, None, "Up")
    link.advance(24)
    link.advance(12, "Right", "Left")
    link.advance(30)
    for game, x in ((left, 3), (right, 6)):
        if game.read("wXCoord")[0] != x or game.read("wYCoord")[0] != 4:
            raise TradeError("Could not reach the trade table.")
    link.advance(210, "A", "A", mash=True)
    wait_for_parties(link, left, right, 1800)


def wait_for_parties(link: Cable, left: Game, right: Game, timeout: int):
    for _ in range(timeout // 10):
        link.advance(10)
        if left.screen("CANCEL") and right.screen("CANCEL"):
            link.advance(50)
            return
    raise TradeError("The link timed out waiting for both trade menus.")


def select(link: Cable, left: Game, right: Game, first: Offer, second: Offer):
    for i in range(max(first.slot, second.slot)):
        link.tap("Down" if i < first.slot else None, "Down" if i < second.slot else None)
    link.tap("A", "A", 55)
    link.tap("Right", "Right")
    if not all(game.screen(">TRADE") for game in (left, right)):
        raise TradeError("Could not select TRADE on both sides.")
    link.tap("A", "A", 320)
    # No more A presses before checking *both* games' chosen indices,
    # including the peer's choice, and the parties received over the cable.
    for game, own, peer, symbol, prompt in (
        (left, first, second, "wTradingWhichPlayerMon", "will"),
        (right, second, first, "wCurTradePartyMon", "Trade"),
    ):
        if not game.screen(prompt) or game.read(symbol, 2) != bytes((own.slot, peer.slot)):
            raise TradeError("The games did not confirm the requested party slots.")
        if game.party() != own.party or game.party(remote=True) != peer.party:
            raise TradeError("The exchange does not match the original parties.")


def leave(link: Cable, left: Game, right: Game, count: int):
    # CANCEL is below the parties. Only Gen 2 wraps from the first row.
    for i in range(count):
        link.tap("Down", "Up" if i == 0 else None)
    if not all(game.screen(">CANCEL") for game in (left, right)):
        raise TradeError("Could not safely select CANCEL after the trade.")
    link.advance(6, "A", "A", mash=True)
    link.advance(220)
    link.tap("Start", None, 80)
    for _ in range(7):
        if left.screen(">RESET"):
            break
        link.tap("Down", None)
    else:
        raise TradeError("Could not leave the Gen 1 Cable Club.")
    link.tap("A", None)
    link.advance(33, None, "Down")
    link.advance(24)
    link.advance(16, None, "Left")
    link.advance(24)
    link.advance(60, None, "Down")
    link.advance(250)
    if right.read("wMapGroup", 2) != bytes(UPSTAIRS):
        raise TradeError("Could not leave the Time Capsule.")


def trade(profiles, saves, slots) -> tuple[bytes, bytes]:
    left, right = (Game(profile, save) for profile, save in zip(profiles, saves))
    first, second = Offer(left.party(), slots[0]), Offer(right.party(), slots[1])
    check_unique(first.party, second.party, first.selected, second.selected)
    for game, offer in ((left, first), (right, second)):
        mon = offer.selected
        print(
            f"{game.profile.path.name} offers slot {offer.slot + 1}, species #{mon.species}, DVs {mon.dvs:04X}"
            + (" (shiny)" if mon.shiny else "")
        )
        game.approach_counter()

    with Cable(left.core, right.core) as link:
        enter(link, left, right)
        select(link, left, right, first, second)
        print("Both games confirmed the requested offers.")
        link.advance(200, "A", "A", mash=True)
        wait_for_parties(link, left, right, 7200)
        verify_swap(first, second, left.party(), right.party())
        leave(link, left, right, len(first.party))
        print(f"Traded over {link.frame} frames and {sum(p.transfers for p in link.ports)} serial transfers.")

    results = left.saved_data(), right.saved_data()
    # Boot two fresh cores from the complete battery images, never a save state.
    reloaded = [Game(profile, save) for profile, save in zip(profiles, results)]
    verify_swap(first, second, *(game.party() for game in reloaded))
    print("Both saves reloaded with the expected parties, including DVs and shininess.")
    return results
