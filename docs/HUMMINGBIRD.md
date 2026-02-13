AI Orchestrator — Hummingbird (CLI) + Sparrow (Starky) Controller Plan

 █████╗ ██╗
██╔══██╗██║
███████║██║
██╔══██║██║
██║  ██║██║
╚═╝  ╚═╝╚═╝

 ██████╗ ██████╗  ██████╗ ██╗  ██╗ ███████╗ ███████╗████████╗██████╗  █████╗ ████████╗███████╗
██╔═══██╗██╔══██╗██╔════╝ ██║  ██║ ██╔════╝ ██╔════╝╚══██╔══╝██╔══██╗██╔══██╗╚══██╔══╝██╔════╝
██║   ██║██████╔╝██║      ███████║ █████╗   ███████╗   ██║   ██████╔╝███████║   ██║   █████╗  
██║   ██║██╔══██╗██║      ██╔══██║ ██╔══╝   ╚════██║   ██║   ██╔══██╗██╔══██║   ██║   ██╔══╝  
╚██████╔╝██║  ██║╚██████╗ ██║  ██║ ███████╗ ███████║   ██║   ██║  ██║██║  ██║   ██║   ███████╗
 ╚═════╝ ╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═╝ ╚══════╝ ╚══════╝   ╚═╝   ╚═╝  ╚═╝╚═╝  ╚═╝   ╚═╝   ╚══════╝

Hummingbird — the conversational controller for AI Orchestrator

   __/\__
  (  o o )
  /  --  \
   \/\/\//

Purpose
Hummingbird is the human-facing controller for AI Orchestrator (CLI). Sparrow is the StarkyGUI controller.
natural conversation, quick responses, and background task execution while
delegating work to the core Task Broker and plugins. It is the primary user
experience and can eventually add voice input/output.

Design principles
- Modular: Hummingbird does not replace core. It orchestrates core.
- Fast: instant responses for simple tasks; deep planning for complex tasks.
- Adaptive: adjusts to user skill level (novice, intermediate, advanced).
- Trustworthy: visible confirmations for risky actions, clear status updates.
- Plugin-agnostic: uses capability registry, never assumes a plugin exists.

Core responsibilities
- Interpret natural dialog and convert it into orchestrated tasks.
- Decide when to answer immediately vs. delegate to Task Broker.
- Split complex tasks into steps; ask clarifying questions only when necessary.
- Provide progress and time estimates for background tasks.
- Offer in-context help and suggestions based on available capabilities.

Non-responsibilities (kept in core)
- Direct execution of OS actions (handled by Task Broker + plugins).
- Plugin implementations or direct system integrations.
- Long-lived state storage beyond conversation/session context.

Architecture overview
Hummingbird (new module)
  - Conversational Router
  - Skill Level Adapter
  - Task Intent Planner
  - Background Task Manager
  - Voice I/O (future)
  - Status/Timeline Feed
  - Suggestion Engine

AI Orchestrator core (existing)
  - Task Broker (plans + executes)
  - Capability Registry (live graph)
  - Approval gate (risk actions)
  - Plugin Registry (hot reload)

Plugin layer (existing + future)
  - uicontrol (screen, OCR, clicks, typing)
  - appgen (project creation)
  - installai (software installs)
  - email/calendar connectors
  - StarkyGUI (UI shell)

Key interfaces
1) Hummingbird → Task Broker
   - submit_task(text, auto_run)
   - stream_step_updates
   - request_capabilities_snapshot

2) Hummingbird → Capability Registry
   - list capabilities
   - advise on missing tools
   - adapt replies based on availability

3) Hummingbird → Approval Layer
   - summarize actions that require user confirmation
   - present concise "approve/deny" dialog

Conversation flow (example)
User: "Download 8 cat photos and organize by breed in my cat logger app."
Hummingbird:
1) Detects multi-step task.
2) Checks if appgen is available; if not, suggests enabling.
3) Delegates: Task Broker → appgen → UI control → file ops.
4) Reports: "Creating app… (2–4 minutes)" then "Downloading images…".
5) Confirms or asks if any steps require approvals.

Skill-level adaptation
Novice:
- Short, friendly prompts.
- Minimal jargon.
- Defaults to safe, automated choices.
Intermediate:
- Quick suggestions with confirm options.
- Exposes command equivalents.
Advanced:
- Verbose details, step previews, optional dry-run.

Task types and routing
Instant (answer only):
- "What can you do?"
- "Show recent projects."
Simple (single-step):
- Open app, list files, search web.
Complex (multi-step):
- Build apps, download/organize content, configure accounts.

Background execution
- Tasks can run in the background with status updates.
- Hummingbird estimates timing based on known step durations.
- It reports milestones and final summaries.

Voice roadmap (future)
Phase 1: Text-first with hooks for speech-to-text.
Phase 2: Local or cloud transcription + voice responses.
Phase 3: Hands-free mode with wake-word.

Safety and approvals
- Hummingbird never bypasses approvals.
- Profiles for Sparrow/Hummingbird live in `runtime/ai_profiles.json` and are injected into the fast controller and intent router.
- It explains what will happen before risky actions.
- It can rephrase technical actions into user-friendly summaries.

StarkyGUI integration
- Sparrow acts as the main UI face in Starky (Hummingbird stays in the CLI).
- Starky shows task timeline, approvals, logs, and system state.
- The same Task Broker and Capability Registry power both CLI and GUI.

Implementation plan (staged)
Stage 1: Text-first controller
- New module runtime/hummingbird.py
- Basic conversation router + task delegation
- Capability snapshot support

Stage 2: Smarter dialog and suggestions
- Skill-level adapter
- Better clarifying question strategy
- Summary + ETA for long tasks

Stage 3: Voice + persona
- Add speech-to-text, optional TTS
- Persona settings (tone, verbosity, speed)

Stage 4: Starky-first experience
- Embed Sparrow in StarkyGUI
- Live task streaming, approvals, and multi-modal UI

Open questions
- Which voice stack (local vs. cloud)?
- How much context history should Sparrow keep by default inside Starky?
- Where should persona settings live (config vs. profile)?
