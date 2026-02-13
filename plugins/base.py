from __future__ import annotations

from pathlib import Path
from typing import Protocol, Tuple, List, Dict, Any


class Plugin(Protocol):
    """Lightweight plugin protocol for Orchestrator.

    Implement any subset of the optional methods. Unimplemented methods
    should behave as no-ops via AttributeError checks in the registry.
    """

    name: str
    about: str  # optional: short description for /help topics

    def init(self, env: Dict[str, Any]) -> None:  # optional
        ...

    def handle_command(self, line: str, cache: List[Path]) -> Tuple[bool, List[Path]]:  # optional
        ...

    def handle_natural(self, text: str) -> bool:  # optional
        ...

    def print_help_topic(self, topic: str) -> bool:  # optional
        ...

    def print_extra_help(self) -> None:  # optional
        ...

    def llm_context(self) -> str:  # optional: short guidance for cloud LLM
        ...

    def commands_schema(self) -> list[str]:  # optional: list of supported slash commands
        ...

    def metadata(self) -> Dict[str, Any]:  # optional: structured plugin metadata
        ...
