#!/usr/bin/env python3
"""Entry point that works from any directory, with no install and no PYTHONPATH.

    python3 run.py case /input/case.json --out /app/output
    python3 run.py parse paper.pdf --out out/

The skill may be unpacked anywhere (e.g. /skills/weekly-skill), so the package
directory is resolved relative to this file instead of the working directory.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)


def main() -> int:
    from litparse.cli import main as cli_main
    return cli_main()


if __name__ == "__main__":
    raise SystemExit(main())
