"""Tutorial Room for Arena-AI.

Provides:
- Non-aggressive practice dummy with cyclable modes (Stand, Crouch, Block, Jump-Dash).
- Infinite timer and automatic health refill.
- Dynamic on-screen controls panel bound to active key bindings.
- Guided step-by-step interactive lesson mode with action verification.
- Free Practice mode toggle and live combat telemetry (hit count, combo, damage).
"""

from typing import Optional, Tuple
import pygame

from backend.ai.actions import Action
from backend.ai.base_agent import Agent
from backend.engine.constants import ARENA_WIDTH, ROUND_FRAMES
from backend.engine.moves import get_move
from backend.engine.state import FighterState, FightState
from backend.engine.step import make_initial_state, step
from frontend.assets import assets
from frontend.audio import audio
from frontend.camera_effects import CameraState
from frontend.draw_fighter import draw_fighter
from frontend.hud import draw_hud
from frontend.input_handler import DEFAULT_KEY_BINDINGS, InputHandler, current_bindings, get_human_action  # noqa: F401
from frontend.fantasy_ui import draw_obsidian_card, draw_text, GOLD_TEXT, GOLD_BRIGHT, PANEL_BORDER_GLOW, TEXT_WHITE, TEXT_MUTED
from frontend.theme import (
    BLACK,
    DARK_GREY,
    FLOOR_HEIGHT,
    GREY,
    HEALTH_GREEN,
    HEALTH_YELLOW,
    LIGHT_GREY,
    MENU_BG,
    MENU_HIGHLIGHT,
    P1_COLOUR,
    P2_COLOUR,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    TIMER_COLOUR,
    WHITE,
    get_arena_floor_y,
)


class DummyAgent(Agent):
    """Immortal dummy opponent that cycles between practice stances."""

    MODES = ["STAND", "CROUCH", "BLOCK ALL", "JUMP & DASH"]

    def __init__(self, character_name: str = "Steel"):
        super().__init__(name="Dummy", player=2, difficulty="LOW")
        self.character_name = character_name
        self.mode_index = 0
        self.frame_counter = 0

    def cycle_mode(self) -> str:
        self.mode_index = (self.mode_index + 1) % len(self.MODES)
        return self.current_mode

    @property
    def current_mode(self) -> str:
        return self.MODES[self.mode_index]

    def choose_action(self, state) -> Tuple[Action, dict]:
        self.frame_counter += 1
        mode = self.current_mode
        if mode == "STAND":
            return Action.IDLE, {}
        elif mode == "CROUCH":
            return Action.CROUCH, {}
        elif mode == "BLOCK ALL":
            return Action.BLOCK, {}
        elif mode == "JUMP & DASH":
            cycle = self.frame_counter % 120
            if cycle == 0:
                return Action.JUMP, {}
            elif cycle == 50:
                return Action.DASH, {}
            elif cycle == 80:
                return Action.BACKDASH, {}
            return Action.IDLE, {}
        return Action.IDLE, {}


LESSONS = [
    {
        "id": "move",
        "title": "Movement: Walk Forward and Back",
        "instruction": "Press A / D to advance towards or retreat from the dummy.",
        "target_actions": [Action.FORWARD, Action.BACK],
    },
    {
        "id": "dash",
        "title": "Dash & Backdash",
        "instruction": "Double-tap A or D to dash across the floor.",
        "target_actions": [Action.DASH, Action.BACKDASH],
    },
    {
        "id": "sidestep",
        "title": "3D Movement: Sidestep",
        "instruction": "Hold W / S to step into or out of the screen. Sidestep dodges straight attacks.",
        "target_actions": [Action.STEP_IN, Action.STEP_OUT, Action.FORWARD_IN, Action.FORWARD_OUT,
                           Action.BACK_IN, Action.BACK_OUT],
    },
    {
        "id": "jump",
        "title": "Jump",
        "instruction": "Press SPACE to jump into the air.",
        "target_actions": [Action.JUMP],
    },
    {
        "id": "crouch",
        "title": "Crouch",
        "instruction": "Hold C to crouch low under high attacks.",
        "target_actions": [Action.CROUCH],
    },
    {
        "id": "light_attack",
        "title": "Light Attacks",
        "instruction": "Press J (Light Punch) or U (Light Kick) for rapid strikes.",
        "target_actions": [Action.LIGHT, Action.LIGHT_KICK, Action.CROUCH_JAB, Action.CROUCH_KICK],
    },
    {
        "id": "heavy_attack",
        "title": "Heavy Attacks",
        "instruction": "Press K (Heavy Punch) or I (Heavy Kick) for high-impact blows.",
        "target_actions": [Action.HEAVY, Action.HEAVY_KICK, Action.LOW_SWEEP, Action.OVERHEAD],
    },
    {
        "id": "block",
        "title": "Guard Defense",
        "instruction": "Hold L to guard. Deflects incoming attacks.",
        "target_actions": [Action.BLOCK, Action.BLOCK_LOW],
    },
    {
        "id": "special",
        "title": "Special Moves",
        "instruction": "Press O (Special) neutral or with directional inputs (Forward/Back/Down).",
        "target_actions": [Action.SPECIAL_NEUTRAL, Action.SPECIAL_FORWARD, Action.SPECIAL_BACK, Action.SPECIAL_DOWN],
    },
    {
        "id": "super",
        "title": "Super Move",
        "instruction": "Press P to unleash your warrior's Super Attack!",
        "target_actions": [Action.SUPER],
    },
    {
        "id": "signature",
        "title": "Signature Move",
        "instruction": "Press H for your fighter's Signature Move (recharges in 7 seconds).",
        "target_actions": [Action.SIGNATURE],
    },
    {
        "id": "throw",
        "title": "Throw Grab",
        "instruction": "Press J + U simultaneously to grab through enemy blocks.",
        "target_actions": [Action.THROW],
    },
    {
        "id": "burst",
        "title": "Defensive Burst",
        "instruction": "Press L + O simultaneously to perform a burst knockback.",
        "target_actions": [Action.BURST],
    },
    {
        "id": "combo",
        "title": "Combo Strings",
        "instruction": "Chain multiple attacks together to land a 3-Hit combo!",
        "target_actions": [],  # Verified via combo_hits >= 3
    },
]


def _glass(surface, rect, alpha, border):
    """Translucent dark panel so the 3D scene shows through."""
    panel = pygame.Surface(rect.size, pygame.SRCALPHA)
    pygame.draw.rect(panel, (10, 12, 22, alpha), panel.get_rect(), border_radius=10)
    surface.blit(panel, rect.topleft)
    pygame.draw.rect(surface, border, rect, 1, border_radius=10)


def _format_key(k) -> str:
    if not isinstance(k, int):  # a binding may hold several keys; show the first
        k = list(k)[0] if k else 0
    name = pygame.key.name(k).upper()
    return name if name else str(k)


def run_tutorial(
    surface: pygame.Surface,
    clock: pygame.time.Clock,
    warrior_name: str = "Golden",
    settings: dict | None = None,
) -> None:
    """Run interactive Tutorial Room."""
    audio.play_music("music_fight")
    font_large = pygame.font.Font(None, 34)
    font_medium = pygame.font.Font(None, 28)
    font_med = pygame.font.Font(None, 24)
    font_small = pygame.font.Font(None, 18)

    arena_name = "arena_moonlit_bamboo"
    arena_bg = assets.get_arena(arena_name, size=(SCREEN_WIDTH, SCREEN_HEIGHT))
    floor_y = get_arena_floor_y(arena_name, SCREEN_HEIGHT)
    ARENA_OFFSET_X = (SCREEN_WIDTH - ARENA_WIDTH) // 2

    dummy_char = "Steel" if warrior_name != "Steel" else "Golden"
    dummy_agent = DummyAgent(dummy_char)

    state = make_initial_state(warrior_name, dummy_char)
    state.fighter1.meter = 100.0  # Full meter for practice
    state.fighter1.signature_cooldown = 0
    camera = CameraState(SCREEN_WIDTH, SCREEN_HEIGHT)

    # Same real-3D renderer as the fights (falls back to the 2D sprites if
    # OpenGL is unavailable or the player picked 2D graphics).
    from frontend import fight_screen as _fs
    r3d = None
    if _fs._resolve_renderer_mode(None, settings) == "3d":
        r3d = _fs._get_renderer3d()
        if r3d is not None:
            try:
                r3d.setup(warrior_name, dummy_char, arena_name)
                r3d.reset_round()
            except Exception as exc:
                _fs._disable_3d(exc)
                r3d = None

    current_lesson_idx = 0
    show_controls = True
    free_practice_mode = False
    lesson_success_timer = 0
    stats_damage_last_hit = 0.0
    last_p2_health = 1.0

    while True:
        clock.tick(60)

        # Handle events
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                audio.stop_music()
                return
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    # Exit tutorial
                    audio.play_sfx("menu_back")
                    audio.stop_music()
                    return
                elif event.key == pygame.K_TAB:
                    # Cycle dummy mode
                    new_mode = dummy_agent.cycle_mode()
                    audio.play_sfx("menu_select")
                elif event.key == pygame.K_F2:
                    show_controls = not show_controls
                elif event.key == pygame.K_F1:
                    # Toggle Free Practice mode
                    free_practice_mode = not free_practice_mode
                    audio.play_sfx("menu_select")

        # Human action and Dummy action
        can_act1 = (
            (
                state.fighter1.current_action == Action.IDLE
                or not state.fighter1.busy
                and not state.fighter1.is_knocked_down
            )
            or state.fighter1.cancel_available
        )
        action1 = get_human_action(
            state.fighter2.x,
            state.fighter1.x,
            in_air=state.fighter1.in_air,
            can_act=can_act1,
            enable_shield_wall=False,
        )
        action2, _ = dummy_agent.choose_action(state)

        # Step engine
        prev_state = state
        state = step(state, action1, action2)

        # Infinite Practice: Refill health automatically if low, and keep meter up
        if state.fighter1.health <= 0.20 or state.fighter2.health <= 0.20:
            state.fighter1.health = 1.0
            state.fighter2.health = 1.0
            state.fighter1.meter = 100.0
            state.fighter2.meter = 100.0
            state.fighter2.is_knocked_down = False
            state.fighter2.knockdown_frames = 0
            state.fighter1.is_knocked_down = False
            state.fighter1.knockdown_frames = 0

        # Keep round timer pegged so it never expires
        state.round_frames_left = ROUND_FRAMES
        state.round_over = False
        state.match_over = False

        # Measure damage per hit
        if state.fighter2.health < last_p2_health:
            stats_damage_last_hit = (last_p2_health - state.fighter2.health) * 100.0
        last_p2_health = state.fighter2.health

        # Lesson verification
        if not free_practice_mode and current_lesson_idx < len(LESSONS):
            lesson = LESSONS[current_lesson_idx]
            passed = False
            if lesson["id"] == "combo":
                if state.fighter1.combo_hits >= 3:
                    passed = True
            elif action1 in lesson["target_actions"] or state.fighter1.current_action in lesson["target_actions"]:
                passed = True

            if passed and lesson_success_timer == 0:
                lesson_success_timer = 45  # frames to display success before advancing
                audio.play_sfx("mission_complete")

        if lesson_success_timer > 0:
            lesson_success_timer -= 1
            if lesson_success_timer == 0:
                current_lesson_idx += 1
                if current_lesson_idx >= len(LESSONS):
                    free_practice_mode = True

        # Render Fight Scene (3D)
        if r3d is not None:
            try:
                r3d.push_step(prev_state, state)
                surface.blit(r3d.render(state, 0.0, 1.0 / 60.0), (0, 0))
            except Exception as exc:  # GL failure: continue with the 2D sprites
                _fs._disable_3d(exc)
                r3d = None
        # 2D fallback
        viewport = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT)) if r3d is None else None
        if r3d is None:
            camera.update(ARENA_OFFSET_X + state.fighter1.x, ARENA_OFFSET_X + state.fighter2.x, floor_y)

            viewport.blit(arena_bg, (0, 0))

            # Render projectiles
            for p in state.projectiles:
                px = ARENA_OFFSET_X + int(p.x)
                py = floor_y - int(p.y) - 10
                col = (255, 200, 50) if p.owner == 1 else (255, 80, 80)
                pygame.draw.circle(viewport, col, (px, py), 12)
                pygame.draw.circle(viewport, (255, 255, 255), (px, py), 7)

            # Render fighters
            facing1 = (state.fighter1.x < state.fighter2.x)
            facing2 = (state.fighter2.x < state.fighter1.x)
            draw_fighter(
                viewport, state.fighter1, facing1,
                arena_offset_x=ARENA_OFFSET_X, ground_y=floor_y,
                player_num=1, is_mirror=False, is_human=True
            )
            draw_fighter(
                viewport, state.fighter2, facing2,
                arena_offset_x=ARENA_OFFSET_X, ground_y=floor_y,
                player_num=2, is_mirror=(dummy_char == warrior_name), is_human=False
            )

            camera.present(viewport, surface, (0, 0))

        # Standard HUD
        draw_hud(
            surface, state, font_medium, font_small,
            hit_flash=0, trail1=state.fighter1.health, trail2=state.fighter2.health,
            combo1=state.fighter1.combo_hits, combo2=state.fighter2.combo_hits,
            diff1=None, diff2=None, sparks=None
        )

        # --------------------------------------------------------------
        # Overlays: kept off the fighters so the 3D scene stays visible.
        #   lesson card  -> bottom centre (over the floor)
        #   telemetry    -> one slim strip under the HUD
        #   controls     -> narrow translucent list on the right (F2 hides)
        # --------------------------------------------------------------
        card_rect = pygame.Rect(SCREEN_WIDTH // 2 - 310, SCREEN_HEIGHT - 128, 620, 88)
        passed = lesson_success_timer > 0
        _glass(surface, card_rect, 200, (100, 255, 120) if passed else GOLD_TEXT)
        if free_practice_mode:
            title = "FREE PRACTICE MODE"
            inst = "Practice every move and combo freely against the dummy."
            status = "[TAB] Dummy stance   ·   [F1] Back to lessons   ·   [F2] Controls"
            t_col = GOLD_BRIGHT
        else:
            cur_l = LESSONS[min(current_lesson_idx, len(LESSONS) - 1)]
            title = f"LESSON {current_lesson_idx + 1}/{len(LESSONS)}  ·  {cur_l['title']}"
            inst = cur_l["instruction"]
            status = "PASSED!  NICE WORK!" if passed else "[TAB] Dummy stance   ·   [F1] Free practice   ·   [F2] Controls"
            t_col = (100, 255, 120) if passed else GOLD_BRIGHT
        draw_text(surface, title, 18, t_col, role="ui", center=(card_rect.centerx, card_rect.y + 20),
                  max_width=card_rect.width - 30)
        draw_text(surface, inst, 15, TEXT_WHITE, role="body", center=(card_rect.centerx, card_rect.y + 46),
                  max_width=card_rect.width - 30)
        draw_text(surface, status, 12, (120, 255, 140) if passed else TEXT_MUTED, role="ui",
                  center=(card_rect.centerx, card_rect.y + 70), max_width=card_rect.width - 30)

        # Telemetry strip
        strip = pygame.Rect(20, 96, 470, 24)
        _glass(surface, strip, 170, (70, 80, 110))
        x = strip.x + 12
        for txt, col in ((f"Input {action1.name}", (160, 220, 255)),
                         (f"Combo {state.fighter1.combo_hits}", (255, 215, 80)),
                         (f"Last hit {stats_damage_last_hit:.1f} HP", (255, 140, 140)),
                         (f"Dummy {dummy_agent.current_mode}", (120, 255, 140))):
            r = draw_text(surface, txt, 12, col, role="ui", midleft=(x, strip.centery))
            x = r.right + 16

        # Controls list (toggle with F2)
        if show_controls:
            b = current_bindings()
            rows = [
                ("Walk / Dash", f"{_format_key(b['left'])} / {_format_key(b['right'])}"),
                ("3D Step", f"{_format_key(b.get('step_in', 0))} / {_format_key(b.get('step_out', 0))}"),
                ("Jump / Crouch", f"{_format_key(b['jump'])} / {_format_key(b['crouch'])}"),
                ("Punch L / H", f"{_format_key(b['light_punch'])} / {_format_key(b['heavy_punch'])}"),
                ("Kick L / H", f"{_format_key(b['light_kick'])} / {_format_key(b['heavy_kick'])}"),
                ("Block", _format_key(b['block'])),
                ("Special / Super", f"{_format_key(b['special'])} / {_format_key(b['super'])}"),
                ("Signature", _format_key(b.get('signature', 0))),
                ("Throw", f"{_format_key(b['light_punch'])}+{_format_key(b['light_kick'])}"),
                ("Burst", f"{_format_key(b['block'])}+{_format_key(b['special'])}"),
            ]
            ctrl_rect = pygame.Rect(SCREEN_WIDTH - 214, 96, 194, 30 + len(rows) * 18)
            _glass(surface, ctrl_rect, 140, (70, 80, 110))
            draw_text(surface, "CONTROLS", 12, GOLD_TEXT, role="ui", midleft=(ctrl_rect.x + 10, ctrl_rect.y + 14))
            y_c = ctrl_rect.y + 32
            for label, keys in rows:
                draw_text(surface, label, 12, TEXT_MUTED, role="body", midleft=(ctrl_rect.x + 10, y_c))
                draw_text(surface, keys, 12, TEXT_WHITE, role="ui", midright=(ctrl_rect.right - 10, y_c))
                y_c += 18

        # Exit instruction at bottom
        draw_text(surface, "Press ESC to exit Tutorial Room", 12, (180, 180, 200), role="ui",
                  center=(SCREEN_WIDTH // 2, SCREEN_HEIGHT - 20))

        pygame.display.flip()
