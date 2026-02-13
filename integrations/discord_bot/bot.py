from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional

from config import get_config

from .bridge import BridgeState, decide_approval, load_bridge_state, poll_events, start_run
from .state import (
    add_allowlisted_user,
    append_chat_log,
    clear_pairing_code,
    create_pairing_code,
    is_user_allowlisted,
    validate_pairing_code,
)


KILL_SWITCH = os.path.join(os.path.dirname(__file__), "..", "..", "runtime", "remote_kill.switch")


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _kill_switch_active() -> bool:
    try:
        return os.path.exists(KILL_SWITCH)
    except Exception:
        return False


def _remote_enabled() -> bool:
    try:
        return bool(getattr(get_config().security, "remote_enabled", False))
    except Exception:
        return False


def _format_event_brief(e: Dict[str, Any]) -> str:
    if e.get("type") == "approval_request":
        return f"Approval requested ({e.get('risk') or 'medium'}): {e.get('cmd_str') or ''}".strip()
    stage = e.get("stage") or e.get("type") or "event"
    msg = e.get("message") or e.get("cmd_str") or ""
    return f"{stage}: {msg}".strip()


async def run_discord_bot() -> None:
    try:
        import discord  # type: ignore
    except Exception:
        print("discord.py is not installed. Install it with: pip install discord.py", file=sys.stderr)
        raise

    token = (os.environ.get("DISCORD_BOT_TOKEN") or "").strip()
    if not token:
        raise SystemExit("Missing DISCORD_BOT_TOKEN env var.")

    intents = discord.Intents.default()
    intents.message_content = True  # requires enabling privileged intent in Discord developer portal
    client = discord.Client(intents=intents)

    # Per-user runtime state
    active_run_by_user: Dict[str, str] = {}
    poll_task_by_user: Dict[str, asyncio.Task] = {}
    pending_approvals_by_user: Dict[str, Dict[str, Dict[str, Any]]] = {}

    async def _send_dm(user: "discord.User", text: str) -> None:
        try:
            await user.send(text[:1900])
        except Exception:
            pass

    async def _poll_run(user: "discord.User", bridge: BridgeState, run_id: str) -> None:
        uid = str(user.id)
        next_idx = 0
        last_flush = time.time()
        log_buf: List[str] = []
        finished = False

        append_chat_log({"type": "run_poll_start", "user_id": uid, "run_id": run_id})
        try:
            while not finished:
                events, next_idx, err = poll_events(bridge, run_id, next_idx, timeout=20.0)
                if err:
                    # Backoff on bridge errors
                    await asyncio.sleep(2.0)
                    continue
                for e in events:
                    et = str(e.get("type") or "")
                    if et == "approval_request":
                        aid = str(e.get("id") or "")
                        if aid:
                            pending_approvals_by_user.setdefault(uid, {})[aid] = e
                            await _send_dm(
                                user,
                                "\n".join(
                                    [
                                        f"Approval requested: `{aid}`",
                                        f"Command: {e.get('cmd_str') or '—'}",
                                        f"CWD: {e.get('cwd') or '—'}",
                                        f"Risk: {e.get('risk') or 'medium'}",
                                        "",
                                        f"Reply with: `approve {aid}` or `deny {aid}`",
                                    ]
                                ),
                            )
                        continue
                    if et == "approval_decision":
                        aid = str(e.get("id") or "")
                        if aid:
                            pending_approvals_by_user.get(uid, {}).pop(aid, None)
                        log_buf.append(_format_event_brief(e))
                        continue
                    stage = str(e.get("stage") or "")
                    if stage == "log":
                        msg = str(e.get("message") or "")
                        if msg:
                            log_buf.append(msg)
                        continue
                    if stage in {"start", "end", "error"}:
                        log_buf.append(_format_event_brief(e))
                        if stage == "end" or stage == "error":
                            finished = True
                        continue

                # Periodic flush to avoid DM spam
                now = time.time()
                if log_buf and (now - last_flush > 3.5):
                    chunk = "\n".join(log_buf[-30:])
                    await _send_dm(user, f"Run `{run_id}` update:\n```text\n{chunk}\n```")
                    last_flush = now
                    # keep tail
                    log_buf = log_buf[-80:]

                if finished:
                    break
                await asyncio.sleep(1.0)
        finally:
            active_run_by_user.pop(uid, None)
            poll_task_by_user.pop(uid, None)
            append_chat_log({"type": "run_poll_end", "user_id": uid, "run_id": run_id})

    @client.event  # type: ignore[misc]
    async def on_ready() -> None:
        print(f"Discord bot ready as {client.user}")

    @client.event  # type: ignore[misc]
    async def on_message(message: "discord.Message") -> None:
        if message.author == client.user:
            return
        # DM-only
        if message.guild is not None:
            return

        user = message.author
        uid = str(user.id)
        text = (message.content or "").strip()
        if not text:
            return

        append_chat_log({"type": "dm_in", "user_id": uid, "username": str(user), "text": text})

        # Pairing is allowed even if not allowlisted.
        m = re.match(r"^pair\\s+(.+)$", text, flags=re.I)
        if m:
            code = m.group(1).strip()
            if validate_pairing_code(code):
                add_allowlisted_user(uid, str(user))
                clear_pairing_code()
                await _send_dm(user, "Paired. You are now allowlisted for remote control.")
                append_chat_log({"type": "paired", "user_id": uid, "username": str(user)})
            else:
                await _send_dm(user, "Pairing failed. Code invalid or expired.")
            return

        if text.lower() in {"help", "?", "commands"}:
            await _send_dm(
                user,
                "\n".join(
                    [
                        "Commands:",
                        "- `pair <code>`",
                        "- `status`",
                        "- `approve <approval_id>` / `deny <approval_id>`",
                        "- `run <prompt>` (or just type a prompt)",
                    ]
                ),
            )
            return

        if not is_user_allowlisted(uid):
            await _send_dm(user, "Not paired. Ask the local machine to generate a pairing code and DM: `pair <code>`.")
            return

        if _kill_switch_active():
            await _send_dm(user, "Remote execution is disabled (kill switch active).")
            return

        if text.lower() == "status":
            run_id = active_run_by_user.get(uid) or "—"
            pending = list((pending_approvals_by_user.get(uid) or {}).keys())
            await _send_dm(
                user,
                "\n".join(
                    [
                        f"Remote enabled: {'yes' if _remote_enabled() else 'no'}",
                        f"Active run: {run_id}",
                        f"Pending approvals: {', '.join(pending) if pending else '—'}",
                    ]
                ),
            )
            return

        m = re.match(r"^(approve|deny)\\s+([a-z0-9_\\-]+)\\s*$", text, flags=re.I)
        if m:
            if not _remote_enabled():
                await _send_dm(user, "Remote control is disabled in config (security.remote_enabled=off).")
                return
            action = m.group(1).lower()
            approval_id = m.group(2)
            bridge = load_bridge_state()
            if not bridge:
                await _send_dm(user, "Bridge is not running. Start StarkyGUI or the bridge service.")
                return
            ok, err = decide_approval(bridge, approval_id, allow=(action == "approve"))
            if ok:
                await _send_dm(user, f"{'Approved' if action == 'approve' else 'Denied'} `{approval_id}`.")
                append_chat_log({"type": "approval_decision", "user_id": uid, "approval_id": approval_id, "allow": action == "approve"})
            else:
                await _send_dm(user, f"Failed to send decision: {err}")
            return

        # Start a run
        if not _remote_enabled():
            await _send_dm(user, "Remote control is disabled in config (security.remote_enabled=off). Enable it to run actions.")
            return

        prompt = text
        m = re.match(r"^run\\s+(.+)$", text, flags=re.I)
        if m:
            prompt = m.group(1).strip()

        if active_run_by_user.get(uid):
            await _send_dm(user, f"You already have an active run: `{active_run_by_user[uid]}`. Say `status` to see it.")
            return

        bridge = load_bridge_state()
        if not bridge:
            await _send_dm(user, "Bridge is not running. Start StarkyGUI or the bridge service.")
            return

        run_id, err = start_run(
            bridge,
            prompt,
            controller="hummingbird",
            ui_target="",
            ui_panel="",
            origin="discord",
            actor={"platform": "discord", "user_id": uid, "username": str(user)},
        )
        if not run_id:
            await _send_dm(user, f"Failed to start run: {err}")
            return

        active_run_by_user[uid] = run_id
        await _send_dm(user, f"Run started: `{run_id}`")
        append_chat_log({"type": "run_start", "user_id": uid, "username": str(user), "run_id": run_id, "prompt": prompt})
        poll_task_by_user[uid] = asyncio.create_task(_poll_run(user, bridge, run_id))

    await client.start(token)


def main() -> None:
    # Convenience helper for local pairing
    if os.environ.get("DISCORD_PAIR", "").strip().lower() in {"1", "true", "yes", "on"}:
        code = create_pairing_code()
        print(f"Pairing code: {code}")
        return
    asyncio.run(run_discord_bot())


if __name__ == "__main__":
    main()

