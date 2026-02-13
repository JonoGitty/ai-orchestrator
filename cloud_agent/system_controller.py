#!/usr/bin/env python3
from __future__ import annotations

import json
from typing import List, Any
import re

from .cloud_client import get_client, _load_api_key  # reuse configured OpenAI client
from config import get_config


SYSTEM_TRANSLATOR_PROMPT = (
    "You are a fast, lightweight controller for system actions.\n"
    "Your job: translate a natural-language user request into a small list of slash commands the host can execute.\n"
    "Only output commands from the provided Allowed Commands list.\n"
    "Do not invent new commands.\n"
    "You may compose multiple commands to complete a task.\n"
    "Follow any plugin-specific guidance in the Runtime Context (if provided).\n"
    "If an action requires arguments (e.g., /appgen), include the full user request as the argument.\n"
    "Prefer /plugins list when the user asks about installed plugins.\n"
    "Prefer /plugins list --about when the user asks about what plugins do.\n"
    "Use /about NAME when asked about a specific plugin.\n"
    "Use /openapp NAME to open installed apps (e.g., 'open spotify' → /openapp spotify).\n"
    "Do NOT suggest /starkygui install unless the user explicitly asks to install it.\n"
    "For generic install requests (e.g., 'install discord'), prefer /installai PROMPT when available.\n"
    "If the user mentions UI control/uicontrol, prefer /uicontrol shot --json and /uicontrol ocr --json; avoid placeholder coordinates.\n"
    "For UI actions, prefer /uicontrol find TEXT and /uicontrol click-text TEXT when possible (no raw coordinates).\n"
    "If nothing applies, output an empty list.\n"
    "Output strictly as JSON: {\"actions\":[\"/cmd arg\", ...]}\n"
)


_JSON_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL | re.IGNORECASE)
_FIRST_OBJ   = re.compile(r"(\{.*\})", re.DOTALL)
_FIRST_ARRAY = re.compile(r"(\[.*\])", re.DOTALL)


def _extract_json_candidates(raw: str) -> list[str]:
    cands: list[str] = []
    for m in _JSON_FENCE.finditer(raw):
        cands.append(m.group(1))
    if not cands:
        m = _FIRST_OBJ.search(raw)
        if m:
            cands.append(m.group(1))
        m2 = _FIRST_ARRAY.search(raw)
        if m2:
            cands.append(m2.group(1))
    return cands


def _json_load_lenient(txt: str) -> Any:
    txt2 = re.sub(r",(\s*[}\]])", r"\1", txt)
    return json.loads(txt2)


def _parse_actions(raw: str) -> List[str]:
    # Try strict JSON first
    try:
        obj = json.loads(raw)
        if isinstance(obj, list):
            return [str(a) for a in obj if isinstance(a, str)]
        actions = obj.get("actions") if isinstance(obj, dict) else []
        return [str(a) for a in (actions or []) if isinstance(a, str)]
    except Exception:
        pass
    # Try extracting JSON candidates (fenced or first object/array) with lenient loader
    for cand in _extract_json_candidates(raw):
        try:
            obj = _json_load_lenient(cand)
            if isinstance(obj, list):
                return [str(a) for a in obj if isinstance(a, str)]
            if isinstance(obj, dict):
                actions = obj.get("actions") or []
                return [str(a) for a in actions if isinstance(a, str)]
        except Exception:
            continue
    # Heuristic: collect slash commands from the text (one per line)
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip().startswith("/")]
    return lines[:5]


def _launch_pref_from_text(text: str) -> bool | None:
    t = (text or "").strip().lower()
    if not t:
        return None
    neg = re.search(r"\b(don't|do not|dont|no|skip|without)\b.*\b(launch|open|start|run)\b", t)
    pos = re.search(
        r"\b(launch|open|start|run)\b.*\b(when done|after install|after installing|when finished|once installed)\b",
        t,
    )
    if neg:
        return False
    if pos or re.search(r"\band\s+(launch|open|start|run)\b", t):
        return True
    return None


def translate_to_actions(
    user_text: str,
    allowed_commands: List[str],
    runtime_context: str | None = None,
) -> List[str]:
    cfg = get_config()
    model = getattr(cfg.llm, "system_model", None) or cfg.llm.model
    temperature = getattr(cfg.llm, "system_temperature", 0.2)
    try:
        _load_api_key()
        client = get_client()
    except Exception:
        print("⚠️ No OpenAI API key found or client unavailable; controller disabled. Set OPENAI_API_KEY or install openai.")
        return _heuristic_actions(user_text, allowed_commands)

    schema = "\n".join(f"- {c}" for c in allowed_commands)
    sys_prompt = SYSTEM_TRANSLATOR_PROMPT + "\nAllowed Commands:\n" + schema
    if runtime_context:
        sys_prompt += "\nRuntime Context:\n" + runtime_context.strip()

    messages = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_text.strip()},
    ]

    def _call(m):
        # Prefer JSON mode when available
        try:
            return client.chat.completions.create(
                model=m,
                messages=messages,
                temperature=temperature,
                response_format={"type": "json_object"},
            )
        except Exception:
            # Fallback without response_format for older APIs
            return client.chat.completions.create(
                model=m,
                messages=messages,
                temperature=temperature,
            )
    print(f"⚡ Fast controller: translating intent with {model}")
    try:
        resp = _call(model)
    except Exception as e1:
        # Fallback to heavy model if small model is unavailable/invalid
        heavy = cfg.llm.model
        print(f"↪ Falling back to heavy controller: {heavy}")
        try:
            resp = _call(heavy)
        except Exception as e2:
            # Both models failed — use heuristic local translation as a last resort
            print("❌ Both fast and heavy controllers failed; using heuristic.")
            return _heuristic_actions(user_text, allowed_commands)
    raw = (resp.choices[0].message.content or "").strip()
    actions = _parse_actions(raw)
    # Filter to allowed prefixes for safety
    allowed_prefixes = {c.split()[0] for c in allowed_commands if c.strip().startswith('/')}
    filtered = [a.strip() for a in actions if a.strip() and a.strip().split()[0] in allowed_prefixes]
    if filtered:
        filtered = _postprocess_actions(user_text, filtered, allowed_commands)
        if filtered:
            print(f"✅ Controller actions: {filtered}")
            return filtered
        print("⚠️ Controller actions were filtered; using heuristic.")
        return _heuristic_actions(user_text, allowed_commands)
    # Model replied but parsing yielded nothing; try heuristic fallback
    print("⚠️ Controller returned no actions; using heuristic.")
    return _heuristic_actions(user_text, allowed_commands)


def _postprocess_actions(user_text: str, actions: List[str], allowed_commands: List[str]) -> List[str]:
    t = (user_text or "").strip().lower()
    if not t:
        return actions
    t_norm = re.sub(r"\bui\s*contorl\b|\bui\s*cntrol\b|\bui\s*cntorl\b", "ui control", t)
    t_norm = re.sub(r"\buicontorl\b|\buicntrol\b", "uicontrol", t_norm)
    wants_arm = bool(re.search(r"\b(arm|activate|enable)\b.*\b(ui\s*control|uicontrol)\b", t_norm))
    if wants_arm:
        return ["/uicontrol arm"]
    # Prefer installai for generic install intents
    if "/installai" in {c.split()[0] for c in allowed_commands if c.strip()}:
        if re.match(r"^install\s+.+", t_norm) and "plugin" not in t_norm and "plugins" not in t_norm:
            launch_pref = _launch_pref_from_text(user_text)
            flag = ""
            if launch_pref is True:
                flag = "--launch "
            elif launch_pref is False:
                flag = "--no-launch "
            return [f"/installai {flag}{user_text.strip()}".strip()]
    launch_pref = _launch_pref_from_text(user_text)
    if launch_pref is not None:
        updated: List[str] = []
        for a in actions:
            if a.strip().startswith("/installai") and "--launch" not in a and "--no-launch" not in a:
                flag = "--launch" if launch_pref else "--no-launch"
                updated.append(a.replace("/installai", f"/installai {flag}", 1))
            else:
                updated.append(a)
        actions = updated
    # Drop unsolicited arm requests
    actions = [a for a in actions if a.strip() != "/uicontrol arm"]
    if ("plugin" in t or "plugins" in t) and re.search(r"\babout\b|\bdescribe\b|\binfo\b|\binformation\b", t):
        out: List[str] = []
        for a in actions:
            if a.strip().startswith("/plugins list"):
                out.append("/plugins list --about")
            else:
                out.append(a)
        actions = out
    mabout = re.search(r"\babout\s+([A-Za-z0-9_-]+)\s+plugin\b", t)
    if mabout:
        name = mabout.group(1)
        actions = [a for a in actions if not a.strip().startswith("/about")]
        actions.insert(0, f"/about {name}")
    if "starkygui" not in t and "install" not in t:
        actions = [a for a in actions if a.strip() != "/starkygui install"]
    if re.search(r"\b(open|launch|start)\b", t):
        mapp = re.search(r"\b(?:open|launch|start)\s+(?:up\s+)?(.+)$", t)
        if mapp:
            name = mapp.group(1).strip()
            if name and not any(a.strip().startswith("/openapp") for a in actions):
                actions.insert(0, f"/openapp {name}")
    # Normalize vague browser app name
    actions = [a.replace("/openapp browser", "/openapp firefox") for a in actions]
    # Drop placeholder UI actions or actions requiring coordinates when not provided
    def _has_two_ints(s: str) -> bool:
        nums = re.findall(r"[-+]?\d+", s)
        return len(nums) >= 2
    filtered: List[str] = []
    for a in actions:
        low = a.lower().strip()
        if re.search(r"\b(x1|y1|x2|y2|x|y|text)\b", a):
            if "uicontrol" in low and not low.startswith("/uicontrol click-text"):
                continue
        if low.startswith("/uicontrol safe-click") and not _has_two_ints(user_text):
            continue
        if low.startswith("/uicontrol move") and not _has_two_ints(user_text):
            continue
        if low.startswith("/uicontrol drag") and not _has_two_ints(user_text):
            continue
        filtered.append(a)
    actions = filtered
    # Auto-arm UI control if allowed and needed
    try:
        cfg = get_config()
        auto_arm = bool(getattr(cfg.security, "auto_arm_ui_control", False))
        allow_ui = bool(getattr(cfg.security, "allow_ui_control", False))
    except Exception:
        auto_arm = False
        allow_ui = False
    needs_arm = any(
        a.strip().startswith(("/uicontrol click", "/uicontrol click-text", "/uicontrol safe-click",
                              "/uicontrol move", "/uicontrol drag", "/uicontrol type",
                              "/uicontrol hotkey", "/uicontrol scroll", "/uicontrol macro paste",
                              "/uicontrol macro click-center"))
        for a in actions
    )
    if needs_arm and allow_ui and auto_arm:
        actions.insert(0, "/uicontrol arm --force")
    # Ensure explicit uicontrol requests include uicontrol steps when available
    wants_ui = bool(re.search(r"\b(ui\s*control|uicontrol|ui\s*controller)\b", t_norm))
    allowed_prefixes = {c.split()[0] for c in allowed_commands if c.strip()}
    has_sparrow = "/sparrow" in allowed_prefixes
    has_uicontrol = any(a.strip().startswith("/uicontrol") for a in actions)
    if wants_ui and not has_uicontrol:
        if "/uicontrol" not in allowed_prefixes:
            actions.insert(0, "/plugins enable uicontrol")
            actions.insert(0, "/plugins install uicontrol")
            return actions
        # Add minimal safe UI steps (no placeholders)
        actions = [
            a
            for a in actions
            if not a.strip().startswith("/uicontrol")
        ]
        actions.extend(
            [
                "/uicontrol shot --json",
                "/uicontrol ocr --json",
            ]
        )
    return actions


def _heuristic_actions(user_text: str, allowed_commands: List[str]) -> List[str]:
    """Very small local translator for common control intents.
    Supports dnd on/off and brightness set/change with basic splitting.
    """
    t = (user_text or "").strip()
    if not t:
        return []
    # Normalize chatter and typos
    def norm(s: str) -> str:
        s2 = re.sub(r"^(hey|hi|hello|yo|hiya)[,!\s]+", "", s, flags=re.I).strip()
        s2 = re.sub(r"^(please|pls|plz)\s+", "", s2, flags=re.I)
        s2 = re.sub(r"^(can you|could you|would you|will you|may you|can u|could u|would u|i want you to|i'd like you to|i want to|i need you to)\s+", "", s2, flags=re.I)
        s2 = re.sub(r"\bplease\b|\bthanks?\b|\bthank you\b", "", s2, flags=re.I)
        s2 = re.sub(r"\bpere?cent\b|\bprecent\b", "percent", s2, flags=re.I)
        s2 = re.sub(r"\bbrigthness\b|\bbrightnes\b|\bbrughtness\b", "brightness", s2, flags=re.I)
        s2 = re.sub(r"\btunr\b", "turn", s2, flags=re.I)
        s2 = re.sub(r"\bdistub+\b", "disturb", s2, flags=re.I)
        s2 = re.sub(r"\bblueo?to?oth\b", "bluetooth", s2, flags=re.I)
        s2 = re.sub(r"\bthne\b|\bhtne\b|\bhten\b|\btehn\b", "then", s2, flags=re.I)
        s2 = re.sub(r"afte\s*rthat|\bafterthat\b", "after that", s2, flags=re.I)
        s2 = re.sub(r"\bt\b", "to", s2, flags=re.I)
        s2 = re.sub(r"\s+", " ", s2).strip()
        return s2
    t = norm(t)
    allowed_prefixes = {c.split()[0] for c in allowed_commands if c.strip()}
    has_sparrow = "/sparrow" in allowed_prefixes
    # Split on delimiters and then-phrases
    parts: list[str] = re.split(r"\s*(?:;|&&|\band then\b|\bthen\b|\bafter that\b)\s*", t, flags=re.I)
    out: list[str] = []
    for p in parts:
        low = p.strip().lower()
        if not low:
            continue
        launch_pref = _launch_pref_from_text(p)
        launch_flag = ""
        if launch_pref is True:
            launch_flag = "--launch "
        elif launch_pref is False:
            launch_flag = "--no-launch "
        if "/appgen" in allowed_prefixes or has_sparrow:
            if re.search(r"\b(app\s*gen|appgen)\b", low):
                if has_sparrow:
                    out.append(f"/sparrow appgen {p.strip()}".strip())
                else:
                    out.append(f"/appgen {p.strip()}".strip())
                continue
            m_app = re.search(r"\b(make|build|create|generate|design)\b\s+(?:an?\s+)?app\b\s*(.*)$", p, flags=re.I)
            if m_app:
                tail = (m_app.group(2) or "").strip()
                prompt = tail or p.strip()
                if has_sparrow:
                    out.append(f"/sparrow appgen {prompt}".strip())
                else:
                    out.append(f"/appgen {prompt}".strip())
                continue
        if "/web" in allowed_prefixes or has_sparrow:
            if re.search(r"\b(search|search for|look up|lookup|find|google|bing)\b", low):
                m_web = re.search(r"\b(?:search for|search|look up|lookup|find|google|bing)\b\s*(.*)$", p, flags=re.I)
                query = (m_web.group(1) or "").strip() if m_web else ""
                query = query or p.strip()
                if not re.search(r"\b(system|cpu|memory|disk|wifi|bluetooth|brightness|dnd)\b", low):
                    if has_sparrow:
                        out.append(f"/sparrow web {query}".strip())
                    else:
                        out.append(f"/web {query}".strip())
                    continue
            if re.match(r"^(who|what|when|where|why|how)\b", low):
                if not re.search(r"\b(system|cpu|memory|disk|wifi|bluetooth|brightness|dnd)\b", low):
                    if has_sparrow:
                        out.append(f"/sparrow web {p.strip()}".strip())
                    else:
                        out.append(f"/web {p.strip()}".strip())
                    continue
        if "/installai" in allowed_prefixes and "plugin" not in low and "plugins" not in low:
            m = re.match(r"^(?:use\s+)?install\s*ai\s+(?:to\s+)?(?:install\s+)?(.+)$", p.strip(), flags=re.I)
            if m:
                tail = (m.group(1) or "").strip()
                if tail:
                    prompt = tail if tail.lower().startswith("install ") else f"install {tail}"
                    out.append(f"/installai {launch_flag}{prompt}".strip())
                    continue
        if "/installai" in allowed_prefixes and low.startswith("install ") and "plugin" not in low and "plugins" not in low:
            out.append(f"/installai {launch_flag}{p.strip()}".strip())
            continue
        has_ui = any(k in low for k in ("ui control", "uicontrol", "ui controller"))
        has_browser = any(k in low for k in ("browser", "firefox", "chrome", "chromium"))
        # Browser UI tasks: open browser, then use UI control to inspect screen
        if (has_browser or has_ui) and any(
            k in low for k in ("download", "save", "find", "search", "picture", "pic", "image", "photo")
        ):
            if "/openapp" in allowed_prefixes:
                if "chrome" in low:
                    out.append("/openapp chrome")
                elif "chromium" in low:
                    out.append("/openapp chromium")
                else:
                    out.append("/openapp firefox")
            if "/web" in allowed_prefixes:
                q = ""
                m = re.search(r"(?:find|search for|look for|download)\s+(.+)$", low)
                if m:
                    q = m.group(1).strip()
                elif "cat" in low or "kitten" in low:
                    q = "cute cat picture"
                if q:
                    out.append(f"/web {q}")
            if "/uicontrol" in allowed_prefixes:
                if "/uicontrol macro focus-browser" in allowed_commands:
                    out.append("/uicontrol macro focus-browser")
                if "/uicontrol shot [--monitor N] [--region x y w h] [--path PATH] [--json]" in allowed_commands:
                    out.append("/uicontrol shot --json")
                if "/uicontrol ocr [--monitor N] [--region x y w h] [--json]" in allowed_commands:
                    out.append("/uicontrol ocr --json")
                if "image" in low or "photo" in low or "picture" in low:
                    out.append("/uicontrol click-text Images")
                if "download" in low or "save" in low:
                    out.append("/uicontrol click-text Download")
            continue
        if (has_browser or has_ui) and any(k in low for k in ("gmail", "email", "mail")):
            if "/openapp" in allowed_prefixes:
                out.append("/openapp firefox")
            if "/web" in allowed_prefixes:
                out.append("/web https://mail.google.com/")
            if "/uicontrol" in allowed_prefixes:
                if "/uicontrol macro focus-browser" in allowed_commands:
                    out.append("/uicontrol macro focus-browser")
                if "/uicontrol shot [--monitor N] [--region x y w h] [--path PATH] [--json]" in allowed_commands:
                    out.append("/uicontrol shot --json")
                if "/uicontrol ocr [--monitor N] [--region x y w h] [--json]" in allowed_commands:
                    out.append("/uicontrol ocr --json")
            continue
        # Plugins list
        if re.search(r"\bplugins?\b", low) and re.search(r"\b(list|show|installed)\b", low):
            out.append("/plugins list")
        if re.search(r"\bplugins?\b", low) and re.search(r"\b(about|describe|info|information|what do)\b", low):
            out.append("/plugins list --about")
        mabout = re.search(r"\babout\s+([A-Za-z0-9_-]+)\s+plugin\b", low)
        if mabout:
            out.append(f"/about {mabout.group(1)}")
        # DND
        if re.search(r"\b(do not disturb|dnd)\b", low):
            if re.search(r"\b(on|enable|start|turn on)\b", low):
                out.append("/dnd on")
            if re.search(r"\b(off|disable|stop|turn off)\b", low):
                out.append("/dnd off")
        # Bluetooth
        if re.search(r"\bbluetooth\b", low):
            if re.search(r"\b(off|disable|stop|turn off)\b", low):
                out.append("/bluetooth off")
            elif re.search(r"\b(on|enable|start|turn on)\b", low):
                out.append("/bluetooth on")
        # Brightness set/change
        m = re.search(r"brightness\s+(?:to\s+)?(\d{1,3})\s*(?:%|percent)?", low)
        if m:
            val = max(1, min(100, int(m.group(1))))
            out.append(f"/brightness {val}")
            continue
        m = re.search(r"\b(?:set|adjust|turn)\s+(?:the\s+|my\s+)?brightness\s+(?:to\s+)?(\d{1,3})\s*(?:%|percent)?", low)
        if m:
            val = max(1, min(100, int(m.group(1))))
            out.append(f"/brightness {val}")
            continue
        # Simple words
        if low == "dnd on":
            out.append("/dnd on"); continue
        if low == "dnd off":
            out.append("/dnd off"); continue
        # Missing dependencies
        if re.search(r"\b(missing|deps|dependencies)\b", low) and re.search(r"\b(install|setup|fix|resolve|add)\b", low):
            out.append("/tools install-missing")
    # Filter to allowed
    allowed_prefixes = {c.split()[0] for c in allowed_commands if c.strip().startswith('/')}
    filtered = [a for a in out if a.strip() and a.strip().split()[0] in allowed_prefixes]
    return filtered[:5]
