from __future__ import annotations

import json
import re
import shlex
import shutil
import subprocess
from pathlib import Path
import os
import time
import json
from typing import Any, Dict

from cloud_agent.cloud_client import get_plan
try:
    from cloud_agent.cloud_client import DEFAULT_SYSTEM as CLOUD_DEFAULT_SYSTEM
except Exception:
    CLOUD_DEFAULT_SYSTEM = ""
from config import get_config
from runtime.plan_runner import apply_plan, apply_plan_into

# ---------- classification heuristics ----------
PROG_HINT_IMPORTS = {"tkinter", "flask", "fastapi", "django", "gradio", "streamlit", "PyQt5", "PySide6", "wx"}
PROG_PATTERNS = [
    r"\.mainloop\(", r"@app\.route", r"\bFlask\(", r"\bFastAPI\(",
    r"\bargparse\.ArgumentParser\(", r"\buvicorn\.run", r"\bgradio as gr",
    r"\bstreamlit as st", r"\bst\.", r"\bsubprocess\.(run|Popen)\("
]


def _ensure_dirs(base_dir: Path) -> tuple[Path, Path]:
    running_dir = base_dir / "RUNNING"
    saved_dir = base_dir / "SAVED"
    running_dir.mkdir(exist_ok=True, parents=True)
    saved_dir.mkdir(exist_ok=True, parents=True)
    return running_dir, saved_dir


def _load_plugin_config() -> dict[str, Any]:
    cfg_path = Path(__file__).resolve().parent / "config.json"
    if not cfg_path.exists():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def classify_code(code: str) -> str:
    if not code:
        return "PROGRAM"
    if any(re.search(p, code) for p in PROG_PATTERNS):
        return "PROGRAM"
    for m in re.finditer(r'^\s*(?:from|import)\s+([A-Za-z0-9_\.]+)', code, flags=re.MULTILINE):
        mod = (m.group(1) or "").split(".")[0]
        if mod in PROG_HINT_IMPORTS:
            return "PROGRAM"
    if sum(1 for ln in code.splitlines() if ln.strip()) >= 120:
        return "PROGRAM"
    return "ONE_OFF"


def choose_root(policy: str, is_program: bool, saved_dir: Path, running_dir: Path) -> Path:
    if policy == "S":
        return saved_dir
    if policy == "D":
        return running_dir
    if policy == "K":
        return saved_dir  # we’ll ask after run but write to SAVED
    # Auto: program → SAVED, one-off → RUNNING
    return saved_dir if is_program else running_dir


def _absolutize_main_cmd(project_dir: str, run_cmd: str) -> str:
    """
    Best-effort: make the first file-like arg absolute (keeps python/node/etc unchanged).
    """
    if not run_cmd:
        return ""
    parts = shlex.split(run_cmd)
    if not parts:
        return ""
    # if using -m/-c, nothing to absolutize reliably
    for i in range(1, len(parts)):
        tok = parts[i]
        if tok in {"-m", "-c"}:  # module/code modes
            return run_cmd
        if tok.startswith("-"):
            continue
        # treat as a file/path
        if "/" in tok or "\\" in tok or Path(tok).suffix:
            parts[i] = str(Path(project_dir, tok).resolve())
            break
    return " ".join(shlex.quote(p) for p in parts)


def autorun(project_dir: Path) -> int:
    runner = project_dir / "run.sh"
    if not runner.exists():
        print("No run.sh created; nothing to run.")
        return 0
    print(f"▶ Running project via ./run.sh (cwd={project_dir}) …")
    return subprocess.run([str(runner)], cwd=str(project_dir)).returncode


def _build_system_prompt(llm_context: str) -> str:
    return CLOUD_DEFAULT_SYSTEM + ("\n\n[Runtime]\n" + llm_context if llm_context else "")


def _app_gen_llm_settings() -> tuple[str, float]:
    plugin_cfg = _load_plugin_config()
    cfg = get_config()
    model = plugin_cfg.get("app_gen_model") or getattr(cfg.llm, "app_gen_model", None) or cfg.llm.model
    temperature = plugin_cfg.get("app_gen_temperature")
    if temperature is None:
        temperature = getattr(cfg.llm, "app_gen_temperature", None)
    if temperature is None:
        temperature = cfg.llm.temperature
    return str(model), float(temperature)


def generate_and_apply(
    user_prompt: str,
    policy: str,
    base_dir: Path,
    *,
    llm_context: str = "",
) -> None:
    t0 = time.time()
    def _log(step: str) -> None:
        elapsed = max(0, time.time() - t0)
        print(f"[t+{elapsed:0.1f}s] {step}")
    ui_target = os.environ.get("ORCH_UI_TARGET", "").strip().lower()
    embed_requested = ui_target == "starky"
    if embed_requested:
        base_dir = base_dir / "starkygui_apps"
        llm_context = (llm_context + "\n\n[StarkyGUI]\n"
                       "Design the app to run inside StarkyGUI panels. "
                       "Do not open external windows. "
                       "Prefer responsive layouts, clear navigation, and in-app state persistence. "
                       "Use relative URLs for assets and API calls (avoid absolute /paths). "
                       "Store local state in the project folder and restore last session on load.").strip()
    _log("Starting app generation")
    _, saved_dir = _ensure_dirs(base_dir)
    bad_path = saved_dir / "bad_reply.json"
    sys_prompt = _build_system_prompt(llm_context)
    model, temperature = _app_gen_llm_settings()
    _log("Requesting plan from model")
    plan: Dict[str, Any] = get_plan(
        user_prompt,
        bad_reply_path=str(bad_path),
        system_prompt=sys_prompt,
        model=model,
        temperature=temperature,
    )
    _log("Applying plan to workspace")
    first_code = ""
    if isinstance(plan, dict):
        files = plan.get("files") or []
        if files and isinstance(files[0], dict):
            first_code = files[0].get("code", "") or ""
    is_program = classify_code(first_code) == "PROGRAM"
    running_dir, saved_dir = _ensure_dirs(base_dir)
    root = choose_root(policy, is_program, saved_dir, running_dir)
    result = apply_plan(plan, root, is_app=is_program)
    project_dir = Path(result["project_dir"])  # type: ignore
    run_cmd = result.get("run_cmd", "")
    abs_direct = _absolutize_main_cmd(str(project_dir), run_cmd)
    # If targeting StarkyGUI and an index.html exists, prefer static embed: no server needed
    if embed_requested:
        for cand in ("index.html", "static/index.html", "public/index.html"):
            if (project_dir / cand).exists():
                run_cmd = ""
                abs_direct = ""
                break
    if embed_requested and policy in {"D", "K"}:
        policy = "S"
        print("Starky embed requested; overriding delete/keep policy to save.")
    print("\n" + "="*66)
    print("Project ready")
    print("Directory:", project_dir)
    if result.get("stack"):
        print("Stack:   ", result["stack"])
    if result.get("venv"):
        print("venv:   ", result["venv"])
    if run_cmd:
        print("Direct (absolute):", abs_direct or "(n/a)")
        print("Direct (relative):", run_cmd)
        print("Launcher:          ./run.sh   (or ./run.command / run.bat)")
    if embed_requested:
        print(f"STARKY_APP_READY path={project_dir} run_cmd={run_cmd} abs_cmd={abs_direct or ''}".strip())
        _record_starky_app(project_dir, run_cmd, abs_direct)
        _write_starky_manifest(project_dir, run_cmd, abs_direct)
    print("="*66 + "\n")
    if embed_requested:
        print("Starky embed requested; skipping host autorun.")
    else:
        _log("Running app")
        try:
            rc = autorun(project_dir)
            print(f"Return code: {rc}")
        except Exception as ex:
            print(f"Run error: {ex}")
    if policy == "D":
        shutil.rmtree(project_dir, ignore_errors=True)
        print(f"Deleted: {project_dir}")
    elif policy == "K":
        try:
            ans = input(f"Keep project at '{project_dir}'? [y/N]: ").strip().lower()
        except EOFError:
            ans = ""
        if ans not in ("y", "yes"):
            shutil.rmtree(project_dir, ignore_errors=True)
            print(f"Deleted: {project_dir}")
        else:
            print(f"Kept: {project_dir}")
    else:
        print(f"Saved: {project_dir}")


def _record_starky_app(project_dir: Path, run_cmd: str, abs_cmd: str) -> None:
    try:
        base = Path(os.environ.get("BASE_DIR") or Path.cwd())
    except Exception:
        base = Path.cwd()
    registry = base / "runtime" / "starky_apps.json"
    registry.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "name": project_dir.name,
        "path": str(project_dir),
        "run_cmd": run_cmd,
        "abs_cmd": abs_cmd,
        "updated_at": time.time(),
    }
    data = {"apps": []}
    try:
        if registry.exists():
            data = json.loads(registry.read_text() or "{}")
    except Exception:
        data = {"apps": []}
    apps = data.get("apps") or []
    apps = [a for a in apps if a.get("path") != str(project_dir)]
    apps.insert(0, entry)
    data["apps"] = apps[:50]
    try:
        registry.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    except Exception:
        pass


def _is_noop_run_cmd(run_cmd: str) -> bool:
    if not run_cmd:
        return True
    low = run_cmd.strip().lower()
    if not low:
        return True
    if low.startswith("echo "):
        return True
    if "no entry point" in low:
        return True
    return False


def _detect_entry(project_dir: Path) -> str:
    for cand in ("index.html", "static/index.html", "public/index.html"):
        if (project_dir / cand).exists():
            return cand
    return ""


def _write_starky_manifest(project_dir: Path, run_cmd: str, abs_cmd: str) -> None:
    entry = _detect_entry(project_dir)
    cmd = abs_cmd or run_cmd or ""
    app_type = "static" if entry and _is_noop_run_cmd(cmd) else "server" if cmd else "static"
    manifest = {
        "id": project_dir.name,
        "name": project_dir.name,
        "type": app_type,
        "entry": entry,
        "run_cmd": cmd,
        "health_path": "/health",
    }
    try:
        (project_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2)
        )
    except Exception:
        pass


def generate_and_update(
    project_dir: Path,
    user_prompt: str,
    base_dir: Path,
    *,
    llm_context: str = "",
) -> None:
    embed_requested = os.environ.get("ORCH_UI_TARGET", "").strip().lower() == "starky"
    _, saved_dir = _ensure_dirs(base_dir)
    bad_path = saved_dir / "bad_reply.json"
    try:
        sys_prompt = _build_system_prompt(llm_context)
        model, temperature = _app_gen_llm_settings()
        plan: Dict[str, Any] = get_plan(
            user_prompt,
            bad_reply_path=str(bad_path),
            system_prompt=sys_prompt,
            model=model,
            temperature=temperature,
        )
    except Exception as e:
        msg = str(e)
        print("\nCloud generation failed.")
        if "429" in msg or "insufficient_quota" in msg or "quota" in msg.lower():
            print("Reason: API quota/rate limit (429).")
            print("Tips: set a valid API key or reduce usage. You can:")
            print("- Export OPENAI_API_KEY with a working key, or")
            print("- Put your key in cloud_agent/apikey.txt, or")
            print("- Try again later when quota resets.")
        else:
            print(f"Reason: {e}")
        print("Returning to prompt without exiting.")
        return
    try:
        result = apply_plan_into(plan, project_dir, is_app=True)
    except Exception as ex:
        print("\nUpdate failed.")
        emsg = str(ex)
        if "pygame" in emsg.lower() or "sdl" in emsg.lower():
            print("Hint: pygame may require SDL2 dev packages.")
            print("Fedora: sudo dnf install -y SDL2-devel SDL2_image-devel SDL2_mixer-devel SDL2_ttf-devel freetype-devel pkgconf-pkg-config")
            print("Ubuntu:  sudo apt-get install -y libsdl2-dev libsdl2-image-dev libsdl2-mixer-dev libsdl2-ttf-dev libfreetype6-dev pkg-config")
            print("Then re-run this update.")
        else:
            print(emsg)
        return
    print("\n=== Update complete ===")
    print("Project:", project_dir)
    if result.get("run_cmd"):
        abs_direct = _absolutize_main_cmd(str(project_dir), result.get("run_cmd", ""))
        print("Direct (absolute):", abs_direct)
        print("Direct (relative):", result.get("run_cmd"))
        if embed_requested:
            _record_starky_app(project_dir, result.get("run_cmd", ""), abs_direct)
            _write_starky_manifest(project_dir, result.get("run_cmd", ""), abs_direct)
    print("======================\n")
