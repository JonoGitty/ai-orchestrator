#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Allow running without package install
BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from integrations.discord_bot.state import create_pairing_code


def main() -> None:
    ap = argparse.ArgumentParser(description="Generate a Discord bot pairing code (DM-only mode).")
    ap.add_argument("--ttl", type=int, default=600, help="Pairing code TTL in seconds (default 600)")
    args = ap.parse_args()
    code = create_pairing_code(ttl_seconds=args.ttl)
    print(code)


if __name__ == "__main__":
    main()
