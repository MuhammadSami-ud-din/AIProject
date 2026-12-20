"""Reward graphics for the post-match screen: trophy tiers and the gold coin.

Trophies are drawn procedurally (supersampled, then cached) so they stay crisp
at any size; the coin is the Battle Arena coin artwork in assets/ui/coin.png.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from typing import Dict, Optional, Tuple

import pygame

UI_DIR = os.path.join(os.path.dirname(__file__), "assets", "ui")
COIN_PATH = os.path.join(UI_DIR, "coin.png")

Colour = Tuple[int, int, int]


@dataclass(frozen=True)
class TrophyTier:
    key: str          # "gold", "silver", "bronze", "iron"
    label: str        # "GOLD TROPHY"
    subtitle: str     # "Flawless Victory"
    shape: str        # "cup" or "medal"
    light: Colour
    mid: Colour
    dark: Colour
    glow: Colour


TIERS: Dict[str, TrophyTier] = {
    "gold": TrophyTier("gold", "GOLD TROPHY", "Flawless Victory", "cup",
                       (255, 240, 160), (240, 180, 40), (150, 92, 12), (255, 200, 70)),
    "silver": TrophyTier("silver", "SILVER TROPHY", "Hard-Fought Victory", "cup",
                         (250, 252, 255), (190, 200, 215), (100, 110, 130), (190, 215, 255)),
    "bronze": TrophyTier("bronze", "BRONZE MEDAL", "So Close - You Took a Round", "medal",
                         (255, 200, 150), (205, 125, 60), (110, 60, 25), (255, 150, 80)),
    "iron": TrophyTier("iron", "IRON MEDAL", "Keep Training", "medal",
                       (200, 205, 215), (120, 126, 140), (55, 58, 68), (150, 160, 185)),
}


def trophy_tier(winner_side: int, rounds: Tuple[int, int], human_side: Optional[int]) -> TrophyTier:
    """Pick the tier from the result, seen from the human's side (or the winner's if no human)."""
    r1, r2 = int(rounds[0] or 0), int(rounds[1] or 0)
    side = human_side if human_side in (1, 2) else (winner_side if winner_side in (1, 2) else 1)
    mine, theirs = (r1, r2) if side == 1 else (r2, r1)
    if winner_side == side:
        return TIERS["gold"] if theirs == 0 else TIERS["silver"]
    if winner_side == 0:
        return TIERS["silver"] if mine > 0 else TIERS["bronze"]
    return TIERS["bronze"] if mine > 0 else TIERS["iron"]


# ---------------------------------------------------------------------------
# Coin
# ---------------------------------------------------------------------------
_COIN_CACHE: Dict[int, pygame.Surface] = {}


def get_coin(size: int) -> pygame.Surface:
    """The Battle Arena gold coin at `size` px (a drawn fallback if the art is missing)."""
    size = max(8, int(size))
    if size in _COIN_CACHE:
        return _COIN_CACHE[size]
    surf = None
    try:
        img = pygame.image.load(COIN_PATH)
        if pygame.display.get_init() and pygame.display.get_surface() is not None:
            img = img.convert_alpha()
        surf = pygame.transform.smoothscale(img, (size, size))
    except Exception:
        surf = pygame.Surface((size, size), pygame.SRCALPHA)
        c = size // 2
        pygame.draw.circle(surf, (150, 95, 15), (c, c), c)
        pygame.draw.circle(surf, (245, 190, 50), (c, c), int(c * 0.9))
        pygame.draw.circle(surf, (255, 230, 130), (c, c), int(c * 0.62), max(1, size // 20))
    _COIN_CACHE[size] = surf
    return surf


# ---------------------------------------------------------------------------
# Trophy drawing
# ---------------------------------------------------------------------------
_TROPHY_CACHE: Dict[Tuple[str, int], pygame.Surface] = {}


def _lerp(a: Colour, b: Colour, t: float) -> Colour:
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _vgradient_poly(target: pygame.Surface, pts, top: Colour, bottom: Colour, shade_x=True) -> None:
    """Fill a polygon with a vertical gradient plus a soft horizontal metallic sheen."""
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, x1, y0, y1 = int(min(xs)), int(max(xs)) + 1, int(min(ys)), int(max(ys)) + 1
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    grad = pygame.Surface((w, h), pygame.SRCALPHA)
    for yy in range(h):
        c = _lerp(top, bottom, yy / max(1, h - 1))
        pygame.draw.line(grad, c, (0, yy), (w, yy))
    if shade_x:
        sheen = pygame.Surface((w, h), pygame.SRCALPHA)
        for xx in range(w):
            u = xx / max(1, w - 1)
            # bright band left of centre, darker edges: reads as polished metal
            v = math.exp(-((u - 0.32) / 0.12) ** 2) * 120 - (abs(u - 0.5) * 2) ** 3 * 90
            if v >= 0:
                pygame.draw.line(sheen, (255, 255, 255, int(min(255, v))), (xx, 0), (xx, h))
            else:
                pygame.draw.line(sheen, (0, 0, 0, int(min(255, -v))), (xx, 0), (xx, h))
        grad.blit(sheen, (0, 0))
    mask = pygame.Surface((w, h), pygame.SRCALPHA)
    pygame.draw.polygon(mask, (255, 255, 255, 255), [(x - x0, y - y0) for x, y in pts])
    grad.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
    target.blit(grad, (x0, y0))


def _star(cx, cy, r_out, r_in, n=5, rot=-math.pi / 2):
    pts = []
    for i in range(n * 2):
        r = r_out if i % 2 == 0 else r_in
        a = rot + i * math.pi / n
        pts.append((cx + math.cos(a) * r, cy + math.sin(a) * r))
    return pts


def _draw_cup(s: pygame.Surface, W: int, H: int, t: TrophyTier) -> None:
    cx = W / 2
    # base plinth (dark wood / onyx with a metal plate)
    base = [(cx - W * 0.30, H * 0.86), (cx + W * 0.30, H * 0.86), (cx + W * 0.34, H * 0.98), (cx - W * 0.34, H * 0.98)]
    _vgradient_poly(s, base, (60, 40, 30), (25, 16, 12), shade_x=False)
    plate = [(cx - W * 0.16, H * 0.885), (cx + W * 0.16, H * 0.885), (cx + W * 0.16, H * 0.955), (cx - W * 0.16, H * 0.955)]
    _vgradient_poly(s, plate, t.light, t.dark)
    # foot + stem + knot
    foot = [(cx - W * 0.22, H * 0.86), (cx + W * 0.22, H * 0.86), (cx + W * 0.15, H * 0.80), (cx - W * 0.15, H * 0.80)]
    _vgradient_poly(s, foot, t.mid, t.dark)
    stem = [(cx - W * 0.05, H * 0.80), (cx + W * 0.05, H * 0.80), (cx + W * 0.035, H * 0.62), (cx - W * 0.035, H * 0.62)]
    _vgradient_poly(s, stem, t.mid, t.dark)
    knot = [(cx - W * 0.09, H * 0.69), (cx + W * 0.09, H * 0.69), (cx + W * 0.07, H * 0.735), (cx - W * 0.07, H * 0.735)]
    _vgradient_poly(s, knot, t.light, t.mid)
    # handles (thick arcs on both sides)
    hw = max(3, int(W * 0.045))
    for sgn in (-1, 1):
        rect = pygame.Rect(0, 0, int(W * 0.30), int(H * 0.30))
        rect.center = (int(cx + sgn * W * 0.33), int(H * 0.30))
        start, end = (math.pi * 0.5, math.pi * 1.5) if sgn < 0 else (-math.pi * 0.5, math.pi * 0.5)
        pygame.draw.arc(s, t.dark, rect.inflate(hw, hw), start, end, hw + 2)
        pygame.draw.arc(s, t.mid, rect, start, end, hw)
    # bowl
    top_y, bot_y = H * 0.10, H * 0.62
    right = []
    for i in range(25):
        u = i / 24
        y = top_y + (bot_y - top_y) * u
        half = W * 0.30 * (1.0 - 0.80 * u ** 2.2)
        right.append((cx + half, y))
    left = [(cx - (x - cx), y) for (x, y) in reversed(right)]
    _vgradient_poly(s, right + left, t.light, t.dark)
    # rim
    rim = pygame.Rect(0, 0, int(W * 0.64), int(H * 0.07))
    rim.center = (int(cx), int(top_y))
    pygame.draw.ellipse(s, t.dark, rim.inflate(4, 4))
    pygame.draw.ellipse(s, t.light, rim)
    inner = rim.inflate(-int(W * 0.05), -int(H * 0.025))
    pygame.draw.ellipse(s, _lerp(t.dark, (0, 0, 0), 0.35), inner)
    # emblem star
    pygame.draw.polygon(s, t.dark, _star(cx, H * 0.33, W * 0.10, W * 0.042))
    pygame.draw.polygon(s, _lerp(t.light, (255, 255, 255), 0.4), _star(cx, H * 0.325, W * 0.085, W * 0.035))


def _draw_medal(s: pygame.Surface, W: int, H: int, t: TrophyTier) -> None:
    cx = W / 2
    # ribbon (two tails in a V)
    red, red_d = (190, 40, 50), (110, 20, 30)
    blue, blue_d = (40, 80, 170), (20, 40, 100)
    for sgn, (c, cd) in ((-1, (red, red_d)), (1, (blue, blue_d))):
        tail = [(cx + sgn * W * 0.02, H * 0.02), (cx + sgn * W * 0.24, H * 0.02),
                (cx + sgn * W * 0.08, H * 0.50), (cx - sgn * W * 0.10, H * 0.50)]
        _vgradient_poly(s, tail, c, cd, shade_x=False)
    # disc
    cy, r = H * 0.66, W * 0.30
    pygame.draw.circle(s, t.dark, (int(cx), int(cy)), int(r + W * 0.025))
    disc = [(cx + math.cos(a) * r, cy + math.sin(a) * r) for a in [i * math.pi / 32 for i in range(64)]]
    _vgradient_poly(s, disc, t.light, t.dark)
    pygame.draw.circle(s, t.dark, (int(cx), int(cy)), int(r * 0.78), max(2, int(W * 0.018)))
    pygame.draw.polygon(s, t.dark, _star(cx, cy + W * 0.01, r * 0.52, r * 0.22))
    pygame.draw.polygon(s, _lerp(t.light, (255, 255, 255), 0.3), _star(cx, cy, r * 0.46, r * 0.19))


def _trophy_surface(tier: TrophyTier, height: int) -> pygame.Surface:
    key = (tier.key, height)
    if key in _TROPHY_CACHE:
        return _TROPHY_CACHE[key]
    ss = 3  # supersample for smooth edges
    H = height * ss
    W = int(H * 0.82)
    s = pygame.Surface((W, H), pygame.SRCALPHA)
    if tier.shape == "cup":
        _draw_cup(s, W, H, tier)
    else:
        _draw_medal(s, W, H, tier)
    out = pygame.transform.smoothscale(s, (W // ss, height))
    _TROPHY_CACHE[key] = out
    return out


_MASK_CACHE: Dict[int, pygame.Surface] = {}


def _radial_mask(size: int) -> pygame.Surface:
    """White with alpha fading from the centre to fully clear at the edge (for soft rays)."""
    if size not in _MASK_CACHE:
        m = pygame.Surface((size, size), pygame.SRCALPHA)
        r = size // 2
        for k in range(r, 0, -2):
            a = int(255 * (1.0 - k / r) ** 1.4)
            pygame.draw.circle(m, (255, 255, 255, a), (r, r), k)
        _MASK_CACHE[size] = m
    return _MASK_CACHE[size]


def draw_trophy(surface: pygame.Surface, center: Tuple[int, int], tier: TrophyTier, height: int,
                t: float = 0.0) -> pygame.Rect:
    """Trophy with a rotating light burst and glow; `t` is seconds since the screen opened."""
    cx, cy = center
    appear = min(1.0, t / 0.45)
    ease = 1.0 - (1.0 - appear) ** 3
    # light rays
    rays = pygame.Surface((height * 2, height * 2), pygame.SRCALPHA)
    rc = height
    n = 14
    for i in range(n):
        a0 = t * 0.35 + i * 2 * math.pi / n
        a1 = a0 + math.pi / n * 0.55
        pts = [(rc, rc), (rc + math.cos(a0) * rc, rc + math.sin(a0) * rc), (rc + math.cos(a1) * rc, rc + math.sin(a1) * rc)]
        pygame.draw.polygon(rays, (*tier.glow, int(70 * ease)), pts)
    rays.blit(_radial_mask(height * 2), (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
    for k in range(8, 0, -1):
        pygame.draw.circle(rays, (*tier.glow, int(7 * ease)), (rc, rc), int(rc * 0.09 * k))
    surface.blit(rays, rays.get_rect(center=(cx, cy)))
    # the trophy pops in with a slight overshoot and a gentle float
    trophy = _trophy_surface(tier, height)
    scale = 0.6 + 0.4 * ease + 0.06 * math.sin(min(1.0, appear) * math.pi)
    if abs(scale - 1.0) > 0.01:
        trophy = pygame.transform.smoothscale(
            trophy, (max(1, int(trophy.get_width() * scale)), max(1, int(trophy.get_height() * scale))))
    bob = math.sin(t * 2.2) * 3.0 * ease
    rect = trophy.get_rect(center=(cx, int(cy + bob)))
    surface.blit(trophy, rect)
    # sparkle that sweeps around
    if appear >= 1.0:
        a = t * 1.7
        sx = int(cx + math.cos(a) * height * 0.32)
        sy = int(cy - height * 0.18 + math.sin(a * 1.3) * height * 0.18)
        tw = 0.5 + 0.5 * math.sin(t * 9.0)
        for ln, al in ((10, 200), (5, 255)):
            l = int(ln * (0.6 + 0.6 * tw))
            pygame.draw.line(surface, (255, 255, 240), (sx - l, sy), (sx + l, sy), 2)
            pygame.draw.line(surface, (255, 255, 240), (sx, sy - l), (sx, sy + l), 2)
    return rect


# ---------------------------------------------------------------------------
# Achievement trophies (Trophy Room)
# ---------------------------------------------------------------------------
# Display tier of each achievement: harder feats earn better metal.
ACHIEVEMENT_TIER: Dict[str, str] = {
    "first_blood": "bronze", "combo_5": "bronze", "iron_wall": "bronze", "campaign_start": "bronze",
    "defeat_crimson": "bronze", "defeat_steel": "bronze", "defeat_shadow": "bronze",
    "defeat_golden": "bronze", "lvl_5": "bronze",
    "flawless_round": "silver", "combo_8": "silver", "comeback_king": "silver",
    "super_finish": "silver", "speed_demon": "silver", "big_spender": "silver",
    "untouchable": "gold", "campaign_champ": "gold", "lvl_10": "gold",
}

_ICON_CACHE: Dict[Tuple[str, int, bool], pygame.Surface] = {}


def achievement_tier(trophy_id: str) -> TrophyTier:
    return TIERS[ACHIEVEMENT_TIER.get(trophy_id, "bronze")]


def get_trophy_icon(tier_key: str, height: int, locked: bool = False) -> pygame.Surface:
    """Small trophy cup for a tier; locked = dark silhouette."""
    key = (tier_key, height, locked)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    from dataclasses import replace
    tier = replace(TIERS.get(tier_key, TIERS["bronze"]), shape="cup", key=tier_key + "_cup")
    icon = _trophy_surface(tier, height).copy()
    if locked:
        icon.fill((38, 40, 52, 170), special_flags=pygame.BLEND_RGBA_MULT)
    _ICON_CACHE[key] = icon
    return icon


def draw_achievement_bar(surface: pygame.Surface, rect: pygame.Rect, unlocked: int, total: int,
                         tier_counts: Dict[str, int], t: float = 0.0) -> None:
    """Trophy-room progress bar: cup icon, molten gold fill with a moving shine, count and tier tallies."""
    icon = get_trophy_icon("gold", rect.height + 18)
    surface.blit(icon, icon.get_rect(midright=(rect.x - 8, rect.centery)))
    pygame.draw.rect(surface, (14, 15, 24), rect.inflate(4, 4), border_radius=rect.height)
    pygame.draw.rect(surface, (34, 36, 52), rect, border_radius=rect.height // 2)
    frac = 0.0 if total <= 0 else max(0.0, min(1.0, unlocked / total))
    fw = int(rect.width * frac)
    if fw > 4:
        fill = pygame.Surface((fw, rect.height), pygame.SRCALPHA)
        for yy in range(rect.height):
            c = _lerp((255, 236, 150), (196, 128, 20), yy / max(1, rect.height - 1))
            pygame.draw.line(fill, c, (0, yy), (fw, yy))
        sx = int((t * 160) % (fw + 80)) - 40
        pygame.draw.polygon(fill, (255, 255, 255, 90), [(sx, 0), (sx + 22, 0), (sx + 10, rect.height), (sx - 12, rect.height)])
        mask = pygame.Surface((fw, rect.height), pygame.SRCALPHA)
        pygame.draw.rect(mask, (255, 255, 255, 255), (0, 0, fw, rect.height), border_radius=rect.height // 2)
        fill.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
        surface.blit(fill, rect.topleft)
    pygame.draw.rect(surface, (120, 100, 50), rect, 1, border_radius=rect.height // 2)
    from frontend.fantasy_ui import draw_text
    draw_text(surface, f"{unlocked} / {total}", 15, (255, 235, 150), role="ui",
              midleft=(rect.right + 10, rect.centery))
    # tier tallies under the bar
    x = rect.centerx - 150
    for key in ("gold", "silver", "bronze"):
        tier = TIERS[key]
        ic = get_trophy_icon(key, 20)
        surface.blit(ic, ic.get_rect(midleft=(x, rect.bottom + 16)))
        draw_text(surface, f"{tier.label.split()[0].title()}  {tier_counts.get(key, 0)}", 13, tier.light,
                  role="ui", midleft=(x + ic.get_width() + 6, rect.bottom + 16))
        x += 104
