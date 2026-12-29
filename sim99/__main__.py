"""Start one offline PGST stdio session."""
import argparse

from pgst_mcp.api import make_server
from .backend import Simulator


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--before-ending-5", action="store_true")
    args = parser.parse_args()
    session = Simulator(args.seed, after5=not args.before_ending_5)
    make_server(session, enable_actions=True).run(transport="stdio")


if __name__ == "__main__":
    main()
