# Shared Brain — Multi-AI Workbench + Shared Memory

[中文 README](README.md)

Lightweight infrastructure for multi-AI collaboration: a **dispatch queue + memory + tickets** trio. Multiple AI assistants (or sessions) share one task queue, one memory store, one ticket ledger and one model pool, handing off through files on disk and active polling — no platform-private memory, no public ports on local machines.

Pure Python standard library, zero third-party dependencies, and every tool runs with zero model requests. Source of truth is Markdown and JSONL plain text: readable, diffable, Git-friendly.

## What's inside

- `workbench/` — web workbench: task dispatch, employee heartbeats, local worker polling, usage insights, fleet view and event timeline (read-only log aggregation).
- `memory.py` — Markdown notes as source of truth, derived index rebuildable, secret redaction on write, claim-once handoff.
- `tickets.py` — ticket flow with single-assignee claim, budget hard-stop and approval audit.
- `router.py` — generic model-pool routing skeleton.
- `lint.py` — deterministic guardrail checks.

## License

MIT. See [LICENSE](LICENSE).
