"""3D floor (depth axis), sidesteps, Signature moves and their controls."""

import json
import os

import pytest

from backend.ai.actions import ALL_ACTIONS, Action
from backend.engine.constants import (
    ARENA_HALF_DEPTH,
    DEPTH_HIT_TOLERANCE,
    SIGNATURE_COOLDOWN_FRAMES,
    SIGNATURE_START_COOLDOWN,
)
from backend.engine.moves import SIGNATURE_MOVES, get_move
from backend.engine.step import make_initial_state, new_round, step
from backend.learning.config import ACTION_DIM


def _run(state, actions1, actions2=None):
    actions2 = actions2 or [Action.IDLE] * len(actions1)
    for a1, a2 in zip(actions1, actions2):
        state = step(state, a1, a2)
    return state


def _close(c1="Golden", c2="Golden", gap=90.0):
    s = make_initial_state(c1, c2)
    s.fighter1.x = 400.0 - gap / 2
    s.fighter2.x = 400.0 + gap / 2
    s.fighter1.signature_cooldown = s.fighter2.signature_cooldown = 0
    return s


# --- action space -------------------------------------------------------

def test_new_actions_stay_outside_learned_action_space():
    for a in (Action.STEP_IN, Action.STEP_OUT, Action.SIGNATURE, Action.FORWARD_IN,
              Action.FORWARD_OUT, Action.BACK_IN, Action.BACK_OUT):
        assert a.value >= ACTION_DIM
        assert a in ALL_ACTIONS


# --- depth movement -----------------------------------------------------

def test_step_in_and_out_move_along_depth_and_clamp():
    s = make_initial_state()
    s = _run(s, [Action.STEP_IN] * 20)
    assert s.fighter1.z > 40.0
    s = _run(s, [Action.STEP_IN] * 400)
    assert s.fighter1.z == pytest.approx(ARENA_HALF_DEPTH)
    s = _run(s, [Action.STEP_OUT] * 800)
    assert s.fighter1.z == pytest.approx(-ARENA_HALF_DEPTH)


def test_diagonal_walk_moves_in_x_and_z():
    s = make_initial_state()
    x0 = s.fighter1.x
    s = _run(s, [Action.FORWARD_IN] * 10)
    assert s.fighter1.x > x0
    assert s.fighter1.z > 0.0


def test_idle_fighters_drift_back_onto_the_fight_line():
    s = make_initial_state()
    s = _run(s, [Action.STEP_IN] * 30)
    gap = abs(s.fighter1.z - s.fighter2.z)
    s = _run(s, [Action.IDLE] * 60)
    assert abs(s.fighter1.z - s.fighter2.z) < gap * 0.2


def test_z_resets_each_round():
    s = make_initial_state()
    s = _run(s, [Action.STEP_IN] * 30)
    s = new_round(s)
    assert s.fighter1.z == 0.0 and s.fighter2.z == 0.0
    assert s.fighter1.signature_cooldown == SIGNATURE_START_COOLDOWN


def test_classic_line_play_is_unchanged_when_nobody_steps():
    s = make_initial_state("Crimson", "Steel")
    s = _run(s, [Action.FORWARD] * 40 + [Action.HEAVY] * 30, [Action.FORWARD] * 40 + [Action.LIGHT] * 30)
    assert s.fighter1.z == 0.0 and s.fighter2.z == 0.0


# --- hits on the 3D floor -----------------------------------------------

def test_sidestep_dodges_a_linear_attack():
    hit = _run(_close(), [Action.IDLE] * 30, [Action.HEAVY] + [Action.IDLE] * 29)
    assert hit.fighter1.health < 1.0

    # P1 steps into the screen as P2's heavy punch winds up: it whiffs.
    dodge = _run(_close(), [Action.STEP_IN] * 30, [Action.HEAVY] + [Action.IDLE] * 29)
    assert dodge.fighter1.health == pytest.approx(1.0)


def test_attack_misses_beyond_depth_tolerance():
    s = _close()
    s.fighter2.z = DEPTH_HIT_TOLERANCE + 60.0
    s = _run(s, [Action.HEAVY] + [Action.IDLE] * 25)
    assert s.fighter2.health == pytest.approx(1.0)


def test_titan_quake_hits_across_the_whole_depth():
    s = _close("Steel", "Golden", gap=150.0)
    s.fighter2.z = 120.0
    s = _run(s, [Action.SIGNATURE] + [Action.IDLE] * 30, [Action.STEP_IN] * 31)
    assert s.fighter2.health < 1.0


def test_projectile_flies_in_its_lane():
    s = make_initial_state("Shadow", "Golden")
    s.fighter2.z = 80.0
    s.fighter2.x = s.fighter1.x + 250
    for _ in range(80):
        s = step(s, Action.SPECIAL_NEUTRAL if s.frame == 0 else Action.IDLE, Action.STEP_IN)
    assert s.fighter2.health == pytest.approx(1.0)


def test_depth_offset_lets_fighters_pass():
    s = make_initial_state()
    s.fighter1.x, s.fighter2.x = 395.0, 405.0
    s.fighter1.z, s.fighter2.z = -60.0, 60.0
    s = step(s, Action.STEP_OUT, Action.STEP_IN)
    assert abs(s.fighter1.x - s.fighter2.x) < 30.0  # not pushed apart


# --- signature moves ----------------------------------------------------

@pytest.mark.parametrize("char", ["Crimson", "Steel", "Shadow", "Golden"])
def test_every_fighter_has_a_signature_that_lands(char):
    move = get_move(char, Action.SIGNATURE)
    assert move is SIGNATURE_MOVES[char] and move.is_signature
    s = _close(char, "Golden", gap=80.0)
    s = _run(s, [Action.SIGNATURE] + [Action.IDLE] * 40)
    assert s.fighter2.health < 1.0
    assert s.fighter1.signature_cooldown > 0


def test_signature_cooldown_blocks_reuse():
    s = _close("Golden", "Golden", gap=300.0)
    s = step(s, Action.SIGNATURE, Action.IDLE)
    assert s.fighter1.current_action == Action.SIGNATURE
    assert s.fighter1.signature_cooldown == SIGNATURE_COOLDOWN_FRAMES
    s = _run(s, [Action.IDLE] * 60)
    s = step(s, Action.SIGNATURE, Action.IDLE)
    assert s.fighter1.attack_phase == "none"


def test_signature_not_ready_at_round_start():
    s = make_initial_state()
    s = step(s, Action.SIGNATURE, Action.IDLE)
    assert s.fighter1.attack_phase == "none"


def test_signature_blockstun_matches_on_block_formula():
    for move in SIGNATURE_MOVES.values():
        assert move.blockstun == (move.active - 1) + move.recovery + move.on_block


def test_crimson_rush_travels_forward():
    s = _close("Crimson", "Golden", gap=250.0)
    x0 = s.fighter1.x
    s = _run(s, [Action.SIGNATURE] + [Action.IDLE] * 12)
    assert s.fighter1.x > x0 + 50.0


def test_engine_stays_deterministic_with_depth_and_signatures():
    seq1 = [Action.STEP_IN] * 10 + [Action.FORWARD_OUT] * 20 + [Action.IDLE] * 150 + [Action.SIGNATURE] + [Action.IDLE] * 40
    seq2 = [Action.BACK_IN] * 15 + [Action.FORWARD] * 30 + [Action.HEAVY] + [Action.IDLE] * 175
    a = _run(make_initial_state("Crimson", "Shadow"), seq1, seq2)
    b = _run(make_initial_state("Crimson", "Shadow"), seq1, seq2)
    assert (a.fighter1.x, a.fighter1.z, a.fighter2.health) == (b.fighter1.x, b.fighter1.z, b.fighter2.health)


# --- AI depth steering --------------------------------------------------

def test_depth_steer_walks_back_onto_the_line():
    from backend.ai.depth import DepthSteer
    s = make_initial_state()
    s.fighter2.z = 100.0
    steer = DepthSteer(2, "MEDIUM", seed=1)
    assert steer.adjust(Action.FORWARD, s) == Action.FORWARD_OUT
    assert steer.adjust(Action.HEAVY, s) == Action.HEAVY  # attacks are untouched


def test_depth_steer_uses_signature_when_ready():
    from backend.ai.depth import DepthSteer
    s = _close("Golden", "Golden", gap=80.0)
    steer = DepthSteer(1, "HELL", seed=3)
    steer.signature_chance = 1.0
    assert steer.adjust(Action.IDLE, s) == Action.SIGNATURE
    s.fighter1.signature_cooldown = 10
    assert steer.adjust(Action.IDLE, s) == Action.IDLE


# --- controls -----------------------------------------------------------

@pytest.fixture
def pg():
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    import pygame
    pygame.init()
    return pygame


class _Keys(dict):
    def __getitem__(self, k):
        return self.get(k, False)


def _press(handler, pg, *codes, enemy_x=600.0, my_x=200.0):
    return handler.get_action(enemy_x, my_x, keys=_Keys({c: True for c in codes}))


def test_wasd_moves_on_the_3d_floor(pg):
    from frontend.input_handler import InputHandler
    h = InputHandler(player=1, controller_index=-1)
    assert _press(h, pg, pg.K_w) == Action.STEP_IN
    h.reset()
    assert _press(h, pg, pg.K_s) == Action.STEP_OUT
    h.reset()
    assert _press(h, pg, pg.K_w, pg.K_d) == Action.FORWARD_IN
    h.reset()
    assert _press(h, pg, pg.K_s, pg.K_a) == Action.BACK_OUT
    h.reset()
    assert _press(h, pg, pg.K_SPACE) == Action.JUMP
    h.reset()
    assert _press(h, pg, pg.K_c) == Action.CROUCH
    h.reset()
    assert _press(h, pg, pg.K_h) == Action.SIGNATURE


def test_player2_arrows_step_in_depth(pg):
    from frontend.input_handler import InputHandler
    h = InputHandler(player=2, controller_index=-1)
    assert _press(h, pg, pg.K_UP, enemy_x=200.0, my_x=600.0) == Action.STEP_IN
    h.reset()
    assert _press(h, pg, pg.K_RSHIFT, enemy_x=200.0, my_x=600.0) == Action.JUMP


def test_old_controls_file_does_not_bind_jump_to_w(pg, tmp_path):
    from frontend.input_handler import load_bindings
    path = tmp_path / "controls.json"
    path.write_text(json.dumps({"p1": {"jump": [pg.K_w], "crouch": [pg.K_s], "block": [pg.K_n]}}),
                    encoding="utf-8")
    b = load_bindings(1, str(path))
    assert b["jump"] == pg.K_SPACE and b["crouch"] == pg.K_c
    assert b["block"] == pg.K_n  # other custom keys survive
