#!/usr/bin/env python3
from __future__ import annotations

import sys
from pathlib import Path

# Allow running without package install
BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from integrations.discord_bot.bot import main


if __name__ == "__main__":
    main()
