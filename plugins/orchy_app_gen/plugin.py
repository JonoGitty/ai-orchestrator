from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple
import shlex
import sys

from utils.prompt import prompt_save_policy
from .app_gen import generate_and_apply, generate_and_update

PLUGIN_NAME = "orchy_app_gen"
ABOUT = "App generation and project updates via the heavy model."


class OrchyAppGenPlugin:
    name = "orchy_app_gen"
    about = "App generation and project updates via the heavy model."

    def __init__(self, env: Dict[str, Any]) -> None:
        self.env = env
        base = env.get("BASE_DIR")
        self.BASE_DIR: Path = Path(base) if base else Path.cwd()

    def _llm_context(self) -> str:
        getter = self.env.get("get_llm_context")
        if callable(getter):
            try:
                return str(getter())
            except Exception:
                return ""
        return ""

    def generate(self, user_prompt: str, policy: str) -> None:
        generate_and_apply(
            user_prompt,
            policy,
            self.BASE_DIR,
            llm_context=self._llm_context(),
        )

    def update(self, project_dir: Path, user_prompt: str) -> None:
        generate_and_update(
            project_dir,
            user_prompt,
            self.BASE_DIR,
            llm_context=self._llm_context(),
        )

    def _extract_prompt(self, line: str) -> str:
        _, prompt = self._parse_policy_and_prompt(line)
        return prompt

    def _parse_policy_and_prompt(self, line: str) -> Tuple[str | None, str]:
        raw = line.strip()
        try:
            parts = shlex.split(raw)
        except Exception:
            parts = raw.split()
        if not parts:
            return None, ""
        idx = 0
        if parts[0] == "/appgen":
            idx = 1
        elif len(parts) > 1 and parts[0] == "/app" and parts[1] == "gen":
            idx = 2
        args = parts[idx:]
        policy = None
        cleaned: List[str] = []
        i = 0
        while i < len(args):
            tok = args[i]
            if tok in {"--policy", "--save-policy"} and i + 1 < len(args):
                policy = args[i + 1].strip().upper()
                i += 2
                continue
            if tok in {"--auto-save", "--auto"}:
                policy = "A"
                i += 1
                continue
            if tok in {"--save", "--keep", "--delete"}:
                policy = {"--save": "S", "--keep": "K", "--delete": "D"}[tok]
                i += 1
                continue
            cleaned.append(tok)
            i += 1
        prompt = " ".join(cleaned).strip()
        if policy and policy not in {"A", "S", "D", "K"}:
            policy = None
        return policy, prompt

    def handle_command(self, line: str, cache: List[Path]) -> Tuple[bool, List[Path]]:
        if not (line.startswith("/appgen") or line.startswith("/app gen")):
            return False, cache
        policy, prompt = self._parse_policy_and_prompt(line)
        if not prompt:
            print("Usage: /appgen PROMPT")
            return True, cache
        if not policy and str(self.env.get("ORCH_UI_TARGET", "")).strip().lower() == "starky":
            policy = "A"
        if not policy:
            if not sys.stdin.isatty():
                policy = "A"
            else:
                policy = prompt_save_policy(default="A")
        if policy is None:
            print("Cancelled.")
            return True, cache
        self.generate(prompt, policy)
        return True, cache

    def handle_natural(self, text: str) -> bool:
        t = text.strip()
        low = t.lower()
        if low in {"appgen", "app gen"}:
            print("Usage: /appgen PROMPT")
            return True
        if low.startswith("appgen ") or low.startswith("app gen "):
            if low.startswith("appgen "):
                prompt = t[len("appgen"):].strip()
            else:
                prompt = t[len("app gen"):].strip()
            if not prompt:
                print("Usage: /appgen PROMPT")
                return True
            if not sys.stdin.isatty():
                policy = "A"
            else:
                policy = prompt_save_policy(default="A")
            if policy is None:
                print("Cancelled.")
                return True
            self.generate(prompt, policy)
            return True
        return False

    def print_help_topic(self, topic: str) -> bool:
        t = topic.strip().lower()
        if t not in {"appgen", "app-gen", "app"}:
            return False
        print("App Generation (orchy_app_gen):")
        print("  /appgen PROMPT      Generate a project/app via the app-gen plugin")
        print("  Aliases: /app gen")
        print("  Config: plugins/orchy_app_gen/config.json")
        print("  Model: uses app_gen_model/app_gen_temperature from that config (fallback to global config)")
        print("  Tip: natural requests can route through the fast controller.")
        return True

    def print_extra_help(self) -> None:
        print("    /appgen PROMPT                 Generate a project/app via the app-gen plugin (alias: /app gen)")

    def llm_context(self) -> str:
        return (
            "OrchyAppGen: App generation is available via /appgen or by core fallback. "
            "Generation uses the heavy model and applies plans to RUNNING/ or SAVED/."
        )

    def commands_schema(self) -> list[str]:
        return ["/appgen"]


def get_plugin(env: Dict[str, Any]) -> OrchyAppGenPlugin:
    return OrchyAppGenPlugin(env)
