"""Local numeric rules for build 1.0.2.3104. No game or asset reader."""
import json
from functools import cache
from pathlib import Path


def require(test, reason):
    if not test:
        raise ValueError(reason)


@cache
def load(name="rules"):
    require(name in ("rules", "modifiers"), "unknown rules")
    path = Path(__file__).with_name("data") / (name + ".json")
    return json.loads(path.read_text(encoding="utf-8"))
