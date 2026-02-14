# AI Orchestrate / Starky — My Journey So Far

## Why I Started

About a year ago I got interested in how far AI could go in actually controlling and assisting with real computer workflows.

My very first idea was honestly quite naive:
I thought all I needed to do was give an AI access to the terminal, let it run system commands, and it could control my computer.

Looking back, that was simplistic and unsafe, but it was a starting point. I had a lot to learn, and this project became my way of learning by building rather than just reading.

A pattern I've noticed about myself is:
every time I hit a problem, I try to build a technical solution to it.
That mindset is what created most of what exists in this repo.

## Early Evolution — From Control to Creation

As models improved, especially when newer GPT versions came out, the project started turning into something else.

It became a surprisingly decent app builder.

From simple prompts like "make me an app to do X," it could generate small but functional applications with dependencies and launch commands ready to go.

One of my favourite examples was a simple bicycle rental logging system.
Nothing revolutionary, but it spun up quickly and worked. It taught me a lot about:

- Dependencies
- Packaging
- Practical automation
- What AI can and cannot reliably generate

## Operating System Journey

This project has lived across multiple operating systems.

It:

- Started on Linux
- Then moved to Windows
- Now mainly runs on macOS
- Still works across all three

That journey forced me to think about OS-agnostic design rather than building for just one environment. A lot of decisions in Starky / AI Orchestrate come from this cross-platform experience.

## Starky — The Workbench Idea

I then moved toward building a graphical "workbench" environment called Starky.

The idea was:

- A web-based desktop-like environment
- A place where apps could run inside a controlled shell
- A grid system where UI automation could be structured
- A controller layer that could trigger actions safely

I never fully finished the UI automation side.
Around that time tools like OpenClaw appeared and pushed the space forward quickly.

That was an important lesson:
Sometimes the ecosystem moves faster than your idea, and you shouldn't cling to a direction just because you started it.

## Deterministic Commands & Safety

After seeing the risks of open-ended AI control, I shifted focus toward deterministic commands.

The thinking became:

- Controlled actions
- Predictable behavior
- Safer execution layers
- Less "rogue autonomy"

This is where the safety and audit mindset really started forming.

## Auditability — The Core Insight

One of the biggest lessons from this journey is that auditability matters.

I built an audit tracker where:

- Every command is logged
- Actions are traceable
- You can see who did what and when
- AI actions are recorded, not just human ones

I connected this with tools like OpenClaw and Claude Code so that even AI-driven actions could be logged.

This aligns strongly with what's now being discussed around Responsible AI and regulation.
It's one of the few areas where I feel the work here is genuinely forward-looking.

## Working with Multiple LLMs

I've never wanted this project tied to one model.

I've used combinations of:

- GPT models
- Claude Code (Opus)
- Codex-style systems

Often I use one model to review another's output.
This has been useful for catching mistakes and thinking about security and reliability.

It also taught me that:
no single model is enough on its own.

The ecosystem matters more than the individual model.

## Realising the Limits

At one point this repo grew to nearly two million lines of code and documentation combined.

That was a wake-up call.

It had become:

- Over-convoluted
- Over-complicated
- Doing many things okay, but nothing exceptionally

So I stripped it down and rethought what actually mattered.

Complexity doesn't equal value.

## Cross-Learning from Other Projects

Alongside this, I've been running a small board game project with friends.

Interestingly, the audit and logging ideas carried over:

- Meeting recordings
- Transcriptions
- Decision logs
- Tracking how ideas evolve

It showed me these concepts apply beyond pure AI tooling.

## Where I Am Now

Right now, I know a few things clearly:

- I can build.
- I can prototype.
- I can connect ideas and tools together.

What I'm still figuring out is:

- What is commercially useful
