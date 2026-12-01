"""3D-floor behaviour layered on top of any AI agent.

The core agents (FSM, search, learned policies) reason about the classic
left/right fight line and never output depth actions. DepthSteer adjusts their
chosen action each frame so a computer opponent still plays the 3D floor:

  * lines up with the opponent when it has drifted off the fight line,
  * sometimes sidesteps an incoming attack (chance scales with difficulty),
  * uses its character's Signature move when it is ready and in range.

It only rewrites movement/idle choices (and occasionally swaps in the
Signature), so the inner agent's attacks, blocks and combos are untouched.
Deterministic for a given seed.
"""

from __future__ import annotations

import random

from backend.ai.actions import Action
from backend.engine.constants import DEPTH_HIT_TOLERANCE
from backend.engine.moves import get_move

# Per difficulty: (sidestep chance when an attack starts nearby, signature chance per frame)
_PROFILE = {
    "LOW": (0.05, 0.006),
    "MEDIUM": (0.14, 0.012),
    "HIGH": (0.24, 0.02),
    "HELL": (0.34, 0.03),
}
_DEFAULT_PROFILE = _PROFILE["MEDIUM"]

_REWRITABLE = (Action.IDLE, Action.FORWARD, Action.BACK, Action.CROUCH)
_ALIGN = {
    (Action.IDLE, 1): Action.STEP_IN, (Action.IDLE, -1): Action.STEP_OUT,
    (Action.FORWARD, 1): Action.FORWARD_IN, (Action.FORWARD, -1): Action.FORWARD_OUT,
    (Action.BACK, 1): Action.BACK_IN, (Action.BACK, -1): Action.BACK_OUT,
}
SIDESTEP_FRAMES = 12
ALIGN_THRESHOLD = 18.0


def _free(f) -> bool:
    return (f.attack_phase == "none" and f.hitstun <= 0 and f.blockstun <= 0
            and f.recovery <= 0 and not f.in_air and not f.is_knocked_down and not f.is_thrown)


class DepthSteer:
    """Per-fighter 3D-floor steering for an AI-controlled player."""

    def __init__(self, player: int, difficulty: str | None = None, seed: int = 0):
        self.player = 1 if player == 1 else 2
        self.dodge_chance, self.signature_chance = _PROFILE.get(
            str(difficulty or "").upper(), _DEFAULT_PROFILE)
        self.rng = random.Random(seed * 7919 + self.player)
        self.sidestep_left = 0
        self.sidestep_dir = 1
        self._seen_attack = None

    def reset(self) -> None:
        self.sidestep_left = 0
        self._seen_attack = None

    def adjust(self, action: Action, state) -> Action:
        me = state.fighter1 if self.player == 1 else state.fighter2
        opp = state.fighter2 if self.player == 1 else state.fighter1
        dz = opp.z - me.z
        dist = abs(opp.x - me.x)

        # A new enemy attack starting close by: maybe sidestep it.
        attack_key = (opp.current_action, opp.attack_phase == "startup")
        if opp.attack_phase == "startup" and attack_key != self._seen_attack:
            if (dist < 160.0 and _free(me) and action in _REWRITABLE
                    and self.rng.random() < self.dodge_chance):
                self.sidestep_left = SIDESTEP_FRAMES
                # Step away from the opponent's side of the line (random if level).
                if abs(dz) > 1.0:
                    self.sidestep_dir = -1 if dz > 0 else 1
                else:
                    self.sidestep_dir = self.rng.choice((1, -1))
                # Do not run off the floor edge.
                if abs(me.z) > 110.0:
                    self.sidestep_dir = -1 if me.z > 0 else 1
        self._seen_attack = attack_key if opp.attack_phase == "startup" else None

        if self.sidestep_left > 0:
            self.sidestep_left -= 1
            if action in _REWRITABLE and _free(me):
                return Action.STEP_IN if self.sidestep_dir > 0 else Action.STEP_OUT

        # Signature move when ready and the opponent is in its range.
        if me.signature_cooldown <= 0 and _free(me) and action in _REWRITABLE + (Action.LIGHT, Action.HEAVY):
            move = get_move(me.character_name, Action.SIGNATURE)
            if move is not None:
                reach = move.reach + (move.lunge * move.startup if move.lunge else 0.0)
                if (dist <= reach + 10.0 and abs(dz) <= DEPTH_HIT_TOLERANCE + move.depth_reach
                        and opp.health > 0 and self.rng.random() < self.signature_chance):
                    return Action.SIGNATURE

        # Off the fight line: walk diagonally back onto it.
        if abs(dz) > ALIGN_THRESHOLD and action in (Action.IDLE, Action.FORWARD, Action.BACK) and _free(me):
            return _ALIGN[(action, 1 if dz > 0 else -1)]
        return action


def make_depth_steer(agent, player: int, seed: int = 0) -> DepthSteer:
    """DepthSteer tuned to the agent's difficulty (if it has one)."""
    return DepthSteer(player, getattr(agent, "difficulty", None), seed)
