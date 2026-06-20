"""AI opponent policies with distinct personalities.

Each bot makes principled, equity-driven decisions, then bends them through a
personality profile so the table feels like real players: a tight-aggressive
pro, a loose-aggressive maniac, a calling station that won't fold, and a fish
that splashes around. Decisions read only the public game state plus the bot's
own hole cards — there is no peeking and no opponent-range modelling.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from texasholdem.game.action_type import ActionType

from . import analysis

# Smallest chip denomination: every raise snaps to a multiple of this, so the
# table plays in round units (5, 10, 15, ...) rather than single chips.
CHIP_DENOM = 5


@dataclass(frozen=True)
class Personality:
    key: str
    name: str          # display name (Chinese)
    blurb: str         # one-line style description
    call_margin: float  # equity needed OVER pot odds to call (negative = calls light)
    raise_eq: float     # equity at/above which it likes to raise for value
    raise_freq: float   # probability it actually raises a value hand
    bluff_freq: float   # probability it raises as a bluff with a weak hand
    raise_frac: float   # raise size as a fraction of the pot
    sims: int = 220     # Monte Carlo samples per decision


PERSONALITIES: dict[str, Personality] = {
    "tag": Personality(
        key="tag", name="紧凶 TAG", blurb="只玩强牌，入池就打得凶",
        call_margin=0.05, raise_eq=0.58, raise_freq=0.85,
        bluff_freq=0.08, raise_frac=0.70,
    ),
    "lag": Personality(
        key="lag", name="松凶 LAG", blurb="玩很多牌，频繁加注施压、爱诈唬",
        call_margin=-0.05, raise_eq=0.46, raise_freq=0.75,
        bluff_freq=0.28, raise_frac=0.85,
    ),
    "station": Personality(
        key="station", name="跟注站", blurb="几乎只跟注，很难让他弃牌",
        call_margin=-0.12, raise_eq=0.74, raise_freq=0.50,
        bluff_freq=0.02, raise_frac=0.50,
    ),
    "fish": Personality(
        key="fish", name="老鱼", blurb="松且被动，牌烂也跟，偶尔乱加注",
        call_margin=-0.10, raise_eq=0.64, raise_freq=0.40,
        bluff_freq=0.12, raise_frac=0.55,
    ),
    "nit": Personality(
        key="nit", name="岩石 Nit", blurb="超紧，只在拿到大牌时才动",
        call_margin=0.10, raise_eq=0.64, raise_freq=0.80,
        bluff_freq=0.03, raise_frac=0.65,
    ),
}

# Seat assignment for the five bots (seats 1..5); human is seat 0.
DEFAULT_LINEUP = ["tag", "lag", "station", "fish", "nit"]


def decide(game, seat: int, personality_key: str, rng: random.Random) -> tuple:
    """Choose an action for ``seat``. Returns ``(ActionType, total_or_None)``.

    ``total`` is the raise-to amount for RAISE, otherwise ``None``.
    """
    p = PERSONALITIES[personality_key]
    moves = game.get_available_moves()
    actions = set(moves.action_types)
    raise_range = moves.raise_range

    to_call = game.chips_to_call(seat)
    pot = sum(po.get_total_amount() for po in game.pots)

    n_opp = _live_opponents(game, seat)
    hole = analysis.to_treys_list(game.get_hand(seat))
    board = analysis.to_treys_list(game.board)
    eq = analysis.equity(hole, board, n_opp, sims=p.sims, rng=rng)

    can_check = ActionType.CHECK in actions
    can_raise = ActionType.RAISE in actions and len(raise_range) > 0

    # --- value raise: strong hand, personality likes to bet it ---
    if can_raise and eq >= p.raise_eq and rng.random() < p.raise_freq:
        return ActionType.RAISE, _raise_to(game, seat, pot, p.raise_frac, raise_range)

    # --- bluff raise: weak hand, occasional aggression (more tempting when cheap) ---
    if can_raise and eq < p.raise_eq:
        bluff = p.bluff_freq
        if to_call == 0:           # free to fire when checked to
            bluff *= 1.5
        if rng.random() < bluff:
            return ActionType.RAISE, _raise_to(game, seat, pot, p.raise_frac, raise_range)

    # --- facing a bet: call or fold on pot-odds + personality discipline ---
    if to_call > 0:
        needed = analysis.pot_odds(to_call, pot) + p.call_margin
        if eq >= needed and ActionType.CALL in actions:
            return ActionType.CALL, None
        if ActionType.FOLD in actions:
            return ActionType.FOLD, None
        # cannot fold (no chips at risk) -> check/call fallback
        return _passive(actions)

    # --- nothing to call: check (already considered raising above) ---
    return _passive(actions)


def _passive(actions: set) -> tuple:
    if ActionType.CHECK in actions:
        return ActionType.CHECK, None
    if ActionType.CALL in actions:
        return ActionType.CALL, None
    return ActionType.FOLD, None


def _live_opponents(game, seat: int) -> int:
    """Players other than ``seat`` still contesting the pot (not folded/sitting out)."""
    from texasholdem.game.player_state import PlayerState
    live = {PlayerState.IN, PlayerState.TO_CALL, PlayerState.ALL_IN}
    return sum(
        1 for i, pl in enumerate(game.players)
        if i != seat and pl.state in live
    )


def _raise_to(game, seat: int, pot: int, frac: float, raise_range: range) -> int:
    """A raise-to total of roughly ``frac`` of the pot, snapped to the chip
    denomination and clamped to what's legal."""
    to_call = game.chips_to_call(seat)
    call_total = game.player_bet_amount(seat) + to_call
    target = call_total + max(1, int(frac * (pot + to_call)))
    target = round(target / CHIP_DENOM) * CHIP_DENOM
    lo, hi = raise_range.start, raise_range.stop - 1
    return max(lo, min(target, hi))
