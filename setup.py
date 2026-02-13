#!/usr/bin/env python3
from __future__ import annotations
import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"


def run(cmd, **kwargs):
    """Run a command, echoing it first."""
    print("+", " ".join(str(c) for c in cmd))
    subprocess.check_call(cmd, **kwargs)


def _detect_pkg_manager() -> str | None:
    if os.name == "nt":
        if shutil.which("winget"):
            return "winget"
        if shutil.which("choco"):
            return "choco"
        return None
    if sys.platform == "darwin":
        return "brew" if shutil.which("brew") else None
    for name in ("dnf", "apt", "pacman", "zypper"):
        if shutil.which(name):
            return name
    return None


def _session_type() -> str:
    sess = os.environ.get("XDG_SESSION_TYPE") or ""
    if not sess and os.environ.get("WAYLAND_DISPLAY"):
        sess = "wayland"
    return sess.lower()


def _linux_deps(mgr: str, session_type: str) -> list[str]:
    base = {
        "apt": ["wmctrl", "xdotool", "tesseract-ocr", "pulseaudio-utils", "brightnessctl", "bluez", "network-manager"],
        "dnf": ["wmctrl", "xdotool", "tesseract", "pavucontrol", "brightnessctl", "bluez", "NetworkManager-wifi"],
        "pacman": ["wmctrl", "xdotool", "tesseract", "pulseaudio", "brightnessctl", "bluez", "networkmanager"],
        "zypper": ["wmctrl", "xdotool", "tesseract-ocr", "pulseaudio-utils", "brightnessctl", "bluez", "NetworkManager"],
    }.get(mgr, [])
    wayland = {
        "apt": ["grim", "slurp", "wl-clipboard", "wtype", "ydotool", "xdg-desktop-portal"],
        "dnf": ["grim", "slurp", "wl-clipboard", "wtype", "ydotool", "xdg-desktop-portal"],
        "pacman": ["grim", "slurp", "wl-clipboard", "wtype", "ydotool", "xdg-desktop-portal"],
        "zypper": ["grim", "slurp", "wl-clipboard", "wtype", "ydotool", "xdg-desktop-portal"],
    }.get(mgr, [])
    pkgs = list(dict.fromkeys(base + (wayland if session_type == "wayland" else [])))
    return pkgs


def _system_deps_for(mgr: str) -> list[str]:
    if os.name == "nt":
        if mgr == "winget":
            return ["Tesseract.Tesseract"]
        if mgr == "choco":
            return ["tesseract"]
        return []
    if sys.platform == "darwin":
        return ["tesseract"] if mgr == "brew" else []
    return _linux_deps(mgr, _session_type())


def _install_system_deps(mgr: str, pkgs: list[str]) -> None:
    if not pkgs:
        print("No system packages to install for this OS.")
        return
    print(f"Installing system dependencies via {mgr}: {', '.join(pkgs)}")
    try:
        if mgr == "apt":
            run(["sudo", "apt", "update"])
            run(["sudo", "apt", "install", "-y", *pkgs])
        elif mgr == "dnf":
            run(["sudo", "dnf", "install", "-y", *pkgs])
        elif mgr == "pacman":
            run(["sudo", "pacman", "-S", "--noconfirm", *pkgs])
        elif mgr == "zypper":
            run(["sudo", "zypper", "install", "-y", *pkgs])
        elif mgr == "brew":
            run(["brew", "install", *pkgs])
        elif mgr == "winget":
            for pkg in pkgs:
                run(["winget", "install", "--id", pkg, "-e"])
        elif mgr == "choco":
            for pkg in pkgs:
                run(["choco", "install", "-y", pkg])
        else:
            print("No supported package manager detected.")
    except subprocess.CalledProcessError as e:
        print(f"System package install failed: {e}")


def _install_ui_pip_deps(venv_pip: Path) -> None:
    req = ROOT / "plugins" / "uicontrol" / "requirements.txt"
    if not req.exists():
        print("UI control requirements not found; skipping.")
        return
    print("Installing UI control Python deps (mss, pyautogui, pytesseract, pillow).")
    try:
        run([str(venv_pip), "install", "-r", str(req)])
    except subprocess.CalledProcessError as e:
        print(f"UI control deps install failed: {e}")


def _should_install(prompt: str, default_no: bool = True) -> bool:
    try:
        ans = input(prompt).strip().lower()
    except EOFError:
        ans = ""
    if not ans:
        return not default_no
    return ans in {"y", "yes"}


def configure_api_key() -> None:
    """Configure the OpenAI API key using the user's preferred method."""
    print("Choose how to store your OpenAI API key:")
    print("1. Environment variable (recommended for production)")
    print("2. System keyring (recommended for personal use)")
    print("3. Config file")
    print("4. Local file (development only)")

    while True:
        choice = input("Choose [1-4] or 'skip' to configure later: ").strip().lower()

        if choice in ("1", "env", "environment"):
            print("\nTo set as environment variable:")
            print("Linux/macOS: export OPENAI_API_KEY='your-key-here'")
            print("Windows:     set OPENAI_API_KEY=your-key-here")
            print("Or add it to your shell profile (.bashrc, .zshrc, etc.)")
            input("Press Enter when you've set the environment variable...")
            break

        elif choice in ("2", "keyring"):
            try:
                import keyring
                key = input("Enter your OpenAI API key (starts with 'sk-'): ").strip()
                if key:
                    keyring.set_password("ai_orchestrator", "openai_api_key", key)
                    print("V API key saved to system keyring.")
                else:
                    print("No key entered.")
                break
            except ImportError:
                print("? keyring package not available. Install with: pip install keyring")
                continue
            except Exception as e:
                print(f"? Failed to save to keyring: {e}")
                continue

        elif choice in ("3", "config", "file"):
            cfg_dir = Path.home() / ".config" / "ai_orchestrator"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            cfg_file = cfg_dir / "openai_api_key"
            key = input("Enter your OpenAI API key (starts with 'sk-'): ").strip()
            if key:
                cfg_file.write_text(key, encoding="utf-8")
                try:
                    os.chmod(cfg_dir, 0o700)
                    os.chmod(cfg_file, 0o600)
                except Exception:
                    pass
                print(f"V API key saved to: {cfg_file}")
            else:
                print("No key entered.")
            break

        elif choice in ("4", "local"):
            key_file = ROOT / "cloud_agent" / "apikey.txt"
            key = input("Enter your OpenAI API key (starts with 'sk-'): ").strip()
            if key:
                key_file.write_text(key, encoding="utf-8")
                print(f"??  API key saved to: {key_file} (development only - not secure!)")
            else:
                print("No key entered.")
            break

        elif choice == "skip":
            print("You can configure the API key later.")
            break

        else:
            print("Invalid choice. Please choose 1-4 or 'skip'.")


def main() -> None:
    parser = argparse.ArgumentParser(description="AI Orchestrator setup")
    parser.add_argument("--skip-key-setup", action="store_true", help="Skip API key setup prompt")
    parser.add_argument("--force-key-setup", action="store_true", help="Force API key prompt even if detected")
    parser.add_argument("--system-deps", action="store_true", help="Install OS-level dependencies")
    parser.add_argument("--ui-deps", action="store_true", help="Install UI control Python deps")
    parser.add_argument("--yes", action="store_true", help="Assume yes for setup prompts")
    args = parser.parse_args()

    print("=== AI Orchestrator Setup ===\n")
    print(f"Platform: {platform.system()} ({platform.platform()})")

    # 1) Create virtual environment
    if not VENV_DIR.exists():
        print(f"Creating virtualenv at {VENV_DIR} ...")
        run([sys.executable, "-m", "venv", str(VENV_DIR)])
    else:
        print(f"Virtualenv already exists at {VENV_DIR}")

    # 2) Work out paths to pip & python inside the venv
    if os.name == "nt":
        venv_python = VENV_DIR / "Scripts" / "python.exe"
        venv_pip = VENV_DIR / "Scripts" / "pip.exe"
    else:
        venv_python = VENV_DIR / "bin" / "python"
        venv_pip = VENV_DIR / "bin" / "pip"

    if not venv_python.exists():
        raise SystemExit(f"Could not find venv python at {venv_python}")

    # 3) Install requirements
    req = ROOT / "requirements.txt"
    if req.exists():
        print("\nInstalling dependencies from requirements.txt ...")
        run([str(venv_pip), "install", "-r", str(req)])
    else:
        print("WARNING: requirements.txt not found. Skipping dependency install.")

    # 3b) Optional UI control Python deps (mss/pyautogui/pytesseract)
    install_ui_deps = args.ui_deps or (args.yes and not args.ui_deps)
    if not args.ui_deps and not args.yes:
        install_ui_deps = _should_install("Install UI control Python deps (mss/pyautogui/pytesseract)? [y/N]: ")
    if install_ui_deps:
        _install_ui_pip_deps(venv_pip)

    # 3c) Optional OS-level deps
    install_sys_deps = args.system_deps or (args.yes and not args.system_deps)
    if not args.system_deps and not args.yes:
        install_sys_deps = _should_install("Install OS-level dependencies for system control? [y/N]: ")
    if install_sys_deps:
        mgr = _detect_pkg_manager()
        if not mgr:
            print("No supported package manager detected; skipping OS deps.")
        else:
            pkgs = _system_deps_for(mgr)
            _install_system_deps(mgr, pkgs)

    # 4) Configure API key
    print("\n" + "=" * 50)
    print("API KEY CONFIGURATION")
    print("=" * 50)
    print("The AI Orchestrator requires an OpenAI API key.")
    print("You can set it in several ways (in order of security):")
    print("1. Environment variable (most secure for production)")
    print("2. System keyring (secure, persistent)")
    print("3. Config file (secure for personal use)")
    print("4. Local file (development only, least secure)")
    print()

    if args.skip_key_setup:
        print("Skipping API key setup (as requested).")
    else:
        from cloud_agent.cloud_client import _load_api_key
        existing_key = None
        try:
            existing_key = _load_api_key()
        except Exception:
            existing_key = None
        if existing_key and not args.force_key_setup:
            print("V API key is already configured. Use --force-key-setup to change it.")
        else:
            configure_api_key()

    # 5) Final instructions
    print("\n=== Setup complete ===\n")
    print("To run the orchestrator, use:")
    if os.name == "nt":
        print(f'  "{venv_python}" orchestrator.py "Your prompt here"')
    else:
        print(f"  {venv_python} orchestrator.py \"Your prompt here\"")
    print("\nOr activate the venv first, then run:")
    if os.name == "nt":
        print(rf"  {VENV_DIR}\Scripts\activate")
        print('  python orchestrator.py "Your prompt here"')
    else:
        print(f"  source {VENV_DIR}/bin/activate")
        print('  python orchestrator.py "Your prompt here"')


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nSetup cancelled.")
