# StarkyGUI UI Grid Controls (for AI usage)

Overview
- The Workbench exposes a grid overlay for deterministic UI control.
- The grid scales with the Workbench size and can be zoomed into any cell.
- Intended for AI-driven workflows: capture, reason, click, type.

Default behavior
- Auto grid density based on target cell size (default 80px).
- Grid labels are A1..Z1 style, left-to-right, top-to-bottom.
- Clicks work across panels, apps, and the Workbench browser.

JavaScript API (window.Starky.uiGrid)
- `enable()` — show the grid overlay.
- `disable()` — hide the grid overlay.
- `toggle()` — toggle the grid overlay.
- `set(cols, rows)` — manual grid size; disables auto mode.
- `density(px)` — set target cell size in px (auto mode).
- `zoom(cell, cols, rows)` — zoom into a single cell and subdivide it.
- `zoomOff()` — exit zoom mode.
- `click(cell, subX, subY)` — click inside a grid cell.
- `clickAt(x, y)` — click at absolute screen coords (px).
- `capture()` — capture screenshot with grid metadata.

Grid click examples
- `window.Starky.uiGrid.click('B3', 0.5, 0.5)` — click the center of B3.
- `window.Starky.uiGrid.click('D2', 0.1, 0.9)` — bottom-left of D2.

Zoom workflow example (two-step precision)
1) `window.Starky.uiGrid.zoom('C4', 6, 6)` — zoom into C4.
2) `window.Starky.uiGrid.click('B2', 0.5, 0.5)` — click inside zoomed grid.
3) `window.Starky.uiGrid.zoomOff()` — return to full grid.

Sparrow commands (Workbench)
- `/sparrow ui grid on` or `/sparrow ui grid off`
- `/sparrow ui grid set 20x12`
- `/sparrow ui grid density 80`
- `/sparrow ui grid zoom C4 6x6`
- `/sparrow ui grid unzoom`
- `/sparrow ui click-grid B2 0.5 0.5`
- `/sparrow ui click-at 0.42 0.33`

Workbench commands (via STARKY_UI_ACTION)
- `/uicontrol grid on`
- `/uicontrol grid off`
- `/uicontrol grid set 16x10`
- `/uicontrol grid density 80`
- `/uicontrol grid zoom B3 6x6`
- `/uicontrol grid unzoom`
- `/uicontrol click-grid B3 0.5 0.5`
- `/uicontrol click-at 0.42 0.36` (relative to Workbench)

Notes
- Clicks are routed in order: Workbench browser, app iframes, Workbench DOM.
- Cross-origin app iframes cannot be introspected, but click coordinates still work.
