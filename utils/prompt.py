from __future__ import annotations


def prompt_save_policy(default: str = "A") -> str | None:
    opts = "[A]uto  [S]ave  [D]elete  [K]eep/ask after run  |  [B]ack to cancel"
    try:
        r = input(
            f"Save policy:  {opts}\nChoose [A/S/D/K] or B to go back (default {default}): "
        ).strip().upper()
    except EOFError:
        r = ""
    if not r:
        r = default
    # Allow a quick back-out from generation
    if r in {"B", "BACK", "Q", "QUIT", "C", "CANCEL"}:
        return None
    return r if r in {"A", "S", "D", "K"} else default
