#!/usr/bin/env python3
from __future__ import annotations
import os
import shutil
import subprocess
import sys
from pathlib import Path
import argparse

BASE_DIR = Path(__file__).resolve().parents[1]
EXT_DIR = BASE_DIR / 'vscode-extension' / 'starkygui'


def run(cmd: list[str], cwd: Path | None = None) -> int:
    print('> ' + ' '.join(cmd))
    try:
        p = subprocess.Popen(cmd, cwd=str(cwd) if cwd else None)
        p.wait()
        return p.returncode
    except FileNotFoundError as e:
        print(f"Error: {e}")
        return 127


def main() -> int:
    ap = argparse.ArgumentParser(description='Build StarkyGUI VS Code extension and optionally open VS Code')
    ap.add_argument('--open', action='store_true', help='Launch VS Code Extension Development Host after build')
    args = ap.parse_args()
    if not EXT_DIR.exists():
        print(f"Extension folder not found: {EXT_DIR}")
        print("Open the repo root and run this script there.")
        return 1

    npm = shutil.which('npm')
    if not npm:
        print('npm is required. Please install Node.js/npm.')
        return 1

    rc = run([npm, 'install'], cwd=EXT_DIR)
    if rc != 0:
        return rc
    rc = run([npm, 'run', 'compile'], cwd=EXT_DIR)
    if rc != 0:
        return rc

    if not args.open:
        print('Built StarkyGUI extension. To open the Dashboard later:')
        print(f"  code --extensionDevelopmentPath={EXT_DIR} --command starkygui.openDashboard")
        print('Or press F5 in VS Code with this repository open.')
        return 0

    # Try native VS Code / VSCodium CLIs first
    code = shutil.which('code') or shutil.which('codium') or shutil.which('code-oss')
    if code:
        return run([code, "--reuse-window", f"--extensionDevelopmentPath={str(EXT_DIR)}", "--command", "starkygui.openDashboard"])

    # Try Flatpak variants
    flatpak = shutil.which('flatpak')
    if flatpak:
        try:
            out = subprocess.check_output([flatpak, 'list', '--app', '--columns=application'], text=True)
        except Exception:
            out = ''
        appid = None
        for cand in ('com.visualstudio.code', 'com.vscodium.codium'):
            if cand in out:
                appid = cand
                break
        if appid:
            return run([flatpak, 'run', appid, f"--extensionDevelopmentPath={str(EXT_DIR)}", "--command", "starkygui.openDashboard"])

    print('VS Code CLI not found. Build completed. To launch manually later:')
    print(f"  code --extensionDevelopmentPath={EXT_DIR} --command starkygui.openDashboard")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
