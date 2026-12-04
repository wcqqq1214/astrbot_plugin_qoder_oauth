"""Run framework-free regressions without importing AstrBot or real credentials."""

from __future__ import annotations

import importlib.abc
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class NoAstrBot(importlib.abc.MetaPathFinder):
    """Fail loudly if a fast test reaches for the host framework."""

    def find_spec(self, fullname, path, target=None):
        if fullname == "astrbot" or fullname.startswith("astrbot."):
            raise ModuleNotFoundError("Unit tests must not import AstrBot")


def main() -> int:
    sys.path.insert(0, str(ROOT))
    blocker = NoAstrBot()
    sys.meta_path.insert(0, blocker)
    try:
        suite = unittest.defaultTestLoader.discover(str(ROOT / "tests" / "unit"))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return int(not result.wasSuccessful())
    finally:
        sys.meta_path.remove(blocker)


if __name__ == "__main__":
    raise SystemExit(main())
