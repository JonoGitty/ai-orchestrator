StarkyGUI — VS Code Extension for AI Orchestrator

    *
   * *
  *   *
   \|/
   /|\

Overview
- Mission-control UI (cinematic HUD vibe) desktop app (PySide6)
- Controls and observes the existing orchestrator without removing any functionality
- Safe by default: every OS action can be approval-gated and logged

Install / launch
Option A — One-shot from Orchestrator CLI
1) Run orchestrator interactive and type: /starkygui
  - Launches the StarkyGUI web shell (QtWebEngine) and auto-starts the local bridge.
  - Legacy desktop UI: /starkygui desktop
  - Install deps: /starkygui install

Option B — Python module
1) pip install PySide6 PySide6-QtWebEngine (if not already)
2) python -m starkygui_app.web_main
3) Legacy desktop: python -m starkygui_app.main

Dependencies
- Required: PySide6, PySide6-QtWebEngine, PySide6-QtMultimedia

Optional VS Code extension (dev)
- /starkygui vs will build and open the VS Code extension dashboard for development.

How it works
- The desktop app spawns a lightweight local bridge server (Python, stdlib http.server)
- The bridge starts orchestrator runs and streams events
- utils/runner.py supports an HTTP approval hook when env vars are present:
  - ORCHESTRATOR_APPROVAL_URL=http://127.0.0.1:<port>
  - ORCHESTRATOR_TOKEN=<random>
- The desktop app displays approval modals and responds to the bridge, which unblocks the orchestrator

Further reading
- See `docs/STARKYGUI_PLAN.md` for the UI plan, motion ideas, and phased implementation.

Core capabilities
- New Mission prompt box — starts a new run
- Live pipeline — plan/generate/install/run/tests/finalize
- Logs and console stream — stdout/stderr and stage messages
- Approval modal — allow once/session/always with persistence
- Export Run Report — saves runs/<run_id>/report.md

Simulated run (for quick UI testing)
- Command Palette: StarkyGUI: Open Dashboard
- In the developer console, the bridge exposes POST /v1/simulate_run
- Use curl from your terminal if desired:
  curl -H "Authorization: Bearer <token from Output>" -X POST http://127.0.0.1:<port>/v1/simulate_run

Security & secrets
- Never commit API keys. Move any keys to environment variables or system keyring.
- The bridge token is random per session and only binds to 127.0.0.1.

Event schema
- JSON object per event:
  { timestamp, run_id, stage, message, level, data, command?, cwd?, exit_code? }
- Approval requests appear as events of type: "approval_request" with id, cmd_str, cwd, risk.

Notes
- The UI is intentionally minimal but extensible. Theme and layout can be evolved.
- Fedora compatibility: uses Python stdlib server and avoids hard OS dependencies.

Docs plan
