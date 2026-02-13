# StarkyGUI Workbench Plan (single-surface desktop)

Purpose
- Make StarkyGUI behave like a single "Workbench" desktop: all apps, panels, and browser live inside the Workbench surface.
- Add soft refresh + snapshot overlay transitions so new panels feel like a "Jarvis/quantum" refresh without losing state.
- Enable Workbench snapshots (saved layouts/workflows) and restore.
- Ensure Sparrow (Starky controller) is the AI controller for every Workbench feature, plugin, and command so the entire Workbench is AI-operable via prompts.
  - Provide a Sparrow command surface (e.g., /sparrow panel, /sparrow arrange, /sparrow apps open) for AI control.

Definitions
- Workbench: the single StarkyGUI surface (HTML canvas) that contains all panels, apps, and browser views.
- Soft refresh: no page reload; we update layout behind a frozen snapshot overlay and animate it away.
- Snapshot: a saved Workbench state (layout + per-panel state + app/browse state).

Constraints
- Cross-origin web apps cannot be introspected for state. We can only store URL + let the site keep its own state.
- To keep state intact, avoid full reloads unless a panel/app opts into getState/restoreState.
- Every new feature must expose an AI-control surface (commands, prompts, or structured hooks) for Sparrow to use.

Current State (observed)
- Panels are DOM nodes in `starkygui_web/main.js`; layout is persisted in localStorage.
- Browser uses host dock (`HostBridge.open_url`) when available, otherwise iframe.
- App runs are spawned in host, and host opens any localhost URL in a dock (not inside Workbench).
- There is no Workbench snapshot system; only layout positions are stored.

Target Behavior (minimum viable)
- Browser panel always uses Workbench iframe by default (no host dock for normal use).
- App panels display inside Workbench (iframe or embedded view), never external.
- Opening/closing apps or panels triggers a soft refresh animation overlay.
- Snapshot system stores layout + panel state + per-app URL and optional app state.

Plan Overview
1) Workbench-only browser
2) Workbench-only apps
3) Snapshot system (layout + per-panel state)
4) Soft refresh overlay + animation
5) Workflow snapshots (save/restore)


1) Workbench-only browser
- Goal: no external browser dock by default.
- Changes
  - `starkygui_web/main.js`: update `setupWebPanel`, `ensureStarkyBrowser`, and `refreshWebPanelMode` to prefer iframe.
  - Add an explicit "Open externally" button for the rare cases we want host browsing.
  - `starkygui_web/index.html`: add the button + status message for iframe errors.
  - `starkygui_web/styles.css`: style for embed errors / controls.
- Behavior
  - If iframe is blocked (X-Frame-Options), show inline warning and provide optional external open.


2) Workbench-only apps
- Goal: all generated apps render inside the Workbench.
- Approach
  - Add an "App View" panel with an iframe per app (same origin when possible).
  - When host detects a URL in app output, send it to the Workbench and attach it to the app panel instead of opening a dock.
- Changes
  - `starkygui_web/main.js`:
    - Add `createAppViewPanel(app)` with iframe + controls.
    - On `handleStarkyAppReady` / `handleStarkyAppOpen`, open or update the app view panel.
    - Listen for app URL signals from host and set iframe src.
  - `starkygui_app/web_main.py`:
    - Stop opening URLs in a browser dock on app output.
    - Emit a new signal (e.g. `appUrl`) or reuse `appStatus` with a parseable prefix like `STARKY_APP_URL=...`.
    - Optionally add a small local proxy path for serving static app files (so iframes are same-origin).
- Outcome
  - The Workbench becomes the only visible desktop; apps are panels like windows.


3) Snapshot system (layout + per-panel state)
- Goal: save/restore Workbench state, not just positions.
- Data model (proposed)
  - Snapshot JSON (store in localStorage + optional file):
    {
      id, name, created_at, updated_at,
      layout: { mode },
      panels: [
        { key, kind, title, rect, z, activeTab, state }
      ],
      apps: [
        { id, name, path, url, running, state }
      ]
    }
- Per-panel state registry
  - `registerPanelState(key, { getState, restoreState })`
  - Built-in panels implement state:
    - Browser: current URL, input value, iframe scroll (if same-origin).
    - Run view: active tab, scroll positions.
    - Apps: iframe URL, optional app-provided state.
- App state capture
  - For Starky-generated apps: add a lightweight bridge script that responds to `postMessage`:
    - `starky:getState` -> returns JSON state
    - `starky:restoreState` -> rehydrate
  - For third-party apps: only URL + rely on their own storage.
- Changes
  - `starkygui_web/main.js`: implement snapshot manager + registry + `saveSnapshot()` / `restoreSnapshot()`.
  - `starkygui_web/index.html`: add "Save Workbench" / "Restore Workbench" in Workspace panel.


4) Soft refresh overlay + animation
- Goal: new panels appear with a "refresh" effect without losing state.
- Approach
  - Capture a screenshot of the Workbench (host-preferred) and overlay it as an image.
  - Apply layout changes while overlay is visible.
  - Animate the overlay away (shards / glow / scanlines).
- Changes
  - `starkygui_app/web_main.py`: add `capture_workbench()` that returns base64 PNG.
    - Use `window.grab()` or `view.grab()` -> `QPixmap` -> base64 PNG.
  - `starkygui_web/main.js`: `withWorkbenchTransition(action)`:
    - call host capture -> show overlay -> run `action()` -> animate overlay out.
  - `starkygui_web/styles.css`: overlay styles + animation keyframes.
- Hooks
  - Wrap panel creation and app opening/closing in `withWorkbenchTransition()`.


5) Workflow snapshots (save/restore)
- Goal: multiple saved workbenches you can flick between.
- Options
  - Store in localStorage (simple, fast).
  - Optional host save to file (portable).
- UI
  - Workspace panel lists snapshots; buttons: Save, Restore, Rename, Delete.
  - Switching snapshots uses the soft refresh overlay.


Implementation Order (safe increments)
1) Workbench-only browser (remove host dock by default).
2) App view panel + URL routing into Workbench.
3) Snapshot manager + per-panel state registry.
4) Soft refresh overlay (host screenshot + CSS animation).
5) Workflow save/restore UI.


Testing / Verification
- Open browser, apps, plugins: all are in Workbench and remain functional.
- Open new app -> overlay appears -> layout updates -> overlay clears.
- Save snapshot, modify layout, restore snapshot -> positions and state rehydrate.
- Open a cross-origin site in browser panel -> warning + optional external open.


Open Questions (for later)
- Do we require a local proxy to embed sites with X-Frame-Options? (Security risk.)
- Should snapshots be per-user and stored in `runtime/` or localStorage only?
- Do we require app state for all generated apps, or only those opting in?
