StarkyPlugins

Purpose
- Provide a modular plugin system for StarkyGUI, separate from AI Orchestrator plugins.
- Plugins add Starky panels, UI widgets, and optional UI-only workflows.
- StarkyPlugins must remain safe-by-default and not block the core UI.
- StarkyPlugins should mirror classic plugin intent but stay Starky-native (panel-first).

Directory layout
- `starkygui_plugins/index.json` lists available Starky plugins.
- Each plugin lives under `starkygui_plugins/<plugin_id>/`.

Quick start
1) Create a folder under `starkygui_plugins/` with a unique id.
2) Add `plugin.json` + optional `plugin.js` + optional `plugin.css`.
3) Register it in `starkygui_plugins/index.json`.
4) Relaunch StarkyGUI or use the Plugins panel → Reload.

Index format (`starkygui_plugins/index.json`)
- `plugins`: list of plugin entries.
- Each entry:
  - `id`: unique plugin id (string)
  - `name`: display name (string)
  - `path`: relative folder path under `starkygui_plugins/`

Example index
```
{
  "plugins": [
    { "id": "sample_clock", "name": "Sample Clock", "path": "sample_clock" }
  ]
}
```

Plugin manifest schema (`plugin.json`)
- `id` (string, required): unique plugin id.
- `name` (string, required): display name.
- `version` (string, required): semver.
- `description` (string, optional): short summary.
- `entry` (string, optional): JS entry file to load, relative to plugin folder.
- `style` (string, optional): CSS file to load, relative to plugin folder.
- `panels` (array, optional): list of panel ids added by the plugin.
- `permissions` (array, optional): declared permissions (UI-only for now).

Recommended permissions
- `ui`: panel-level UI control or screen interaction.
- `web`: access to Starky browser panel.
- `run`: run prompts via Starky bridge (TaskBroker/Sparrow).
- `system`: system info/status panels.
- `install`: installers or dependency setup.
- `filesystem`: file/system backup, file browsing.
- `email`: email setup/inbox panels.
- `calendar`: calendar setup/today panels.

Example plugin.json
```
{
  "id": "sample_clock",
  "name": "Sample Clock",
  "version": "0.1.0",
  "description": "Adds a simple clock panel to StarkyGUI.",
  "entry": "plugin.js",
  "style": "plugin.css",
  "panels": ["clock"],
  "permissions": ["ui"]
}
```

Plugin API (in the browser)
- `window.Starky.registerPlugin({ id, name, onLoad })`
- `window.Starky.addPanel(title, domNode)`
- `window.Starky.resetPlugins()`
- `window.Starky.runPrompt(prompt, options)` runs a Starky task through the bridge.
- `window.Starky.openBrowser(url)` opens or reuses the Starky browser panel.
- `window.Starky.openApps()` opens the Starky app library panel.

Loading
- StarkyGUI loads `starkygui_plugins/index.json` at startup.
- For each plugin, it loads `plugin.json`, then injects CSS and JS.
- A “Reload” button is available in the Plugins panel.

Notes
- StarkyPlugins are UI-only at this stage. They do not execute OS commands.
- Permissions are declared but not enforced yet (kept minimal to avoid prompt fatigue).

Classic plugin parity guidance (what to mirror)
- `appgen` → `starky_appgen`: run `/appgen` with Starky target, open app in panel, record app in Starky library.
- `uicontrol` → `starky_uicontrol`: use panel-level UI actions first, host fallback only if needed.
- `installai` → `starky_install`: run `/installai` through Starky bridge with clear approvals.
- `email_calendar` → `starky_email_calendar`: wrap `/email` + `/calendar` flows.
- `tools` → `starky_tools`: list/scan/setup capabilities.
- `system` → `starky_system`: system info and quick toggles (DND, bluetooth, etc.).
- `backup` → `starky_backup`: run `/backup` + scheduler installs.
- `dashboard` → `starky_dashboard`: open dashboard UI via Starky.

Best practices
- Prefer `window.Starky.runPrompt(...)` over direct DOM hacks.
- Keep panels lightweight; avoid long-running blocking logic.
- Store UI state in localStorage if needed (e.g., last app opened).
- Avoid direct network calls; use Starky browser panel for web access.
