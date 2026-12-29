"""Windows v6 stdio server."""
import argparse
import os
from pathlib import Path

from .api import make_server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game-root", type=Path, default=os.environ.get("PGST_GAME_ROOT"),
                        help="Installation folder containing the game's Binaries parent")
    parser.add_argument("--enable-actions", action="store_true",
                        help="Allow verified callbacks including in-game purchases")
    args = parser.parse_args()
    if not args.game_root:
        parser.error("Pass --game-root or set PGST_GAME_ROOT")
    if os.name != "nt":
        parser.error("The game backend requires Windows")
    from .game import WindowsGame
    server = make_server(WindowsGame(args.game_root), enable_actions=args.enable_actions)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
