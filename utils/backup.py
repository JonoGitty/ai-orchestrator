#!/usr/bin/env python3
from __future__ import annotations

import os
import shutil
import zipfile
import sys
from datetime import datetime
from pathlib import Path
from typing import Iterable, Callable, Dict, Any, Optional

# Discover repo base from this file
BASE_DIR = Path(__file__).resolve().parents[1]
BACKUP_DIR = BASE_DIR / "BACKUP"


def _now_stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _default_includes() -> list[Path]:
    # Key code directories to snapshot
    dirs = [
        "cloud_agent",
        "local_agent",
        "runtime",
        "tests",
        "utils",
        "docs",
        "scripts",
        "starkygui_app",
        "starkygui_apps",
        "starkygui_web",
        "starkygui_electron",
        "starkygui_plugins",
        "orchestrator_bridge",
        "vscode-extension/starkygui",
        "plugins",
        "SAVED",
        "public-apis",
    ]
    out: list[Path] = []
    for d in dirs:
        p = BASE_DIR / d
        if p.exists() and p.is_dir():
            out.append(p)
    return out


def _default_root_files() -> list[Path]:
    patterns = [
        "*.py",
        "pyproject.toml",
        "requirements*.txt",
        "README.md",
        "setup.py",
        "pytest.ini",
        "*.txt",
    ]
    files: list[Path] = []
    for pat in patterns:
        files.extend(BASE_DIR.glob(pat))
    # Filter out top-level dirs and compiled/cache items
    files = [f for f in files if f.is_file() and f.parent == BASE_DIR]
    return files


def _dir_ignore() -> Callable[[str, list[str]], set[str]]:
    skip_names = {"__pycache__", ".pytest_cache", ".mypy_cache", ".cache", ".git", ".idea", ".vscode",
                  ".venv", "venv", "env", "node_modules", "dist", "build"}

    def ignore(dirpath: str, names: list[str]) -> set[str]:
        base = Path(dirpath)
        ignored: set[str] = set()
        for n in names:
            # Skip heavy roots or temp artefacts
            if n in skip_names:
                ignored.add(n); continue
            # Never recurse into top-level special dirs if encountered within other trees
            if n in {"RUNNING", "BACKUP", "SAVED.bak", "RUNNING.bak"}:
                ignored.add(n); continue
            # Skip large virtual env folders anywhere
            if n.endswith(".venv") or n.endswith(".env"):
                ignored.add(n); continue
        return ignored

    return ignore


def _build_manifest(paths: Iterable[Path], files: Iterable[Path]) -> Dict[str, Any]:
    items: list[Dict[str, Any]] = []
    for f in list(files):
        try:
            st = f.stat()
            items.append({"p": str(f.relative_to(BASE_DIR)), "s": st.st_size, "m": int(st.st_mtime)})
        except Exception:
            continue
    for d in list(paths):
        for root, _, fnames in os.walk(d):
            # honor ignore
            if any(seg in root.split(os.sep) for seg in (".git",".venv","venv","node_modules","__pycache__","dist","build")):
                continue
            for n in fnames:
                try:
                    p = Path(root)/n
                    st = p.stat()
                    items.append({"p": str(p.relative_to(BASE_DIR)), "s": st.st_size, "m": int(st.st_mtime)})
                except Exception:
                    continue
    items.sort(key=lambda x: x["p"])  # stable order
    return {"items": items}


def _load_last_manifest() -> Optional[Dict[str, Any]]:
    mf = BACKUP_DIR / ".last_manifest.json"
    try:
        if mf.exists():
            import json
            return json.loads(mf.read_text())
    except Exception:
        return None
    return None


def _save_manifest(obj: Dict[str, Any]) -> None:
    try:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        import json
        (BACKUP_DIR/".last_manifest.json").write_text(json.dumps(obj))
    except Exception:
        pass


def create_backup(retain: int | None = None, only_if_changed: bool = False) -> Optional[Path]:
    """
    Create a timestamped snapshot of key project code into BACKUP/<stamp>/.

    Returns the snapshot directory path. If retain is provided, keep only
    the newest N snapshots and purge older ones.
    """
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    includes = _default_includes()
    roots = _default_root_files()
    if only_if_changed:
        cur = _build_manifest(includes, roots)
        last = _load_last_manifest()
        if last == cur:
            print("[backup] No changes since last snapshot.")
            return None
    stamp = _now_stamp()
    snap_dir = BACKUP_DIR / stamp
    snap_dir.mkdir(parents=True, exist_ok=False)

    # Copy selected top-level files
    for f in roots:
        try:
            shutil.copy2(str(f), str(snap_dir / f.name))
        except Exception as e:
            print(f"[backup] warn: failed to copy file {f}: {e}", file=sys.stderr)

    # Copy selected directories with ignore rules
    ignore = _dir_ignore()
    for d in includes:
        try:
            shutil.copytree(str(d), str(snap_dir / d.name), dirs_exist_ok=False, ignore=ignore)
        except Exception as e:
            print(f"[backup] warn: failed to copy dir {d}: {e}", file=sys.stderr)

    # Best-effort: also copy minimal orchestrator entrypoint if not caught by *.py
    for name in ["orchestrator.py", "orchestrator_cli.py", "config.py"]:
        src = BASE_DIR / name
        if src.exists() and src.is_file():
            try:
                shutil.copy2(str(src), str(snap_dir / name))
            except Exception as e:
                print(f"[backup] warn: failed to copy {name}: {e}", file=sys.stderr)

    # Save manifest
    if only_if_changed:
        try:
            _save_manifest(_build_manifest(includes, roots))
        except Exception:
            pass

    # Zip the snapshot for portability
    zip_path = BACKUP_DIR / f"{stamp}.zip"
    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for root, _, files in os.walk(snap_dir):
                for name in files:
                    p = Path(root) / name
                    rel = p.relative_to(snap_dir)
                    zf.write(p, arcname=str(rel))
    except Exception as e:
        print(f"[backup] warn: failed to create zip {zip_path}: {e}", file=sys.stderr)

    # Optional retention pruning
    if isinstance(retain, int) and retain > 0:
        prune_old_snapshots(BACKUP_DIR, retain)

    return zip_path if zip_path.exists() else snap_dir


def prune_old_snapshots(root: Path | None = None, keep: int = 14) -> None:
    root = root or BACKUP_DIR
    if not root.exists():
        return
    snaps = [p for p in root.iterdir() if p.is_dir()]
    snaps.sort(key=lambda p: p.name, reverse=True)
    for stale in snaps[keep:]:
        try:
            shutil.rmtree(stale)
        except Exception as e:
            print(f"[backup] warn: failed to remove old snapshot {stale}: {e}", file=sys.stderr)


if __name__ == "__main__":
    keep_n = None
    try:
        keep_env = os.environ.get("BACKUP_RETAIN")
        if keep_env:
            keep_n = int(keep_env)
    except Exception:
        keep_n = None
    p = create_backup(retain=keep_n)
    print(str(p))
