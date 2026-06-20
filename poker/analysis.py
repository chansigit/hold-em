"""Hand evaluation, equity (Monte Carlo), pot odds — all built on `treys`.

This module is pure: it knows nothing about the game engine or the web layer.
It works on `treys` integer cards. Conversion helpers turn texasholdem cards
(whose ``str()`` is already in treys form, e.g. ``"Kc"``) into treys ints.
"""

from __future__ import annotations

import itertools
import random
from collections import Counter
from typing import Iterable, Optional

from treys import Card as TCard, Deck, Evaluator

_EVAL = Evaluator()
_FULL_DECK = tuple(Deck.GetFullDeck())  # 52 treys ints, immutable

# treys' English rank-class names -> Chinese labels for the UI.
_CLASS_CN = {
    "Royal Flush": "皇家同花顺",
    "Straight Flush": "同花顺",
    "Four of a Kind": "四条",
    "Full House": "葫芦",
    "Flush": "同花",
    "Straight": "顺子",
    "Three of a Kind": "三条",
    "Two Pair": "两对",
    "Pair": "一对",
    "High Card": "高牌",
}

_RANK_CN = {
    "2": "2", "3": "3", "4": "4", "5": "5", "6": "6", "7": "7", "8": "8",
    "9": "9", "T": "10", "J": "J", "Q": "Q", "K": "K", "A": "A",
}


# --------------------------------------------------------------------------
# card conversion
# --------------------------------------------------------------------------
def to_treys(card) -> int:
    """Convert a texasholdem Card (or 'Kc'-style string) to a treys int."""
    return TCard.new(str(card))


def to_treys_list(cards: Iterable) -> list[int]:
    return [to_treys(c) for c in cards]


def _rank_int(treys_card: int) -> int:
    return TCard.get_rank_int(treys_card)


def _rank_char(treys_card: int) -> str:
    return TCard.STR_RANKS[_rank_int(treys_card)]


def _suit_int(treys_card: int) -> int:
    return TCard.get_suit_int(treys_card)


# --------------------------------------------------------------------------
# made-hand classification
# --------------------------------------------------------------------------
def best_hand_type(board: list[int], hole: list[int]) -> dict:
    """Describe the player's current best 5-card hand.

    ``board`` and ``hole`` are treys ints. Preflop (no board) returns a simple
    high-card / pocket-pair descriptor since a 5-card hand does not yet exist.
    """
    if len(board) + len(hole) < 5:
        return _preflop_label(hole)
    score = _EVAL.evaluate(board, hole)
    rank_class = _EVAL.get_rank_class(score)
    en = _EVAL.class_to_string(rank_class)
    return {"en": en, "cn": _CLASS_CN.get(en, en), "score": score}


def _preflop_label(hole: list[int]) -> dict:
    if len(hole) != 2:
        return {"en": "Unknown", "cn": "未知", "score": None}
    r0, r1 = _rank_int(hole[0]), _rank_int(hole[1])
    c0, c1 = _rank_char(hole[0]), _rank_char(hole[1])
    if r0 == r1:
        return {"en": f"Pocket {c0}s", "cn": f"口袋{_RANK_CN[c0]}对", "score": None}
    hi, lo = (c0, c1) if r0 > r1 else (c1, c0)
    suited = _suit_int(hole[0]) == _suit_int(hole[1])
    tag = "同花" if suited else "杂色"
    # Poker shorthand (e.g. "T2o") keeps ranks unambiguous: "10"+"2" would read
    # as "102". The 's'/'o' suffix marks suited vs offsuit.
    shorthand = f"{hi}{lo}{'s' if suited else 'o'}"
    return {
        "en": f"{hi}{lo} high",
        "cn": f"{shorthand} 高牌（{tag}）",
        "score": None,
    }


def best_five(board: list[int], hole: list[int]) -> Optional[dict]:
    """The best 5-card hand from board+hole, as display strings plus its category.

    Returns ``{"cards": ['Jh', ...], "cn": "两对", "desc": "两对 A 和 J（K 踢脚）",
    "score": int}`` (the 5 actual cards plus a spelled-out description naming the
    key ranks and kicker), or None if fewer than 5 cards are available.
    """
    cards = board + hole
    if len(cards) < 5:
        return None
    best, best_score = None, 1 << 30
    for combo in itertools.combinations(cards, 5):
        score = _EVAL.evaluate(list(combo), [])
        if score < best_score:
            best_score, best = score, combo
    en = _EVAL.class_to_string(_EVAL.get_rank_class(best_score))
    return {
        "cards": [TCard.int_to_str(c) for c in best],
        "cn": _CLASS_CN.get(en, en),
        "desc": _describe_made(best, en),
        "score": best_score,
    }


def _disp_rank(rank_int: int) -> str:
    """Display label for a treys rank int (0=2 .. 12=A), with T shown as '10'."""
    return _RANK_CN[TCard.STR_RANKS[rank_int]]


def _straight_high(ranks: list[int]) -> int:
    """High rank of a straight, accounting for the A-2-3-4-5 wheel (5-high)."""
    if set(ranks) == {12, 0, 1, 2, 3}:  # A,2,3,4,5
        return 3                         # the '5'
    return max(ranks)


def _describe_made(cards: tuple, en: str) -> str:
    """Spell out a 5-card hand, naming the key ranks and kicker (Chinese)."""
    ranks = sorted((TCard.get_rank_int(c) for c in cards), reverse=True)
    counts = Counter(ranks)
    R = _disp_rank
    if en == "High Card":
        return f"高牌 {R(ranks[0])}"
    if en == "Pair":
        pair = max(r for r, c in counts.items() if c == 2)
        kicker = max(r for r, c in counts.items() if c == 1)
        return f"一对 {R(pair)}（{R(kicker)} 踢脚）"
    if en == "Two Pair":
        pairs = sorted((r for r, c in counts.items() if c == 2), reverse=True)
        kicker = max(r for r, c in counts.items() if c == 1)
        return f"两对 {R(pairs[0])} 和 {R(pairs[1])}（{R(kicker)} 踢脚）"
    if en == "Three of a Kind":
        trip = max(r for r, c in counts.items() if c == 3)
        return f"三条 {R(trip)}"
    if en == "Straight":
        return f"顺子（{R(_straight_high(ranks))} 高）"
    if en == "Flush":
        return f"同花（{R(max(ranks))} 高）"
    if en == "Full House":
        trip = max(r for r, c in counts.items() if c == 3)
        pair = max(r for r, c in counts.items() if c == 2)
        return f"葫芦 {R(trip)} 带 {R(pair)}"
    if en == "Four of a Kind":
        quad = max(r for r, c in counts.items() if c == 4)
        return f"四条 {R(quad)}"
    if en == "Straight Flush":
        return f"同花顺（{R(_straight_high(ranks))} 高）"
    return _CLASS_CN.get(en, en)  # Royal Flush


def draw_labels(board: list[int], hole: list[int]) -> list[str]:
    """Detect flush / straight *draws* on the flop and turn (Chinese labels).

    Only meaningful with 3 (flop) or 4 (turn) board cards. Made hands are
    reported by :func:`best_hand_type`, so this purposely reports only draws
    that are not yet complete.
    """
    if len(board) not in (3, 4):
        return []
    cards = board + hole
    labels: list[str] = []

    # flush draw: exactly 4 of one suit (5 would be a made flush)
    suit_counts: dict[int, int] = {}
    for c in cards:
        s = _suit_int(c)
        suit_counts[s] = suit_counts.get(s, 0) + 1
    if any(n == 4 for n in suit_counts.values()):
        labels.append("同花听牌")

    # straight draw: some 5-rank window contains exactly 4 of our ranks
    ranks = {_rank_int(c) for c in cards}
    if 12 in ranks:  # ace can play low (A-2-3-4-5)
        ranks = ranks | {-1}
    best_window = 0
    for low in range(-1, 9):  # window low end from A-low(-1) up to T(8)
        window = set(range(low, low + 5))
        best_window = max(best_window, len(ranks & window))
    if best_window == 4:
        labels.append("顺子听牌")

    return labels


# --------------------------------------------------------------------------
# equity (Monte Carlo) and pot odds
# --------------------------------------------------------------------------
def equity(
    hole: list[int],
    board: list[int],
    n_opponents: int,
    sims: int = 1500,
    rng: Optional[random.Random] = None,
) -> float:
    """Win probability of ``hole`` against ``n_opponents`` random hands.

    The board is completed to five cards each simulation. Ties split the pot,
    so a tie counts as ``1 / (n_tied + 1)`` toward equity. ``hole`` and
    ``board`` are treys ints. Returns a float in ``[0, 1]``.
    """
    if n_opponents <= 0:
        return 1.0
    sample = (rng or random).sample
    known = set(hole) | set(board)
    deck = [c for c in _FULL_DECK if c not in known]
    need_board = 5 - len(board)
    draw_n = need_board + 2 * n_opponents

    wins = 0.0
    evaluate = _EVAL.evaluate
    for _ in range(sims):
        drawn = sample(deck, draw_n)
        full_board = board + drawn[:need_board]
        hero = evaluate(full_board, hole)
        best_opp = 7463  # worse than any real treys score (max is 7462)
        tied = 0
        off = need_board
        for _i in range(n_opponents):
            opp = evaluate(full_board, drawn[off:off + 2])
            off += 2
            if opp < best_opp:
                best_opp = opp
                tied = 0
            elif opp == best_opp:
                tied += 1
        if hero < best_opp:
            wins += 1.0
        elif hero == best_opp:
            wins += 1.0 / (tied + 2)  # hero + tied opponents split
    return wins / sims


def pot_odds(to_call: int, pot: int) -> float:
    """Fraction of the final pot you must pay to call: call / (pot + call)."""
    if to_call <= 0:
        return 0.0
    return to_call / (pot + to_call)


def call_verdict(win_prob: float, to_call: int, pot: int) -> Optional[str]:
    """Quick pot-odds verdict for a facing bet. None when there's nothing to call."""
    if to_call <= 0:
        return None
    return "划算" if win_prob >= pot_odds(to_call, pot) else "不划算"
