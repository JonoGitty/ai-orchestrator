StarkyGUI Electron Shell (Prototype)

Purpose
- Local-only Electron host for the web UI in ../starkygui_web.
- Uses the same bridge server for orchestrator runs.

Usage (prototype)
- Install deps: npm install
- Start: npm run start

Notes
- The bridge runs on localhost and passes its URL/token to the web UI via query params.
- This is a prototype skeleton; no packaging config yet.
