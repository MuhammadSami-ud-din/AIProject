"""Cinematic campaign cut-scene: the pre-battle story told with the real-3D renderer.

The two fighters stand in the battle's actual 3D arena while a scripted camera
films them: a slow establishing orbit for scene narration, an over-the-shoulder
push-in on whoever is speaking, and a low heroic "versus" shot before the fight.
Text sits in film-style overlays (letterbox, chapter title card, narration
subtitles, portrait dialogue box) drawn with the game's own fonts.

story_screen() in campaign_screens.py uses this when 3D is available and falls
back to the 2D comic layout otherwise.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pygame

from backend.ai.actions import Action
from backend.engine.step import make_initial_state, step as engine_step
from frontend import assets
from frontend.fantasy_ui import GOLD_BRIGHT, GOLD_TEXT, TEXT_MUTED, draw_text, render_text, render_title
from frontend.theme import SCREEN_HEIGHT, SCREEN_WIDTH

LETTERBOX = 50
CX = SCREEN_WIDTH // 2

# Speaker accent colours (match the fighters' 3D accents / HUD palettes).
ACCENT = {
    "Crimson": (255, 92, 80),
    "Steel": (120, 185, 255),
    "Shadow": (190, 130, 255),
    "Golden": (255, 205, 90),
}
CREAM = (238, 230, 210)

# Engine x of the two fighters during the cut-scene (closer than a fight start).
LEFT_X, RIGHT_X = 290.0, 510.0
_PX = 0.01  # engine px -> metres
XL, XR = (LEFT_X - 400.0) * _PX, (RIGHT_X - 400.0) * _PX


def _ease(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return u * u * (3.0 - 2.0 * u)


def _wrap(text: str, size: int, role: str, max_w: int) -> List[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if not cur or render_text(trial, size, CREAM, role).get_width() <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


class StoryCinematic:
    """Owns the 3D scene + camera for one cut-scene and draws each frame."""

    def __init__(self, r3d, battle: Dict[str, Any], warrior: str, arena_name: str):
        self.r3d = r3d
        self.battle = battle
        self.warrior = warrior
        self.opponent = battle.get("opponent", "Crimson")
        r3d.setup(warrior, self.opponent, arena_name)
        r3d.reset_round()
        s = make_initial_state(warrior, self.opponent)
        s.fighter1.x, s.fighter2.x = LEFT_X, RIGHT_X
        self.state = s
        self.prev = None
        self.eye: Optional[np.ndarray] = None
        self.target: Optional[np.ndarray] = None
        self.time = 0.0
        self.step_index = -1
        self.step_time = 0.0
        self.gesture = 0           # frames left in the speaker's step-in/step-back gesture
        self.gesture_side = None
        self._gradient: Optional[pygame.Surface] = None

    # ------------------------------------------------------------------
    # Simulation + camera
    # ------------------------------------------------------------------
    def _on_new_step(self, step: Dict[str, str]) -> None:
        self.step_time = 0.0
        side = step.get("side")
        if step.get("type") == "dialogue" and side in ("left", "right"):
            self.gesture, self.gesture_side = 20, side
        else:
            self.gesture, self.gesture_side = 0, None

    def _advance_world(self) -> None:
        """One 60 Hz engine step: idle, except the speaker's small step-forward-and-back gesture."""
        a1 = a2 = Action.IDLE
        if self.gesture > 0:
            act = Action.FORWARD if self.gesture > 10 else Action.BACK
            if self.gesture_side == "left":
                a1 = act
            else:
                a2 = act
            self.gesture -= 1
        s = self.state
        s.round_frames_left = 3600  # the cut-scene never times out
        ns = engine_step(s, a1, a2)
        self.r3d.push_step(self.prev if self.prev is not None else s, ns)
        self.prev, self.state = ns, ns

    def _shot(self, step: Dict[str, str], beat: int) -> Tuple[np.ndarray, np.ndarray]:
        """Camera (eye, target) for the current step; `beat` counts narration beats."""
        t = self.step_time
        kind = step.get("type")
        side = step.get("side")
        if kind == "versus":
            push = min(1.0, t / 3.0)
            return (np.array((0.0, 0.62, 5.6 - 0.9 * push)), np.array((0.0, 1.22, 0.0)))
        if kind == "dialogue" and side == "left":
            sway = math.sin(self.time * 0.35) * 0.08
            return (np.array((XL + 2.7 + sway, 1.62, 2.7)), np.array((XL + 0.45, 1.05, 0.0)))
        if kind == "dialogue" and side == "right":
            sway = math.sin(self.time * 0.35) * 0.08
            return (np.array((XR - 2.7 + sway, 1.62, 2.7)), np.array((XR - 0.45, 1.05, 0.0)))
        # narration: alternate a high establishing orbit and a low tracking dolly
        if beat % 2 == 0:
            a = -0.55 + 0.07 * t
            r = 7.2 - 0.25 * min(1.0, t / 6.0)
            return (np.array((math.sin(a) * r, 2.5, math.cos(a) * r)), np.array((0.0, 1.05, 0.0)))
        a = 0.5 - 0.06 * t
        return (np.array((math.sin(a) * 5.4, 1.05, math.cos(a) * 5.4)), np.array((0.0, 1.3, 0.0)))

    # ------------------------------------------------------------------
    # Frame
    # ------------------------------------------------------------------
    def render(self, surface: pygame.Surface, steps: List[Dict[str, str]], step_index: int,
               char_index: int, dt: float, frame_counter: int) -> None:
        step = steps[min(step_index, len(steps) - 1)]
        if step_index != self.step_index:
            self.step_index = step_index
            self._on_new_step(step)
        self.time += dt
        self.step_time += dt
        self._advance_world()

        beat = sum(1 for s in steps[:step_index] if s.get("type") == "narration")
        eye, target = self._shot(step, beat)
        if self.eye is None:
            self.eye, self.target = eye, target
        else:
            k = 1.0 - math.exp(-dt * (2.2 if step.get("type") == "narration" else 3.4))
            self.eye = self.eye + (eye - self.eye) * k
            self.target = self.target + (target - self.target) * k
        self.r3d.camera.override = (self.eye, self.target)
        surface.blit(self.r3d.render(self.state, 0.0, dt), (0, 0))

        self._draw_letterbox(surface, steps, step_index)
        kind = step.get("type")
        if kind == "narration":
            self._draw_narration(surface, step, char_index, frame_counter)
        elif kind == "dialogue":
            self._draw_dialogue(surface, step, char_index, frame_counter)
        elif kind == "versus":
            self._draw_versus(surface, frame_counter)
        self._draw_title_card(surface)

    def release(self) -> None:
        self.r3d.camera.override = None

    # ------------------------------------------------------------------
    # Overlays
    # ------------------------------------------------------------------
    def _draw_letterbox(self, surface, steps, step_index) -> None:
        h = int(LETTERBOX * _ease(self.time / 0.7))
        if h <= 0:
            return
        pygame.draw.rect(surface, (4, 5, 9), (0, 0, SCREEN_WIDTH, h))
        pygame.draw.rect(surface, (4, 5, 9), (0, SCREEN_HEIGHT - h, SCREEN_WIDTH, h))
        if h < LETTERBOX - 2:
            return
        b = self.battle
        title = f"BATTLE {b.get('id', 1)} / 8   ·   {str(b.get('title', 'Battle')).upper()}"
        draw_text(surface, title, 14, GOLD_TEXT, role="ui", midleft=(24, h // 2))
        match = f"{self.warrior.upper()}  vs  {self.opponent.upper()}   ·   {str(b.get('difficulty', 'LOW')).title()}"
        draw_text(surface, match, 13, TEXT_MUTED, role="ui", midright=(SCREEN_WIDTH - 24, h // 2))
        # bottom bar: progress pips + hints
        y = SCREEN_HEIGHT - h // 2
        n = len(steps)
        x0 = CX - (n - 1) * 11
        for i in range(n):
            col = GOLD_BRIGHT if i == step_index else ((150, 125, 70) if i < step_index else (60, 64, 82))
            w = 18 if i == step_index else 8
            pygame.draw.rect(surface, col, (x0 + i * 22 - w // 2, y - 2, w, 4), border_radius=2)
        draw_text(surface, "SPACE  next", 12, (170, 170, 185), role="ui", midleft=(24, y))
        draw_text(surface, "ESC  skip to fight", 12, (170, 170, 185), role="ui", midright=(SCREEN_WIDTH - 24, y))

    def _draw_title_card(self, surface) -> None:
        """Chapter card over the opening shot: fades in, holds, fades out."""
        t = self.time
        if t > 3.0:
            return
        a = _ease(t / 0.6) * (1.0 - _ease((t - 2.2) / 0.8))
        if a <= 0.01:
            return
        layer = pygame.Surface((SCREEN_WIDTH, 170), pygame.SRCALPHA)
        for yy in range(170):
            k = 1.0 - abs(yy - 85) / 85.0
            pygame.draw.line(layer, (0, 0, 0, int(150 * k)), (0, yy), (SCREEN_WIDTH, yy))
        b = self.battle
        sub = render_text(f"BATTLE {b.get('id', 1)}", 16, GOLD_TEXT, "ui")
        title = render_title(str(b.get("title", "Battle")).upper(), 44)
        layer.blit(sub, sub.get_rect(center=(CX, 46)))
        layer.blit(title, title.get_rect(center=(CX, 92)))
        line_w = int(240 * _ease(t / 1.0))
        pygame.draw.line(layer, GOLD_TEXT, (CX - line_w, 128), (CX + line_w, 128), 1)
        layer.set_alpha(int(255 * a))
        surface.blit(layer, (0, SCREEN_HEIGHT // 2 - 150))

    def _bottom_gradient(self) -> pygame.Surface:
        if self._gradient is None:
            h = 230
            g = pygame.Surface((SCREEN_WIDTH, h), pygame.SRCALPHA)
            for yy in range(h):
                k = (yy / (h - 1)) ** 1.6
                pygame.draw.line(g, (6, 7, 12, int(225 * k)), (0, yy), (SCREEN_WIDTH, yy))
            self._gradient = g
        return self._gradient

    def _text_alpha(self) -> int:
        return int(255 * _ease(self.step_time / 0.3))

    def _draw_narration(self, surface, step, char_index, frame_counter) -> None:
        g = self._bottom_gradient()
        surface.blit(g, (0, SCREEN_HEIGHT - LETTERBOX - g.get_height() + 30))
        text = step.get("text", "")
        size, role = 19, "body"
        lines = _wrap(text, size, role, 760)[:4]
        top = SCREEN_HEIGHT - LETTERBOX - 26 - len(lines) * 27
        # ornament
        orn_y = top - 22
        pygame.draw.line(surface, (150, 120, 60), (CX - 120, orn_y), (CX - 26, orn_y), 1)
        pygame.draw.line(surface, (150, 120, 60), (CX + 26, orn_y), (CX + 120, orn_y), 1)
        pygame.draw.polygon(surface, GOLD_TEXT, [(CX, orn_y - 5), (CX + 5, orn_y), (CX, orn_y + 5), (CX - 5, orn_y)])
        alpha = self._text_alpha()
        shown = char_index
        for i, line in enumerate(lines):
            part = line[:max(0, shown)]
            shown -= len(line) + 1
            if not part:
                break
            full = render_text(line, size, CREAM, role)   # centre on the full line so text doesn't slide
            surf = render_text(part, size, CREAM, role).copy()
            sh = render_text(part, size, (0, 0, 0), role).copy()
            surf.set_alpha(alpha)
            sh.set_alpha(alpha // 2)
            x = CX - full.get_width() // 2
            y = top + i * 27
            surface.blit(sh, (x + 1, y + 2))
            surface.blit(surf, (x, y))
        if char_index >= len(text):
            self._continue_marker(surface, CX, SCREEN_HEIGHT - LETTERBOX - 12, GOLD_BRIGHT, frame_counter)

    def _draw_dialogue(self, surface, step, char_index, frame_counter) -> None:
        side = step.get("side", "left")
        speaker = self.warrior if side == "left" else self.opponent
        col = ACCENT.get(speaker, GOLD_TEXT)
        g = self._bottom_gradient()
        surface.blit(g, (0, SCREEN_HEIGHT - LETTERBOX - g.get_height() + 30))

        box = pygame.Rect(0, 0, 720, 110)
        box.midbottom = (CX + (40 if side == "left" else -40), SCREEN_HEIGHT - LETTERBOX - 14)
        panel = pygame.Surface(box.size, pygame.SRCALPHA)
        pygame.draw.rect(panel, (12, 14, 24, 215), panel.get_rect(), border_radius=12)
        surface.blit(panel, box.topleft)
        pygame.draw.rect(surface, (*col,), box, 1, border_radius=12)
        bar_x = box.x + 2 if side == "left" else box.right - 6
        pygame.draw.rect(surface, col, (bar_x, box.y + 14, 4, box.height - 28), border_radius=2)

        # portrait medallion overlapping the box edge on the speaker's side
        ps = 96
        portrait = assets.get_portrait(speaker, size=(ps, ps), flip_h=(side == "right"))
        pc = (box.x - 6, box.centery - 6) if side == "left" else (box.right + 6, box.centery - 6)
        frame = pygame.Rect(0, 0, ps + 8, ps + 8)
        frame.center = pc
        pygame.draw.rect(surface, (10, 11, 18), frame, border_radius=14)
        surface.blit(portrait, portrait.get_rect(center=pc))
        pygame.draw.rect(surface, col, frame, 2, border_radius=14)

        text_x0 = box.x + 66 if side == "left" else box.x + 26
        text_x1 = box.right - 26 if side == "left" else box.right - 66
        name_anchor = {"midleft": (text_x0, box.y + 22)}
        draw_text(surface, speaker.upper(), 18, col, role="display", shadow=True, **name_anchor)

        text = step.get("text", "")
        quoted = f"“{text}”"
        lines = _wrap(quoted, 19, "body", text_x1 - text_x0)[:3]
        alpha = self._text_alpha()
        shown = char_index + 1  # the opening quote mark shows immediately
        for i, line in enumerate(lines):
            part = line[:max(0, shown)]
            shown -= len(line) + 1
            if not part:
                break
            surf = render_text(part, 19, (245, 245, 250), "body").copy()
            surf.set_alpha(alpha)
            surface.blit(surf, (text_x0, box.y + 40 + i * 24))
        if char_index >= len(text):
            mx = text_x1 - 4
            self._continue_marker(surface, mx, box.bottom - 14, col, frame_counter)

    def _draw_versus(self, surface, frame_counter) -> None:
        t = self.step_time
        a = _ease(t / 0.35)
        g = self._bottom_gradient()
        surface.blit(g, (0, SCREEN_HEIGHT - LETTERBOX - g.get_height() + 30))
        # slashing "VS" with a pop-in scale
        scale = 1.0 + 0.6 * (1.0 - a)
        vs = render_title("VS", 84, top=(255, 250, 230), bottom=(230, 160, 40))
        if abs(scale - 1.0) > 0.01:
            vs = pygame.transform.smoothscale(vs, (int(vs.get_width() * scale), int(vs.get_height() * scale)))
        vs.set_alpha(int(255 * a))
        surface.blit(vs, vs.get_rect(center=(CX, SCREEN_HEIGHT - 150)))
        slide = int(180 * (1.0 - a))
        lc, rc = ACCENT.get(self.warrior, GOLD_TEXT), ACCENT.get(self.opponent, GOLD_TEXT)
        draw_text(surface, self.warrior.upper(), 34, lc, role="display", shadow=True,
                  midright=(CX - 80 - slide, SCREEN_HEIGHT - 150))
        draw_text(surface, self.opponent.upper(), 34, rc, role="display", shadow=True,
                  midleft=(CX + 80 + slide, SCREEN_HEIGHT - 150))
        if t > 0.6:
            pulse = 0.6 + 0.4 * math.sin(frame_counter * 0.12)
            c = tuple(int(v * pulse) for v in GOLD_BRIGHT)
            draw_text(surface, "PRESS  SPACE  TO  FIGHT", 15, c, role="ui", center=(CX, SCREEN_HEIGHT - 92))

    @staticmethod
    def _continue_marker(surface, x, y, col, frame_counter) -> None:
        bob = int(math.sin(frame_counter * 0.16) * 2)
        pygame.draw.polygon(surface, col, [(x - 6, y - 4 + bob), (x + 6, y - 4 + bob), (x, y + 3 + bob)])
