"""Sanity tests for the analysis module: equity, hand typing, pot odds."""

import random

from treys import Card

from poker import analysis


def t(*cards):
    return [Card.new(c) for c in cards]


# --------------------------------------------------------------------------
# equity
# --------------------------------------------------------------------------
def test_aces_vs_one_random_is_about_85_percent():
    eq = analysis.equity(t("As", "Ac"), [], 1, sims=6000, rng=random.Random(1))
    assert 0.82 <= eq <= 0.88, eq


def test_72o_vs_one_random_is_weak():
    # 7-2 offsuit is the classic worst starting hand; ~35% heads-up.
    eq = analysis.equity(t("7s", "2c"), [], 1, sims=6000, rng=random.Random(2))
    assert 0.30 <= eq <= 0.42, eq


def test_equity_drops_with_more_opponents():
    rng = random.Random(3)
    heads_up = analysis.equity(t("As", "Ac"), [], 1, sims=4000, rng=rng)
    five_way = analysis.equity(t("As", "Ac"), [], 5, sims=4000, rng=rng)
    assert heads_up > five_way
    assert 0.45 <= five_way <= 0.65, five_way


def test_made_nut_flush_on_board_is_near_certain():
    # Hero holds the nut flush on the river; equity must be ~100%.
    eq = analysis.equity(
        t("As", "Ks"), t("Qs", "Js", "2s", "7h", "8d"), 3,
        sims=2000, rng=random.Random(4),
    )
    assert eq >= 0.99, eq


def test_zero_opponents_is_certain_win():
    assert analysis.equity(t("2c", "3d"), [], 0) == 1.0


# --------------------------------------------------------------------------
# hand typing
# --------------------------------------------------------------------------
def test_two_pair_detected():
    res = analysis.best_hand_type(t("Ah", "Kd", "7c"), t("Ac", "Kc"))
    assert res["en"] == "Two Pair"
    assert res["cn"] == "两对"


def test_flush_detected():
    res = analysis.best_hand_type(t("Qs", "Js", "2s", "7h", "8d"), t("As", "Ks"))
    assert res["en"] == "Flush"


def test_best_five_resolves_kicker():
    # Real hand from play: board JJ A 9 Q; A9 vs AK both make two pair (A's & J's),
    # AK wins on the K kicker. best_five must surface the actual 5 cards.
    board = t("Jh", "Jc", "Ah", "9s", "Qd")
    you = analysis.best_five(board, t("9c", "Ac"))
    lag = analysis.best_five(board, t("Ad", "Ks"))
    assert you["cn"] == "两对" and lag["cn"] == "两对"
    assert len(you["cards"]) == 5 and len(lag["cards"]) == 5
    assert lag["score"] < you["score"]      # K kicker beats Q kicker
    assert "Qd" in you["cards"]             # your kicker is the board Q, not your 9
    assert "Ks" in lag["cards"]             # LAG plays the King


def test_best_five_none_with_too_few_cards():
    assert analysis.best_five([], t("Ac", "Kc")) is None


def test_best_five_describes_kicker():
    board = t("Jh", "Jc", "Ah", "9s", "Qd")
    assert "K 踢脚" in analysis.best_five(board, t("Ad", "Ks"))["desc"]
    assert "Q 踢脚" in analysis.best_five(board, t("9c", "Ac"))["desc"]


def test_best_five_describes_wheel_straight():
    r = analysis.best_five(t("2c", "3d", "4h", "5s", "Kc"), t("Ah", "Qd"))
    assert "顺子" in r["desc"] and "5 高" in r["desc"]


def test_best_five_describes_full_house():
    r = analysis.best_five(t("8s", "8c", "8d", "Kh", "Kc"), t("Ah", "Qd"))
    assert r["desc"] == "葫芦 8 带 K"


def test_preflop_pocket_pair_label():
    res = analysis.best_hand_type([], t("Kc", "Kd"))
    assert "口袋" in res["cn"]
    assert res["score"] is None


def test_preflop_high_card_label_suited():
    res = analysis.best_hand_type([], t("Ac", "Kc"))
    assert "同花" in res["cn"]


# --------------------------------------------------------------------------
# draws
# --------------------------------------------------------------------------
def test_flush_draw_detected_on_flop():
    labels = analysis.draw_labels(t("2s", "9s", "Kd"), t("As", "Js"))
    assert "同花听牌" in labels


def test_open_ended_straight_draw_detected():
    labels = analysis.draw_labels(t("9c", "8d", "2h"), t("7s", "6c"))
    assert "顺子听牌" in labels


def test_no_draws_on_dry_board():
    labels = analysis.draw_labels(t("2c", "7d", "Kh"), t("As", "9c"))
    assert labels == []


def test_river_reports_no_draws():
    labels = analysis.draw_labels(t("2s", "9s", "Kd", "3s", "5h"), t("As", "Js"))
    assert labels == []


# --------------------------------------------------------------------------
# pot odds
# --------------------------------------------------------------------------
def test_pot_odds_half_pot_call():
    # Pot 100, call 50 -> 50/150 = 0.333
    assert abs(analysis.pot_odds(50, 100) - (1 / 3)) < 1e-9


def test_pot_odds_zero_to_call():
    assert analysis.pot_odds(0, 100) == 0.0


def test_call_verdict_profitable():
    assert analysis.call_verdict(0.5, 50, 100) == "划算"  # need 33%, have 50%


def test_call_verdict_unprofitable():
    assert analysis.call_verdict(0.2, 50, 100) == "不划算"  # need 33%, have 20%


def test_call_verdict_none_when_free():
    assert analysis.call_verdict(0.5, 0, 100) is None
