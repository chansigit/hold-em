"""Tests for bot policies: legality and distinct personality tendencies."""

import random

from texasholdem.game.game import TexasHoldEm
from texasholdem.game.action_type import ActionType

from poker import bots


def test_decide_returns_legal_action():
    """Across many spots, every bot decision must be a currently-legal move."""
    rng = random.Random(0)
    for h in range(120):
        g = TexasHoldEm(buyin=1000, big_blind=10, small_blind=5, max_players=6)
        g.start_hand()
        guard = 0
        while g.is_hand_running() and guard < 200:
            guard += 1
            seat = g.current_player
            key = bots.DEFAULT_LINEUP[seat % len(bots.DEFAULT_LINEUP)]
            action, total = bots.decide(g, seat, key, rng)
            legal = set(g.get_available_moves().action_types)
            assert action in legal, f"{action} not in {legal}"
            if action == ActionType.RAISE:
                rr = g.get_available_moves().raise_range
                assert rr.start <= total <= rr.stop - 1
                g.take_action(ActionType.RAISE, total=total)
            else:
                g.take_action(action)


def test_bot_raises_snap_to_chip_denomination():
    """Every bot raise total must be a multiple of the chip denomination (5)."""
    rng = random.Random(5)
    raises_seen = 0
    for h in range(100):
        g = TexasHoldEm(buyin=1000, big_blind=10, small_blind=5, max_players=6)
        g.start_hand()
        guard = 0
        while g.is_hand_running() and guard < 200:
            guard += 1
            seat = g.current_player
            key = bots.DEFAULT_LINEUP[seat % len(bots.DEFAULT_LINEUP)]
            action, total = bots.decide(g, seat, key, rng)
            if action == ActionType.RAISE:
                assert total % bots.CHIP_DENOM == 0, total
                raises_seen += 1
                g.take_action(ActionType.RAISE, total=total)
            else:
                g.take_action(action)
    assert raises_seen > 0, "no bot raises observed to verify denomination"


def _fold_rate(personality_key, n_hands=240, seed=100):
    """Fraction of voluntary decisions where this personality folds.

    Every bot seat plays the given personality; we tally fold frequency over
    spots where folding was an option (i.e. facing a bet).
    """
    rng = random.Random(seed)
    folds = chances = 0
    for h in range(n_hands):
        g = TexasHoldEm(buyin=1000, big_blind=10, small_blind=5, max_players=6)
        g.start_hand()
        guard = 0
        while g.is_hand_running() and guard < 200:
            guard += 1
            seat = g.current_player
            legal = set(g.get_available_moves().action_types)
            action, total = bots.decide(g, seat, personality_key, rng)
            if ActionType.FOLD in legal and g.chips_to_call(seat) > 0:
                chances += 1
                if action == ActionType.FOLD:
                    folds += 1
            if action == ActionType.RAISE:
                g.take_action(ActionType.RAISE, total=total)
            else:
                g.take_action(action)
    return folds / chances if chances else 0.0


def test_calling_station_folds_far_less_than_nit():
    """The headline personality contrast: a station almost never folds; a nit folds a lot."""
    station = _fold_rate("station", seed=1)
    nit = _fold_rate("nit", seed=1)
    assert station < nit, f"station={station:.2f} should fold less than nit={nit:.2f}"
    assert station < 0.45, f"calling station folds too much: {station:.2f}"


def test_lag_is_more_aggressive_than_tag():
    """Measure raise frequency: LAG should raise more often than TAG."""
    def raise_rate(key, seed):
        rng = random.Random(seed)
        raises = total_moves = 0
        for h in range(240):
            g = TexasHoldEm(buyin=1000, big_blind=10, small_blind=5, max_players=6)
            g.start_hand()
            guard = 0
            while g.is_hand_running() and guard < 200:
                guard += 1
                seat = g.current_player
                action, t = bots.decide(g, seat, key, rng)
                total_moves += 1
                if action == ActionType.RAISE:
                    raises += 1
                    g.take_action(ActionType.RAISE, total=t)
                else:
                    g.take_action(action)
        return raises / total_moves if total_moves else 0.0

    lag = raise_rate("lag", 2)
    tag = raise_rate("tag", 2)
    assert lag > tag, f"LAG raise rate {lag:.2f} should exceed TAG {tag:.2f}"


def test_all_personalities_have_distinct_profiles():
    keys = set(bots.DEFAULT_LINEUP)
    assert keys == {"tag", "lag", "station", "fish", "nit"}
    for key in keys:
        p = bots.PERSONALITIES[key]
        assert p.name and p.blurb
