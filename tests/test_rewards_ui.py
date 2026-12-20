"""Post-match trophy tiers, coin art, achievement trophies and registry version tags."""

import os

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
import pygame  # noqa: E402

from backend.learning.league import ModelRegistry, clean_version_tag  # noqa: E402
from frontend import rewards_ui  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def _pg():
    pygame.init()
    yield


@pytest.mark.parametrize("winner,rounds,human,tier", [
    (1, (2, 0), 1, "gold"),
    (1, (2, 1), 1, "silver"),
    (2, (1, 2), 1, "bronze"),
    (2, (0, 2), 1, "iron"),
    (2, (0, 2), 2, "gold"),     # human playing as P2
    (0, (1, 1), 1, "silver"),   # draw after taking a round
    (1, (2, 0), None, "gold"),  # AI vs AI: the winner's view
])
def test_trophy_tier(winner, rounds, human, tier):
    assert rewards_ui.trophy_tier(winner, rounds, human).key == tier


def test_coin_art_loads_with_transparency():
    assert os.path.exists(rewards_ui.COIN_PATH)
    coin = rewards_ui.get_coin(64)
    assert coin.get_size() == (64, 64)
    assert coin.get_at((0, 0)).a == 0          # transparent corner
    assert coin.get_at((32, 32)).a >= 240      # solid centre


@pytest.mark.parametrize("key", ["gold", "silver", "bronze", "iron"])
def test_every_tier_draws(key):
    surf = pygame.Surface((400, 400), pygame.SRCALPHA)
    rect = rewards_ui.draw_trophy(surf, (200, 200), rewards_ui.TIERS[key], 160, 2.0)
    assert rect.width > 50 and rect.height > 100


def test_every_achievement_has_a_tier_and_icon():
    from backend.data.progression import ALL_TROPHIES
    for t in ALL_TROPHIES:
        assert t["id"] in rewards_ui.ACHIEVEMENT_TIER
    lit = rewards_ui.get_trophy_icon("gold", 58)
    dark = rewards_ui.get_trophy_icon("gold", 58, locked=True)
    c = lit.get_rect().center
    assert sum(dark.get_at(c)[:3]) < sum(lit.get_at(c)[:3])


@pytest.mark.parametrize("raw,clean", [
    (r"C:\Users\Muhammad Abdul Wahid\PycharmProjects\AIProject\models\crimson\v013", "v013"),
    ("models/crimson/v012.pt", "v012"),
    ("v007", "v007"),
    ("", "v000"),
])
def test_clean_version_tag(raw, clean):
    assert clean_version_tag(raw) == clean


def test_registry_shows_short_names_for_old_windows_rows(tmp_path):
    import sqlite3
    db = str(tmp_path / "reg.db")
    ModelRegistry(db)
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO models (personality, version_tag, status, elo, win_rate, timestamp) "
                 "VALUES ('Crimson', ?, 'candidate', 1000, 0.5, 0)", (r"C:\x\models\crimson\v013",))
    conn.commit()
    conn.close()
    assert ModelRegistry(db).list_models("Crimson")[0]["version_tag"] == "v013"
