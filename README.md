# AIProject
A 3D fighting game featuring a reinforcement-learning-based combat AI, built as an Artificial Intelligence course project.

Fights are rendered in real-time 3D (moderngl) on a 3D arena floor; menus and HUD use pygame-ce.
If OpenGL is unavailable the game falls back to the classic 2D sprite renderer
(also selectable in Settings → Fight Graphics, or with `FIGHT_RENDERER=2d`).

## Run

```bash
uv sync                      # first time: install dependencies (Python 3.14+)
uv run python -m frontend    # launch the game
```

Fights take place on a full 3D floor: walk left/right **and** into/out of the screen.
Stepping off the fight line dodges straight attacks; idle fighters drift back onto the line.

| P1 key | Action |
|---|---|
| `A` / `D` | walk left / right (double-tap: dash / backdash) |
| `W` / `S` | step into / out of the screen (combine with `A`/`D` for diagonals) |
| `Space` / `C` | jump / crouch |
| `J K U I` | light punch, heavy punch, light kick, heavy kick |
| `L` / `O` / `P` | block / special / super |
| `H` | **Signature move** (one per fighter, 7 s cooldown) |

Signature moves: Crimson *Inferno Dragon Rush* (armoured flaming rush + launcher), Steel *Titan Quake*
(floor-wide shockwave that hits sidesteppers, block low), Shadow *Phantom Cyclone* (invulnerable 720°
blade spin that tracks sideways), Golden *Sunburst Palm* (guard-crushing palm, wall bounce).

P2 (Local Versus): arrows move in 3D, `Right Shift` jump, `Numpad +`/`\` crouch, numpad attacks,
`Numpad *`/`=` signature. Gamepads: left stick moves in 3D, LT = signature.
Rebind keys in Settings → Controls.

## Tests

```bash
uv run pytest
```

## Training the AI

```bash
uv run python -m backend.learning.bc     --character crimson --matches 24 --epochs 12
uv run python -m backend.learning.ppo    --character crimson --updates 80 --n-envs 4 --steps-per-env 128
uv run python -m backend.learning.league --character crimson --matches 24
uv run python -m backend.learning.eval   ablation --character crimson
```

See `docs/manual.md` (game rules), `docs/render3d.md` (3D renderer) and `docs/learning*.md` (AI).
