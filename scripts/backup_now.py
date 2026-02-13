#!/usr/bin/env python3
from __future__ import annotations

import os
from pathlib import Path

# Allow running without package install
import sys
BASE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE_DIR))

from utils.backup import create_backup


def main() -> None:
    retain = int(os.environ.get("BACKUP_RETAIN", "14"))
    only_if_changed = os.environ.get("BACKUP_IF_CHANGED", "1") not in {"0","false","False"}
    snap = create_backup(retain, only_if_changed=only_if_changed)
    if snap is None:
        print("No changes since last backup; skipped.")
    else:
        print(f"Backup created: {snap}")


if __name__ == "__main__":
    main()
