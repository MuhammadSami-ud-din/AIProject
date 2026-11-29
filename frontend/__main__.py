"""Allow running the game with: uv run python -m frontend"""
import os

# Data, settings and model paths are relative to the project root. Switch there
# first so the game works no matter which folder it was launched from
# (e.g. an IDE run configuration with a different working directory).
os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from frontend.main import main  # noqa: E402

# The guard matters: the background trainer uses multiprocessing "spawn",
# which re-imports this module in the child process (as __mp_main__).
if __name__ == "__main__":
    main()
