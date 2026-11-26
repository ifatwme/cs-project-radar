"""Module execution entrypoint for python -m cs_project_radar."""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
