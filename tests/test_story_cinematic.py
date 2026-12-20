"""The 3D campaign cut-scene plays every beat and hands the camera back for the fight."""

import os

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
import pygame  # noqa: E402


@pytest.fixture
def screen():
    pygame.init()
    return pygame.display.set_mode((1024, 600)), pygame.time.Clock()


def _gl_renderer():
    from frontend import fight_screen
    r3d = fight_screen._get_renderer3d()
    if r3d is None:
        pytest.skip("OpenGL not available")
    return r3d


def test_cinematic_renders_every_beat(screen):
    surf, _ = screen
    r3d = _gl_renderer()
    from backend.data.campaign import get_battle, get_battle_dialogue
    from frontend.story_cinematic import StoryCinematic
    battle = get_battle(3)
    steps = get_battle_dialogue(battle, "Crimson")
    cine = StoryCinematic(r3d, battle, "Crimson", battle["arena"])
    for i, st in enumerate(steps):
        for f in range(20):
            cine.render(surf, steps, i, len(st["text"]), 1 / 60, f)
        assert r3d.camera.override is not None
    # the speaker's step-forward gesture never walks the fighters into each other
    assert cine.state.fighter1.x < cine.state.fighter2.x
    cine.release()
    assert r3d.camera.override is None


def test_story_screen_releases_camera(screen):
    surf, clock = screen
    r3d = _gl_renderer()
    from backend.data.campaign import get_battle
    from frontend.campaign_screens import story_screen
    pygame.event.clear()
    for _ in range(3):
        pygame.event.post(pygame.event.Event(pygame.NOEVENT))
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, {"key": pygame.K_ESCAPE}))
    assert story_screen(surf, clock, get_battle(1), "Steel") is True
    assert r3d.camera.override is None
