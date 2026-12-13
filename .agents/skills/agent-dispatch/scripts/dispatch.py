#!/usr/bin/env python3
"""Public entry point for agent-dispatch."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dispatch_core.cli import main, run

__all__ = ["main", "run"]

if __name__ == "__main__":
    main()
