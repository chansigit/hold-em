"""The game engine: a thin, UI-friendly wrapper around ``texasholdem``.

Responsibilities:
- Run a continuous 6-max No-Limit cash game (human at seat 0, five bots).
- Auto-rebuy busted players to the buy-in between hands.
- Drive bot turns one action at a time so the UI can animate them.
- Validate and apply the human's action.
- Compute the human's live analysis (equity, pot odds, best hand type).
- Serialize the whole table to a plain dict the frontend can render.
- Record every human decision and reveal all hands for the post-hand review.

It deliberately owns no async / network concerns — the web layer drives it.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from texasholdem.game.game import TexasHoldEm
from texasholdem.game.action_type import ActionType
from texasholdem.game.player_state import PlayerState

from . import analysis, bots

HUMAN_SEAT = 0
_LIVE_STATES = {PlayerState.IN, PlayerState.TO_CALL, PlayerState.ALL_IN}


@dataclass
class SeatMeta:
    seat: int
    name: str
    is_human: bool
    personality: str | None  # bot personality key, None for the human


@dataclass
class Decision:
    phase: str
    action: str
    equity: float
    pot_odds: float
    hand_type: str
    to_call: int
    pot: int


class GameEngine:
    def __init__(
        self,
        buyin: int = 1000,
        big_blind: int = 10,
        small_blind: int = 5,
        lineup: list[str] | None = None,
        seed: int | None = None,
        human_sims: int = 1500,
    ):
        self.buyin = buyin
        self.big_blind = big_blind
        self.small_blind = small_blind
        self.human_sims = human_sims
        self.rng = random.Random(seed)
        lineup = lineup or bots.DEFAULT_LINEUP
        self.n = 1 + len(lineup)

        self.game = TexasHoldEm(
            buyin=buyin, big_blind=big_blind, small_blind=small_blind,
            max_players=self.n,
        )
        self.seats: list[SeatMeta] = [
            SeatMeta(HUMAN_SEAT, "你", True, None)
        ] + [
            SeatMeta(i + 1, bots.PERSONALITIES[key].name, False, key)
            for i, key in enumerate(lineup)
        ]

        # per-hand transient state
        self.last_action: dict[int, str] = {}
        self.decisions: list[Decision] = []
        self.hand_no = 0
        self._winners: list[dict] = []
        self._fold_result: dict | None = None
        self._human_showdown: dict | None = None
        self._showdown: list[dict] = []
        self._log: list[dict] = []
        self._analysis_cache: dict | None = None
        # who has voluntarily acted in the current betting round (resets each street)
        self._acted: set[int] = set()
        self._round_phase: str = "PREHAND"

        # session P&L tracking for the human
        self._human_invested = buyin  # chips ever put on the table by the human

    # ------------------------------------------------------------------
    # hand lifecycle
    # ------------------------------------------------------------------
    def new_hand(self) -> None:
        """Rebuy busted players, then deal a fresh hand and let bots act up to the human."""
        for i, pl in enumerate(self.game.players):
            if pl.chips < self.big_blind:
                if self.seats[i].is_human:
                    self._human_invested += self.buyin - pl.chips
                pl.chips = self.buyin
        self.last_action = {}
        self.decisions = []
        self._winners = []
        self._fold_result = None
        self._human_showdown = None
        self._showdown = []
        self._log = []
        self._acted = set()
        self._analysis_cache = None
        self.hand_no += 1
        self.game.start_hand()
        self._round_phase = self.game.hand_phase.name  # PREFLOP
        # seed the action log with the posted blinds
        g = self.game
        self._log.append(self._log_entry(g.sb_loc, f"SB {self.small_blind}"))
        self._log.append(self._log_entry(g.bb_loc, f"BB {self.big_blind}"))

    def _log_entry(self, seat: int, desc: str) -> dict:
        return {
            "phase": self.game.hand_phase.name,
            "seat": seat,
            "name": self.seats[seat].name,
            "is_human": self.seats[seat].is_human,
            "desc": desc,
        }

    def is_hand_over(self) -> bool:
        return not self.game.is_hand_running()

    def current_is_human(self) -> bool:
        return (not self.is_hand_over()) and self.game.current_player == HUMAN_SEAT

    # ------------------------------------------------------------------
    # actions
    # ------------------------------------------------------------------
    def step_bot(self) -> dict | None:
        """Make the current bot act. Returns ``{seat, desc}`` or None if it's not a bot's turn."""
        if self.is_hand_over() or self.current_is_human():
            return None
        seat = self.game.current_player
        action, total = bots.decide(self.game, seat, self.seats[seat].personality, self.rng)
        desc = self._apply(seat, action, total)
        return {"seat": seat, "desc": desc}

    def apply_human_action(self, action: str, amount: int | None = None) -> dict:
        """Validate and apply the human's action; log it as a review decision."""
        if self.is_hand_over() or not self.current_is_human():
            raise ValueError("现在不是你的回合")

        try:
            action_type = ActionType[action.upper()]
        except KeyError:
            raise ValueError(f"未知操作: {action}")

        moves = self.game.get_available_moves()
        if action_type not in set(moves.action_types):
            raise ValueError(f"该操作当前不合法: {action}")

        total = None
        if action_type == ActionType.RAISE:
            if amount is None:
                raise ValueError("加注需要金额")
            total = int(amount)
            rng = moves.raise_range
            if not (rng.start <= total <= rng.stop - 1):
                raise ValueError(f"加注金额需在 {rng.start}–{rng.stop - 1} 之间")
            # snap to the chip denomination, staying within the legal range
            total = round(total / bots.CHIP_DENOM) * bots.CHIP_DENOM
            total = max(rng.start, min(total, rng.stop - 1))

        # log the decision against the analysis shown to the human this turn
        info = self.human_analysis() or {}
        self.decisions.append(Decision(
            phase=self.game.hand_phase.name,
            action=self._describe(action_type, total, HUMAN_SEAT),
            equity=info.get("equity", 0.0),
            pot_odds=info.get("pot_odds", 0.0),
            hand_type=info.get("hand_type", ""),
            to_call=info.get("to_call", 0),
            pot=info.get("pot", 0),
        ))

        desc = self._apply(HUMAN_SEAT, action_type, total)
        return {"seat": HUMAN_SEAT, "desc": desc}

    def _apply(self, seat: int, action_type: ActionType, total: int | None) -> str:
        desc = self._describe(action_type, total, seat)
        entry = self._log_entry(seat, desc)   # capture the street BEFORE take_action advances it
        # mark this seat as having acted in the current betting round
        phase = self.game.hand_phase.name
        if phase != self._round_phase:        # a new street started -> reset
            self._acted = set()
            self._round_phase = phase
        self._acted.add(seat)
        if action_type == ActionType.RAISE:
            self.game.take_action(ActionType.RAISE, total=total)
        else:
            self.game.take_action(action_type)
        self.last_action[seat] = desc
        self._log.append(entry)
        self._analysis_cache = None  # turn changed; human analysis is stale
        if self.is_hand_over():
            self._settle()
        return desc

    def _describe(self, action_type: ActionType, total: int | None, seat: int) -> str:
        if action_type == ActionType.RAISE:
            stack = self.game.players[seat].chips
            committed = self.game.player_bet_amount(seat)
            if total is not None and total >= committed + stack:
                return f"All-in {total}"
            return f"Raise to {total}"
        if action_type == ActionType.CALL:
            return f"Call {self.game.chips_to_call(seat)}"
        if action_type == ActionType.CHECK:
            return "Check"
        return "Fold"

    # ------------------------------------------------------------------
    # showdown / review
    # ------------------------------------------------------------------
    def _settle(self) -> None:
        """Capture winners after a hand ends (read from texasholdem's settle record).

        Winnings are aggregated per seat so a player who scoops several pots
        shows a single line, and any odd-split remainder is kept so the displayed
        amounts sum to the real pot. Display-only — the library already moved the
        actual chips into the winners' stacks.
        """
        self._winners = []
        history = self.game.hand_history
        if not history or not history.settle:
            return
        board = analysis.to_treys_list(self.game.board)
        totals: dict[int, int] = {}
        for _pot_id, (amount, _rank, winner_seats) in history.settle.pot_winners.items():
            if not winner_seats:
                continue
            share, remainder = divmod(amount, len(winner_seats))
            for idx, s in enumerate(winner_seats):
                totals[s] = totals.get(s, 0) + share + (remainder if idx == 0 else 0)
        winner_seats_all = set(totals)
        for s, amt in totals.items():
            hole = self.game.get_hand(s)
            htype, five, desc = "", None, None
            if hole and len(board) >= 3:
                made = analysis.best_five(board, analysis.to_treys_list(hole))
                htype = made["cn"]
                five = made["cards"]
                desc = made["desc"]
            self._winners.append({
                "seat": s, "name": self.seats[s].name,
                "amount": amt, "hand_type": htype, "five": five, "desc": desc,
            })

        self._compute_fold_result(board)
        self._compute_human_showdown(board, winner_seats_all)
        self._compute_showdown(board, totals)

    def _compute_showdown(self, board: list[int], totals: dict) -> None:
        """Rank every contesting player's made hand, strongest first (for the review)."""
        if len(board) < 3:
            return
        ranking = []
        for i in range(self.n):
            pl = self.game.players[i]
            hole = self.game.get_hand(i)
            if pl.state not in _LIVE_STATES or not hole:
                continue
            made = analysis.best_five(board, analysis.to_treys_list(hole))
            ranking.append({
                "seat": i, "name": self.seats[i].name, "is_human": self.seats[i].is_human,
                "cn": made["cn"], "desc": made["desc"], "five": made["cards"],
                "score": made["score"], "amount": totals.get(i, 0), "is_winner": i in totals,
            })
        ranking.sort(key=lambda r: r["score"])  # lower treys score = stronger hand
        rank, prev = 0, None
        for r in ranking:
            if r["score"] != prev:       # ties share a rank (dense ranking)
                rank += 1
                prev = r["score"]
            r["rank"] = rank
        self._showdown = ranking

    def _compute_human_showdown(self, board: list[int], winner_seats: set) -> None:
        """The human's best 5-card hand when they reached showdown (didn't fold).

        Lets the review show your made hand next to the winner's, so kicker /
        board-pair decisions are self-evident.
        """
        human = self.game.players[HUMAN_SEAT]
        hole = self.game.get_hand(HUMAN_SEAT)
        if human.state not in _LIVE_STATES or not hole or len(board) < 3:
            return
        made = analysis.best_five(board, analysis.to_treys_list(hole))
        if made:
            self._human_showdown = {
                "cards": made["cards"],
                "cn": made["cn"],
                "desc": made["desc"],
                "won": HUMAN_SEAT in winner_seats,
            }

    def _compute_fold_result(self, board: list[int]) -> None:
        """If the human folded but the board ran out, would their hand have won?

        Compares the human's hole cards against the actual winner's hand on the
        final five-card board. Only meaningful at a full showdown board.
        """
        human = self.game.players[HUMAN_SEAT]
        human_hole = self.game.get_hand(HUMAN_SEAT)
        if human.state != PlayerState.OUT or len(board) != 5 or not human_hole or not self._winners:
            return
        win_seat = self._winners[0]["seat"]
        win_hole = self.game.get_hand(win_seat)
        if not win_hole:
            return
        human_eval = analysis.best_hand_type(board, analysis.to_treys_list(human_hole))
        win_score = analysis.best_hand_type(board, analysis.to_treys_list(win_hole))["score"]
        if human_eval["score"] < win_score:
            outcome = "win"
        elif human_eval["score"] == win_score:
            outcome = "tie"
        else:
            outcome = "lose"
        self._fold_result = {
            "outcome": outcome,
            "hand_type": human_eval["cn"],
            "your_cards": [str(c) for c in human_hole],
            "winner_name": self.seats[win_seat].name,
        }

    # ------------------------------------------------------------------
    # analysis for the human's current decision
    # ------------------------------------------------------------------
    def human_analysis(self) -> dict | None:
        """Equity / pot odds / best hand type for the human — only on the human's turn."""
        if not self.current_is_human():
            return None
        if self._analysis_cache is not None:
            return self._analysis_cache

        hole = analysis.to_treys_list(self.game.get_hand(HUMAN_SEAT))
        board = analysis.to_treys_list(self.game.board)
        n_opp = sum(
            1 for i, pl in enumerate(self.game.players)
            if i != HUMAN_SEAT and pl.state in _LIVE_STATES
        )
        eq = analysis.equity(hole, board, n_opp, sims=self.human_sims, rng=self.rng)
        pot = sum(po.get_total_amount() for po in self.game.pots)
        # Pot odds should use the chips the human is actually eligible to win,
        # excluding side pots created by shorter all-ins. `chips_at_stake`
        # returns 0 before the human has contributed (e.g. first action from a
        # non-blind seat); there, by calling they become eligible for the whole
        # pot, so fall back to the grand total. `pot` is still shown for display.
        eligible_pot = self.game.chips_at_stake(HUMAN_SEAT) or pot
        to_call = self.game.chips_to_call(HUMAN_SEAT)
        hand = analysis.best_hand_type(board, hole)

        self._analysis_cache = {
            "equity": eq,
            "pot_odds": analysis.pot_odds(to_call, eligible_pot),
            "verdict": analysis.call_verdict(eq, to_call, eligible_pot),
            "hand_type": hand["cn"],
            "draws": analysis.draw_labels(board, hole),
            "to_call": to_call,
            "pot": pot,
            "opponents": n_opp,
        }
        return self._analysis_cache

    # ------------------------------------------------------------------
    # serialization
    # ------------------------------------------------------------------
    def snapshot(self, reveal: bool = False, message: str | None = None) -> dict:
        g = self.game
        running = g.is_hand_running()
        over = not running
        # reveal everyone's cards in the post-hand review
        reveal = reveal or over

        board_treys = analysis.to_treys_list(g.board)
        # "acted this round" only applies while a betting round is live and current
        round_live = running and g.hand_phase.name == self._round_phase
        seats = []
        for i in range(self.n):
            pl = g.players[i]
            meta = self.seats[i]
            cards = None
            hand = None
            if meta.is_human or reveal:
                hand = g.get_hand(i)
                cards = [str(c) for c in hand] if hand else None
            # at showdown, annotate each contesting player's made hand type
            hand_type = None
            if over and hand and pl.state in _LIVE_STATES and len(board_treys) >= 3:
                hand_type = analysis.best_hand_type(board_treys, analysis.to_treys_list(hand))["cn"]
            # is this still-in player settled for this betting round?
            #   True = acted & caught up, False = still owes an action, None = folded
            # A re-raise puts earlier callers back to TO_CALL, so they read as "to act" again.
            acted = None
            if running and pl.state in _LIVE_STATES:
                if pl.state == PlayerState.ALL_IN:
                    acted = True
                elif pl.state == PlayerState.TO_CALL:
                    acted = False
                else:  # IN — settled only if they actually checked/called this round
                    acted = round_live and i in self._acted
            seats.append({
                "seat": i,
                "name": meta.name,
                "is_human": meta.is_human,
                "personality": meta.personality,
                "personality_blurb": (
                    bots.PERSONALITIES[meta.personality].blurb if meta.personality else None
                ),
                "chips": pl.chips,
                "bet": g.player_bet_amount(i) if running else 0,
                "state": pl.state.name,
                "cards": cards,
                "hand_type": hand_type,
                "acted": acted,
                "last_action": self.last_action.get(i),
                "is_button": i == g.btn_loc and self.n > 0,
                "is_current": running and i == g.current_player,
            })

        pot_total = sum(po.get_total_amount() for po in g.pots) if running else 0
        snap = {
            "hand_no": self.hand_no,
            "phase": g.hand_phase.name if running else "SETTLE",
            "board": [str(c) for c in g.board],
            "pot": pot_total,
            "pots": [
                {"amount": po.get_total_amount(), "eligible": list(po.players_in_pot())}
                for po in g.pots
            ] if running else [],
            "button": g.btn_loc,
            "current_player": g.current_player if running else -1,
            "seats": seats,
            "is_human_turn": self.current_is_human(),
            "hand_over": over,
            "message": message,
            "human_pnl": g.players[HUMAN_SEAT].chips - self._human_invested,
            "blinds": {"sb": self.small_blind, "bb": self.big_blind},
            "log": self._log,   # live action log for the current hand (side panel)
        }

        if self.current_is_human():
            snap["analysis"] = self.human_analysis()
            moves = g.get_available_moves()
            rr = moves.raise_range
            snap["moves"] = {
                "actions": [a.name for a in moves.action_types],
                "to_call": g.chips_to_call(HUMAN_SEAT),
                "raise_min": rr.start if len(rr) else None,
                "raise_max": (rr.stop - 1) if len(rr) else None,
                "stack": g.players[HUMAN_SEAT].chips,
                "my_bet": g.player_bet_amount(HUMAN_SEAT),
            }
        else:
            snap["analysis"] = None
            snap["moves"] = None

        if over:
            snap["review"] = {
                "winners": self._winners,
                "decisions": [d.__dict__ for d in self.decisions],
                "fold_result": self._fold_result,
                "human_showdown": self._human_showdown,
                "showdown": self._showdown,
            }
        else:
            snap["review"] = None

        return snap
