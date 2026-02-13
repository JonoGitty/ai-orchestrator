from __future__ import annotations

import json
import os
import platform
import re
import shlex
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from config import get_config

PLUGIN_NAME = "installai"
ABOUT = "AI-guided installer for system and Python packages (approval-gated)."


class InstallAIPlugin:
    name = "installai"
    about = "AI-guided installer for system and Python packages (approval-gated)."

    def __init__(self, env: Dict[str, Any]) -> None:
        self.env = env
        base = env.get("BASE_DIR")
        self.BASE_DIR: Path = Path(base) if base else Path.cwd()
        self.run_cmd = env.get("run_cmd")
        self.spawn_cmd = env.get("spawn_cmd")

    def _parse_launch_pref(self, text: str) -> Tuple[str, Optional[bool]]:
        t = (text or "").strip()
        if not t:
            return "", None
        low = t.lower()
        launch_pref: Optional[bool] = None

        neg = re.search(r"\b(don't|do not|dont|no|skip|without)\b.*\b(launch|open|start|run)\b", low)
        pos = re.search(
            r"\b(launch|open|start|run)\b.*\b(when done|after install|after installing|when finished|once installed)\b",
            low,
        )
        if neg:
            launch_pref = False
        elif pos or re.search(r"\band\s+(launch|open|start|run)\b", low):
            launch_pref = True

        # Remove launch-related phrases to keep the install prompt clean.
        t = re.sub(
            r"\b(and\s+)?(launch|open|start|run)\b\s*(when done|after install|after installing|when finished|once installed)?",
            "",
            t,
            flags=re.I,
        )
        t = re.sub(r"\b(no|skip|without)\s+(launch|open|start|run)\b", "", t, flags=re.I)
        t = re.sub(r"\s+", " ", t).strip()
        return t, launch_pref

    def _known_flatpak_id(self, prompt: str) -> str:
        low = (prompt or "").lower()
        if re.search(r"\bmission\s+cent(er|re)\b", low):
            return "io.missioncenter.MissionCenter"
        return ""

    def _os_info(self) -> Dict[str, str]:
        sysname = platform.system().lower()
        info: Dict[str, str] = {
            "os": sysname,
            "distro": "",
            "distro_like": "",
        }
        if sysname == "linux":
            try:
                data = Path("/etc/os-release").read_text(encoding="utf-8", errors="ignore")
                for line in data.splitlines():
                    if line.startswith("ID="):
                        info["distro"] = line.split("=", 1)[1].strip().strip('"')
                    if line.startswith("ID_LIKE="):
                        info["distro_like"] = line.split("=", 1)[1].strip().strip('"')
            except Exception:
                pass
        return info

    def _pkg_manager(self) -> Optional[str]:
        sysname = platform.system().lower()
        if sysname == "linux":
            for name in ("apt", "dnf", "pacman", "yum", "zypper"):
                if shutil.which(name):
                    return name
            return None
        if sysname == "darwin":
            return "brew" if shutil.which("brew") else None
        if sysname == "windows":
            if shutil.which("winget"):
                return "winget"
            if shutil.which("choco"):
                return "choco"
        return None

    def _allowed_binaries(self) -> set[str]:
        sysname = platform.system().lower()
        allowed = {"sudo", "pip", "pip3", "python", "python3", "git", "ls"}
        if sysname == "linux":
            allowed.update({"apt", "apt-get", "dnf", "yum", "pacman", "zypper", "flatpak", "snap"})
        elif sysname == "darwin":
            allowed.update({"brew"})
        elif sysname == "windows":
            allowed.update({"winget", "choco"})
        return allowed

    def _model_config(self) -> Tuple[str, float]:
        cfg = get_config().llm
        model = cfg.system_model or cfg.model
        if model == cfg.system_model and model.endswith("-mini"):
            model = cfg.model
        temperature = cfg.system_temperature if cfg.system_temperature is not None else 0.2
        return model, float(temperature)

    def _llm_plan(self, prompt: str) -> Dict[str, Any]:
        try:
            from cloud_agent.cloud_client import get_client, _load_api_key
        except Exception:
            raise RuntimeError("Cloud client not available.")
        try:
            _load_api_key()
            client = get_client()
        except Exception:
            raise RuntimeError("No OpenAI API key found or client unavailable.")

        os_info = self._os_info()
        manager = self._pkg_manager() or "unknown"
        model, temperature = self._model_config()

        system_prompt = (
            "You are an installer planner. Convert the user request into a safe, OS-appropriate plan. "
            "Return JSON only. No prose.\n"
            "Schema: {\"steps\":[{\"cmd\":[...],\"type\":\"sys|pip|flatpak|snap|brew|winget|choco\",\"note\":\"...\"}],"
            "\"fallbacks\":[{\"cmd\":[...],\"type\":\"sys|pip|flatpak|snap|brew|winget|choco\",\"note\":\"...\"}],"
            "\"verify\":[{\"cmd\":[...],\"note\":\"...\"}],\"notes\":\"...\"}\n"
            "Rules: use only supported package managers for the OS; no shell operators, pipes, or &&. "
            "Each cmd is a list of tokens; include sudo only when needed. "
            "If apt is used, include an apt update step before install. "
            "Prefer distro repos first, then flatpak or snap if suitable. "
            "Add verify commands (e.g., ['which','app'] or manager-specific list/info). "
            "If you are unsure, return an empty steps list with a note."
        )
        user_prompt = (
            f"OS={os_info.get('os')} distro={os_info.get('distro')} like={os_info.get('distro_like')} "
            f"pkg_manager={manager}. Request: {prompt.strip()}"
        )
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                response_format={"type": "json_object"},
            )
        except Exception:
            resp = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
            )
        raw = (resp.choices[0].message.content or "").strip()
        return self._parse_json(raw)

    def _parse_json(self, raw: str) -> Dict[str, Any]:
        # Attempt direct JSON parse
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
        # Try to extract first JSON object
        m = re.search(r"(\{.*\})", raw, flags=re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1))
            except Exception:
                pass
        return {"steps": [], "notes": "Failed to parse JSON plan."}

    def _normalize_cmd_list(self, items: Any) -> List[Dict[str, Any]]:
        if not isinstance(items, list):
            return []
        normalized: List[Dict[str, Any]] = []
        for step in items:
            if not isinstance(step, dict):
                continue
            cmd = step.get("cmd")
            if isinstance(cmd, str):
                try:
                    cmd = shlex.split(cmd)
                except Exception:
                    cmd = None
            if not isinstance(cmd, list) or not cmd:
                continue
            normalized.append(
                {
                    "cmd": [str(c) for c in cmd],
                    "type": str(step.get("type") or ""),
                    "note": str(step.get("note") or ""),
                }
            )
        return normalized

    def _normalize_verify(self, plan: Dict[str, Any]) -> List[Dict[str, Any]]:
        items = plan.get("verify") or []
        if not isinstance(items, list):
            return []
        normalized: List[Dict[str, Any]] = []
        for step in items:
            if isinstance(step, str):
                try:
                    cmd = shlex.split(step)
                except Exception:
                    cmd = None
                if not cmd:
                    continue
                normalized.append({"cmd": [str(c) for c in cmd], "note": ""})
                continue
            if not isinstance(step, dict):
                continue
            cmd = step.get("cmd")
            if isinstance(cmd, str):
                try:
                    cmd = shlex.split(cmd)
                except Exception:
                    cmd = None
            if not isinstance(cmd, list) or not cmd:
                continue
            normalized.append({"cmd": [str(c) for c in cmd], "note": str(step.get("note") or "")})
        return normalized

    def _run_steps(self, steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        allowed = self._allowed_binaries()
        for step in steps:
            cmd = step.get("cmd") or []
            if not cmd:
                continue
            # Skip git clone if target dir already exists
            if cmd[0] == "git" and len(cmd) > 1 and cmd[1] == "clone":
                target = cmd[-1]
                if re.match(r"^(https?://|git@)", target):
                    m = re.search(r"/([^/]+?)(?:\\.git)?$", target)
                    if m:
                        target = m.group(1)
                try:
                    if Path(target).exists():
                        results.append({"cmd": cmd, "ok": True, "result": {"skipped": True, "reason": "target exists"}})
                        continue
                except Exception:
                    pass
            # Skip pip -r when requirements file is missing
            if cmd[0] in {"pip", "pip3"} and "-r" in cmd:
                try:
                    idx = cmd.index("-r")
                    req = cmd[idx + 1] if idx + 1 < len(cmd) else ""
                    if req and not Path(req).exists():
                        results.append({"cmd": cmd, "ok": False, "error": f"Requirements file not found: {req}"})
                        continue
                except Exception:
                    pass
            if cmd[0] in {"apt", "apt-get", "dnf", "yum", "pacman", "zypper"}:
                cmd = ["sudo", *cmd]
            bin_name = str(cmd[0])
            if bin_name not in allowed:
                results.append(
                    {
                        "cmd": cmd,
                        "ok": False,
                        "error": f"Blocked binary: {bin_name}",
                    }
                )
                continue
            if not self.run_cmd:
                results.append(
                    {
                        "cmd": cmd,
                        "ok": False,
                        "error": "run_cmd not available",
                    }
                )
                continue
            try:
                res = self.run_cmd(cmd, mode="write")
                ok = True
                err_msg = ""
                if isinstance(res, dict):
                    rc = res.get("rc")
                    if rc not in (None, 0):
                        ok = False
                        err_msg = (res.get("stderr") or "").strip()
                if not ok and not err_msg:
                    err_msg = "Command failed"
                if ok:
                    results.append({"cmd": cmd, "ok": ok, "result": res})
                else:
                    results.append({"cmd": cmd, "ok": ok, "error": err_msg, "result": res})
            except Exception as e:
                results.append({"cmd": cmd, "ok": False, "error": str(e)})
        return results

    def _run_verify(self, checks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        if not checks:
            return results
        allowed = self._allowed_binaries()
        for step in checks:
            cmd = step.get("cmd") or []
            if not cmd:
                continue
            bin_name = str(cmd[0])
            if bin_name not in allowed and bin_name not in {"which"}:
                results.append({"cmd": cmd, "ok": False, "error": f"Blocked verify binary: {bin_name}"})
                continue
            if not self.run_cmd:
                results.append({"cmd": cmd, "ok": False, "error": "run_cmd not available"})
                continue
            try:
                res = self.run_cmd(cmd, mode="read")
                out = (res.get("stdout") or "") if isinstance(res, dict) else ""
                ok = True
                if isinstance(res, dict) and res.get("rc") not in (None, 0):
                    ok = False
                if bin_name == "which" and not out.strip():
                    ok = False
                if ok:
                    results.append({"cmd": cmd, "ok": ok, "result": res})
                else:
                    err_msg = ""
                    if isinstance(res, dict):
                        err_msg = (res.get("stderr") or "").strip()
                    if not err_msg:
                        err_msg = "Verification failed"
                    results.append({"cmd": cmd, "ok": ok, "error": err_msg, "result": res})
            except Exception as e:
                results.append({"cmd": cmd, "ok": False, "error": str(e)})
        return results

    def _extract_app_name(self, prompt: str) -> str:
        s = (prompt or "").strip()
        s = re.sub(r"^install\s+", "", s, flags=re.I)
        s = re.sub(r"\b(app|application|package|flatpak|snap|desktop)\b", "", s, flags=re.I)
        s = re.sub(r"\s+", " ", s).strip()
        return s

    def _looks_like_repo(self, prompt: str) -> bool:
        return bool(re.search(r"https?://|git@|github\.com|gitlab\.com|bitbucket\.org", prompt or "", flags=re.I))

    def _find_desktop_ids(self, app_name: str) -> List[str]:
        name = (app_name or "").strip().lower()
        if not name:
            return []
        tokens = re.findall(r"[a-z0-9]+", name)
        if not tokens:
            return []
        roots = [
            Path("/usr/share/applications"),
            Path.home() / ".local/share/applications",
        ]
        out: List[str] = []
        for root in roots:
            if not root.exists():
                continue
            for p in root.glob("*.desktop"):
                try:
                    txt = p.read_text(encoding="utf-8", errors="ignore")
                except Exception:
                    continue
                fname = p.stem.lower()
                m = re.search(r"^Name=(.+)$", txt, flags=re.MULTILINE)
                disp = (m.group(1).strip().lower() if m else "")
                hay = f"{fname} {disp}"
                if any(tok in hay for tok in tokens):
                    out.append(p.stem)
        seen = set()
        uniq: List[str] = []
        for it in out:
            if it in seen:
                continue
            seen.add(it)
            uniq.append(it)
        return uniq

    def _extract_flatpak_ids(self, steps: List[Dict[str, Any]]) -> List[str]:
        out: List[str] = []
        for step in steps:
            cmd = step.get("cmd") or []
            if not cmd or str(cmd[0]) != "flatpak":
                continue
            if "install" not in cmd:
                continue
            for tok in reversed(cmd):
                if not str(tok).startswith("-") and str(tok) not in {"flathub"}:
                    out.append(str(tok))
                    break
        return out

    def _flatpak_installed_ids(self) -> set[str]:
        if not self.run_cmd:
            return set()
        try:
            res = self.run_cmd(["flatpak", "list", "--app", "--columns=application"], mode="read")
        except Exception:
            return set()
        out = (res.get("stdout") or "") if isinstance(res, dict) else ""
        return {ln.strip() for ln in out.splitlines() if ln.strip()}

    def _extract_snap_names(self, steps: List[Dict[str, Any]]) -> List[str]:
        out: List[str] = []
        for step in steps:
            cmd = step.get("cmd") or []
            if not cmd or str(cmd[0]) != "snap":
                continue
            if "install" not in cmd:
                continue
            for tok in reversed(cmd):
                if not str(tok).startswith("-") and str(tok) not in {"install"}:
                    out.append(str(tok))
                    break
        return out

    def _extract_pkg_names(self, steps: List[Dict[str, Any]]) -> List[str]:
        out: List[str] = []
        for step in steps:
            cmd = step.get("cmd") or []
            if not cmd:
                continue
            if cmd[0] in {"apt", "apt-get", "dnf", "yum", "pacman", "zypper"}:
                for tok in reversed(cmd):
                    if not str(tok).startswith("-") and str(tok) not in {"install"}:
                        out.append(str(tok))
                        break
        return out

    def _launch_app(self, prompt: str, plan: Dict[str, Any], verify_results: List[Dict[str, Any]]) -> None:
        if self._looks_like_repo(prompt):
            print("Launch skipped: repo install detected.")
            return
        if not self.spawn_cmd:
            print("Launch skipped: spawn_cmd not available.")
            return
        steps = self._normalize_cmd_list(plan.get("steps") or []) + self._normalize_cmd_list(plan.get("fallbacks") or [])
        flatpak_ids = self._extract_flatpak_ids(steps)
        snap_names = self._extract_snap_names(steps)
        pkg_names = self._extract_pkg_names(steps)
        bin_names: List[str] = []
        for res in verify_results:
            cmd = res.get("cmd") or []
            if res.get("ok") and cmd and cmd[0] == "which" and len(cmd) > 1:
                bin_names.append(str(cmd[1]))

        app_name = self._extract_app_name(prompt)
        desktop_ids = self._find_desktop_ids(app_name)

        launch_attempts: List[Tuple[str, List[str]]] = []
        installed_flatpaks = self._flatpak_installed_ids() if flatpak_ids else set()
        for app_id in flatpak_ids:
            if installed_flatpaks and app_id not in installed_flatpaks:
                continue
            launch_attempts.append(("flatpak", ["flatpak", "run", app_id]))
        for name in snap_names:
            launch_attempts.append(("snap", ["snap", "run", name]))
        for bn in bin_names:
            launch_attempts.append(("bin", [bn]))
        for pkg in pkg_names:
            launch_attempts.append(("bin", [pkg]))
        gtk = shutil.which("gtk-launch")
        if gtk:
            for did in desktop_ids:
                launch_attempts.append(("desktop", ["gtk-launch", did]))

        for kind, cmd in launch_attempts:
            try:
                rc = self.spawn_cmd(cmd)
            except Exception:
                rc = 1
            if rc == 0:
                print(f"Launch: OK ({kind}) -> {' '.join(cmd)}")
                return
        if flatpak_ids:
            print("Launch skipped: no runnable target found. If installed via Flatpak, try: flatpak run <app-id>.")
        else:
            print("Launch skipped: no runnable target found. Try /apps then /openapp NAME.")

    def _confirm(self, prompt: str) -> bool:
        try:
            ans = input(prompt).strip().lower()
        except Exception:
            return False
        return ans in {"y", "yes"}

    def _print_json(self, obj: Dict[str, Any]) -> None:
        print(json.dumps(obj, ensure_ascii=True))

    def _handle_install(self, prompt: str, as_json: bool, assume_yes: bool, plan_only: bool, launch_pref: Optional[bool] = None) -> None:
        if not prompt.strip():
            print("Usage: /installai PROMPT")
            return
        try:
            plan = self._llm_plan(prompt)
        except RuntimeError as e:
            print(str(e))
            return
        steps = self._normalize_cmd_list(plan.get("steps") or [])
        fallbacks = self._normalize_cmd_list(plan.get("fallbacks") or [])
        verify = self._normalize_verify(plan)
        known_flatpak = self._known_flatpak_id(prompt)
        if known_flatpak:
            # Replace placeholder flatpak IDs if present
            for step in steps + fallbacks:
                cmd = step.get("cmd") or []
                if cmd and cmd[0] == "flatpak" and "install" in cmd:
                    if cmd[-1].startswith(("com.example.", "org.freedesktop.")):
                        cmd[-1] = known_flatpak
            # Ensure fallback includes known flatpak id
            if not any(
                (s.get("cmd") or [])[:2] == ["flatpak", "install"] and (s.get("cmd") or [])[-1] == known_flatpak
                for s in fallbacks
            ):
                fallbacks.insert(0, {"cmd": ["flatpak", "install", "-y", "flathub", known_flatpak], "type": "flatpak", "note": "Known Flatpak app id"})
        if not steps:
            note = plan.get("notes") or "No install steps generated."
            if as_json:
                self._print_json({"steps": [], "results": [], "notes": str(note)})
            else:
                print(str(note))
            return
        if as_json:
            self._print_json({"steps": steps, "fallbacks": fallbacks, "verify": verify, "notes": str(plan.get("notes") or "")})
        else:
            print("Install plan:")
            for i, step in enumerate(steps, 1):
                cmd = " ".join(step.get("cmd") or [])
                note = step.get("note") or ""
                print(f"  {i}. {cmd}{'  # ' + note if note else ''}")
        if plan_only:
            return
        if not assume_yes:
            if not self._confirm("Run these steps? [y/N]: "):
                print("Cancelled.")
                return
        results = self._run_steps(steps)
        if as_json:
            self._print_json({"steps": steps, "results": results})
        else:
            for res in results:
                cmd_str = " ".join(res.get("cmd") or [])
                if res.get("ok"):
                    print(f"OK: {cmd_str}")
                else:
                    print(f"ERR: {cmd_str} -> {res.get('error')}")
        verify_results = self._run_verify(verify)
        if verify_results:
            if as_json:
                self._print_json({"verify": verify, "verify_results": verify_results})
            else:
                print("Verify:")
                for res in verify_results:
                    cmd_str = " ".join(res.get("cmd") or [])
                    if res.get("ok"):
                        print(f"OK: {cmd_str}")
                    else:
                        print(f"ERR: {cmd_str} -> {res.get('error')}")
        if any(not r.get("ok") for r in verify_results) and fallbacks:
            if not assume_yes:
                if not self._confirm("Verification failed. Try fallback steps? [y/N]: "):
                    return
            fallback_results = self._run_steps(fallbacks)
            if as_json:
                self._print_json({"fallbacks": fallbacks, "results": fallback_results})
            else:
                print("Fallbacks:")
                for res in fallback_results:
                    cmd_str = " ".join(res.get("cmd") or [])
                    if res.get("ok"):
                        print(f"OK: {cmd_str}")
                    else:
                        print(f"ERR: {cmd_str} -> {res.get('error')}")

        install_ok = any(r.get("ok") for r in results)
        verify_ok = all(r.get("ok") for r in verify_results) if verify_results else True
        if install_ok and verify_ok and not plan_only:
            if launch_pref is None:
                if self._confirm("Launch now? [y/N]: "):
                    launch_pref = True
                else:
                    launch_pref = False
            if launch_pref:
                self._launch_app(prompt, plan, verify_results)

    def handle_command(self, line: str, cache: List[Any]) -> Tuple[bool, List[Any]]:
        if not line.startswith("/installai"):
            return False, cache
        try:
            parts = shlex.split(line)
        except Exception:
            print("Invalid command syntax.")
            return True, cache
        args = parts[1:]
        as_json = False
        assume_yes = False
        plan_only = False
        launch_pref: Optional[bool] = None
        rest: List[str] = []
        for a in args:
            if a == "--json":
                as_json = True
                continue
            if a in {"--yes", "-y"}:
                assume_yes = True
                continue
            if a == "--plan":
                plan_only = True
                continue
            if a in {"--launch", "--open", "--open-when-done", "--launch-when-done", "--openwhendone", "--launchwhendone"}:
                launch_pref = True
                continue
            if a in {"--no-launch", "--no-open", "--skip-launch", "--dont-launch", "--do-not-launch"}:
                launch_pref = False
                continue
            rest.append(a)
        prompt = " ".join(rest)
        prompt2, launch_pref2 = self._parse_launch_pref(prompt)
        if launch_pref is None:
            launch_pref = launch_pref2
        self._handle_install(prompt2 or prompt, as_json, assume_yes, plan_only, launch_pref)
        return True, cache

    def handle_natural(self, text: str) -> bool:
        t = (text or "").strip()
        low = t.lower()
        if not t:
            return False
        if low.startswith("install pip ") or low.startswith("install sys "):
            return False
        if re.match(r"^install\s+(ocr|window|screen|audio|bluetooth|devtools|media|ocr-langs|wayland|containers)\b", low):
            return False
        if "plugin" in low or "plugins" in low:
            return False
        m = re.match(r"^(?:use\s+)?install\s*ai\s+(?:to\s+)?(?:install\s+)?(.+)$", t, flags=re.I)
        if m:
            tail = (m.group(1) or "").strip()
            if tail:
                prompt = tail if tail.lower().startswith("install ") else f"install {tail}"
                prompt2, launch_pref = self._parse_launch_pref(prompt)
                self._handle_install(prompt2 or prompt, as_json=False, assume_yes=False, plan_only=False, launch_pref=launch_pref)
                return True
        if low.startswith("install "):
            prompt2, launch_pref = self._parse_launch_pref(t)
            self._handle_install(prompt2 or t, as_json=False, assume_yes=False, plan_only=False, launch_pref=launch_pref)
            return True
        return False

    def print_help_topic(self, topic: str) -> bool:
        t = topic.strip().lower()
        if t not in {"installai", "install-ai", "installer"}:
            return False
        print("InstallAI — AI-guided installer:")
        print("  /installai PROMPT         Install apps/packages from a natural request")
        print("  /installai --json PROMPT   Print JSON plan + results")
        print("  /installai --plan PROMPT   Plan only (no execution)")
        print("  /installai --yes PROMPT    Run without extra confirmation")
        print("  /installai --launch PROMPT     Install and launch when done")
        print("  /installai --no-launch PROMPT  Install and skip launch")
        print("  Example: /installai install discord and vlc")
        return True

    def print_extra_help(self) -> None:
        print("    /installai PROMPT               AI-guided installer (natural language)")
        print("    /installai --launch PROMPT      Install and launch when done")
        print("    /installai --no-launch PROMPT   Install and skip launch")

    def llm_context(self) -> str:
        return (
            "InstallAI plugin available: use /installai PROMPT for natural-language installs. "
            "It chooses OS-appropriate package managers, verifies installs, and runs commands with approval gating. "
            "Optional flags: /installai --launch PROMPT or /installai --no-launch PROMPT."
        )

    def commands_schema(self) -> list[str]:
        return [
            "/installai PROMPT",
            "/installai --json PROMPT",
            "/installai --plan PROMPT",
            "/installai --yes PROMPT",
            "/installai --launch PROMPT",
            "/installai --no-launch PROMPT",
        ]


def get_plugin(env: Dict[str, Any]) -> InstallAIPlugin:
    return InstallAIPlugin(env)
