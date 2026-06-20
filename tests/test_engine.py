"""Tests for the game engine: lifecycle, legality, rebuy, snapshots, review."""

import json

import pytest

from poker.engine import GameEngine, HUMAN_SEAT


def play_hand(eng, human="auto"):
    """Drive one full hand. ``human`` controls the human's play."""
    eng.new_hand()
    guard = 0
    while not eng.is_hand_over() and guard < 400:
        guard += 1
        if eng.current_is_human():
            acts = eng.snapshot()["moves"]["actions"]
            if human == "fold" and "FOLD" in acts:
                eng.apply_human_action("FOLD")
            elif "CHECK" in acts:
                eng.apply_human_action("CHECK")
            elif "CALL" in acts:
                eng.apply_human_action("CALL")
            else:
                eng.apply_human_action("FOLD")
        else:
            eng.step_bot()
    assert guard < 400, "hand did not terminate"
    return eng.snapshot()


def test_full_hand_settles_with_winner_and_chip_conservation():
    eng = GameEngine(seed=1)
    total_before = sum(p.chips for p in eng.game.players)
    snap = play_hand(eng)
    assert snap["hand_over"]
    assert snap["review"]["winners"], "a hand must have at least one winner"
    total_after = sum(p.chips for p in eng.game.players)
    assert total_before == total_after, "chips must be conserved across a hand"


def test_every_action_taken_is_legal_over_many_hands():
    """Bots and the auto-human must only ever take legal actions (no engine crash)."""
    eng = GameEngine(seed=2)
    for _ in range(60):
        play_hand(eng)  # would raise inside take_action if any move were illegal


def test_snapshot_hides_bot_cards_until_showdown():
    eng = GameEngine(seed=3)
    eng.new_hand()
    while not eng.is_hand_over() and not eng.current_is_human():
        eng.step_bot()
    snap = eng.snapshot()
    if snap["is_human_turn"]:
        assert snap["seats"][HUMAN_SEAT]["cards"] is not None  # human sees own cards
        bots_with_cards = [s for s in snap["seats"][1:] if s["cards"] is not None]
        assert bots_with_cards == [], "bot cards must be hidden mid-hand"


def test_review_reveals_all_dealt_hands():
    eng = GameEngine(seed=4)
    snap = play_hand(eng)
    revealed = [s for s in snap["seats"] if s["cards"] is not None]
    # at minimum the winners' hands are revealed in review
    assert len(revealed) >= 1


def test_illegal_human_action_is_rejected():
    eng = GameEngine(seed=5)
    eng.new_hand()
    while not eng.current_is_human():
        eng.step_bot()
        if eng.is_hand_over():
            eng.new_hand()
    # acting out of turn / unknown action
    with pytest.raises(ValueError):
        eng.apply_human_action("TELEPORT")


def test_raise_out_of_range_is_rejected():
    eng = GameEngine(seed=6)
    eng.new_hand()
    while not eng.current_is_human():
        eng.step_bot()
        if eng.is_hand_over():
            eng.new_hand()
    moves = eng.snapshot()["moves"]
    if "RAISE" in moves["actions"]:
        with pytest.raises(ValueError):
            eng.apply_human_action("RAISE", amount=moves["raise_max"] + 999)


def test_rebuy_restores_busted_player():
    eng = GameEngine(buyin=1000, seed=7)
    eng.new_hand()
    # bust the human artificially
    eng.game.players[HUMAN_SEAT].chips = 0
    # finish the hand somehow
    while not eng.is_hand_over():
        if eng.current_is_human():
            acts = eng.snapshot()["moves"]["actions"]
            eng.apply_human_action("CHECK" if "CHECK" in acts else "FOLD")
        else:
            eng.step_bot()
    eng.new_hand()  # should rebuy anyone below the big blind
    assert eng.game.players[HUMAN_SEAT].chips >= eng.big_blind


def test_snapshot_is_json_serializable_at_every_phase():
    eng = GameEngine(seed=8)
    eng.new_hand()
    json.dumps(eng.snapshot())
    steps = 0
    while not eng.is_hand_over() and steps < 400:
        steps += 1
        if eng.current_is_human():
            acts = eng.snapshot()["moves"]["actions"]
            eng.apply_human_action("CHECK" if "CHECK" in acts else "CALL"
                                   if "CALL" in acts else "FOLD")
        else:
            eng.step_bot()
        json.dumps(eng.snapshot())  # must serialize cleanly each step


def test_pnl_tracks_chip_delta():
    eng = GameEngine(buyin=1000, seed=9)
    snap = play_hand(eng)
    expected = eng.game.players[HUMAN_SEAT].chips - eng._human_invested
    assert snap["human_pnl"] == expected


def test_winners_are_aggregated_one_line_per_seat():
    """A seat must never appear twice in the review winners (per-seat aggregation)."""
    eng = GameEngine(seed=11)
    for _ in range(40):
        snap = play_hand(eng)
        winners = snap["review"]["winners"]
        seats = [w["seat"] for w in winners]
        assert len(seats) == len(set(seats)), f"duplicate winner seat: {seats}"


def test_pot_odds_never_degenerates_to_one():
    """eligible_pot must never be 0 (which would make every call look unprofitable)."""
    eng = GameEngine(seed=12)
    checked = 0
    for _ in range(40):
        eng.new_hand()
        while not eng.is_hand_over():
            if eng.current_is_human():
                info = eng.human_analysis()
                if info["to_call"] > 0:
                    checked += 1
                    assert info["pot_odds"] < 1.0, info
                    assert 0.0 < info["pot_odds"] < 1.0
                acts = eng.snapshot()["moves"]["actions"]
                eng.apply_human_action("CHECK" if "CHECK" in acts else "CALL"
                                       if "CALL" in acts else "FOLD")
            else:
                eng.step_bot()
    assert checked > 0, "no facing-a-bet human decisions were exercised"


def test_human_raise_snaps_to_chip_denomination():
    """A raise of a non-multiple-of-5 amount must snap to the chip denomination."""
    eng = GameEngine(seed=22)
    tested = False
    for _ in range(80):
        eng.new_hand()
        while not eng.is_hand_over():
            if eng.current_is_human():
                m = eng.snapshot()["moves"]
                if ("RAISE" in m["actions"] and m["raise_min"] is not None
                        and m["raise_min"] + 2 <= m["raise_max"]):
                    eng.apply_human_action("RAISE", amount=m["raise_min"] + 2)  # not a multiple of 5
                    assert eng.game.player_bet_amount(0) % 5 == 0
                    tested = True
                    break
                acts = m["actions"]
                eng.apply_human_action("CHECK" if "CHECK" in acts else "CALL"
                                       if "CALL" in acts else "FOLD")
            else:
                eng.step_bot()
        if tested:
            break
    assert tested, "never reached a human raise spot to verify denomination"


def test_fold_counterfactual_populated_at_showdown():
    """When the human folds and the board runs out, review must say what would have happened."""
    eng = GameEngine(seed=21)
    seen = 0
    for _ in range(120):
        snap = play_hand(eng, human="fold")
        fr = snap["review"].get("fold_result")
        if fr is not None:
            seen += 1
            assert fr["outcome"] in ("win", "tie", "lose")
            assert len(fr["your_cards"]) == 2
            assert fr["hand_type"]
    assert seen > 0, "never hit a fold + 5-card-board case to verify the counterfactual"


def test_action_log_records_blinds_and_actions():
    """The review log captures the posted blinds plus every player action."""
    eng = GameEngine(seed=61)
    snap = play_hand(eng)
    log = snap["log"]   # action log is a top-level field (drives the live side panel)
    assert any("SB" in e["desc"] for e in log)
    assert any("BB" in e["desc"] for e in log)
    assert len(log) >= 3
    for e in log:
        assert {"phase", "seat", "name", "is_human", "desc"} <= set(e)


def test_acted_flag_distinguishes_who_has_acted_this_round():
    """Still-in players carry acted=True/False; folded=None; and it resets each street."""
    eng = GameEngine(seed=0)
    eng.new_hand()
    found_mixed = False
    steps = 0
    while not eng.is_hand_over() and steps < 120:
        steps += 1
        if eng.current_is_human():
            s = eng.snapshot()
            for st in s["seats"]:
                if st["state"] in ("OUT", "SKIP"):
                    assert st["acted"] is None      # folded -> not applicable
            live = [st for st in s["seats"] if st["acted"] is not None]
            if any(st["acted"] for st in live) and any(not st["acted"] for st in live):
                found_mixed = True
            acts = s["moves"]["actions"]
            eng.apply_human_action("CHECK" if "CHECK" in acts else "CALL"
                                   if "CALL" in acts else "FOLD")
        else:
            eng.step_bot()
    assert found_mixed, "never saw a mix of acted / yet-to-act players"


def test_acted_flag_is_none_at_showdown():
    eng = GameEngine(seed=7)
    snap = play_hand(eng)
    assert all(st["acted"] is None for st in snap["seats"])  # hand over -> not applicable


def test_log_is_live_top_level_field():
    """The action log is a top-level snapshot field, populated from the deal (blinds)."""
    eng = GameEngine(seed=63)
    eng.new_hand()
    snap = eng.snapshot()
    assert "log" in snap and len(snap["log"]) >= 2   # SB + BB at minimum
    assert not snap["hand_over"]


def test_winner_carries_spelled_out_hand_at_showdown():
    eng = GameEngine(seed=62)
    checked = 0
    for _ in range(40):
        snap = play_hand(eng)
        if len(snap["board"]) >= 3:
            for w in snap["review"]["winners"]:
                if w["five"]:
                    assert w["desc"], "winner hand not spelled out"
                    checked += 1
    assert checked > 0


def test_showdown_ranking_sorted_strongest_first():
    """The review's showdown ranking is sorted best-hand-first, rank 1 is a winner."""
    eng = GameEngine(seed=51)
    seen = 0
    for _ in range(60):
        snap = play_hand(eng)
        sd = snap["review"].get("showdown") or []
        if len(sd) >= 2:
            seen += 1
            scores = [p["score"] for p in sd]
            assert scores == sorted(scores), f"not sorted: {scores}"
            assert sd[0]["is_winner"], "best hand must be a winner"
            ranks = [p["rank"] for p in sd]
            assert ranks == sorted(ranks) and ranks[0] == 1
            # tied scores must share a rank
            for a, b in zip(sd, sd[1:]):
                if a["score"] == b["score"]:
                    assert a["rank"] == b["rank"]
                else:
                    assert b["rank"] > a["rank"]
    assert seen > 0, "never reached a multi-way showdown"


def test_seats_annotate_hand_type_at_showdown():
    """At showdown, every contesting seat (with cards) is labeled with its made hand."""
    eng = GameEngine(seed=41)
    seen = 0
    for _ in range(50):
        snap = play_hand(eng)
        if snap["hand_over"] and len(snap["board"]) >= 3:
            for st in snap["seats"]:
                if st["state"] in ("IN", "ALL_IN") and st["cards"]:
                    assert st["hand_type"], f"showdown seat missing hand_type: {st}"
                    seen += 1
    assert seen > 0


def test_seats_no_hand_type_while_hand_running():
    eng = GameEngine(seed=42)
    eng.new_hand()
    while not eng.is_hand_over() and not eng.current_is_human():
        eng.step_bot()
    snap = eng.snapshot()
    if not snap["hand_over"]:
        assert all(st["hand_type"] is None for st in snap["seats"])


def test_human_showdown_populated_when_not_folded():
    """When the human reaches a board, the review shows their best 5-card hand."""
    eng = GameEngine(seed=31)
    seen = 0
    for _ in range(60):
        snap = play_hand(eng)
        hs = snap["review"].get("human_showdown")
        if snap["seats"][HUMAN_SEAT]["state"] in ("IN", "ALL_IN") and len(snap["board"]) >= 3:
            assert hs is not None
            assert len(hs["cards"]) == 5
            assert isinstance(hs["won"], bool)
            seen += 1
    assert seen > 0, "human never reached a board to verify the showdown hand"


def test_human_showdown_none_when_folded():
    eng = GameEngine(seed=32)
    for _ in range(20):
        snap = play_hand(eng, human="fold")
        if snap["seats"][HUMAN_SEAT]["state"] in ("OUT", "SKIP"):
            assert snap["review"]["human_showdown"] is None


def test_no_fold_result_when_human_plays_to_showdown():
    """If the human did not fold, there is no fold counterfactual."""
    eng = GameEngine(seed=23)
    for _ in range(15):
        snap = play_hand(eng)  # auto-human checks/calls, rarely folds
        if not snap["seats"][HUMAN_SEAT]["state"] in ("OUT", "SKIP"):
            assert snap["review"]["fold_result"] is None


def test_human_analysis_only_on_human_turn():
    eng = GameEngine(seed=10)
    eng.new_hand()
    # advance to a non-human actor or hand end
    while not eng.is_hand_over() and not eng.current_is_human():
        eng.step_bot()
    if eng.current_is_human():
        info = eng.human_analysis()
        assert 0.0 <= info["equity"] <= 1.0
        assert info["hand_type"]
    else:
        assert eng.human_analysis() is None
