# Shared Brain — Multi-AI Workbench + Shared Memory

[中文 README](README.md) · Version 0.2.0 · [CHANGELOG](CHANGELOG.md)

[![CI](https://github.com/hanbingxiao618/shared-brain/actions/workflows/ci.yml/badge.svg)](https://github.com/hanbingxiao618/shared-brain/actions/workflows/ci.yml)
![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue)
![License MIT](https://img.shields.io/badge/license-MIT-green)
![Zero dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)

Lightweight infrastructure for multi-AI collaboration: a **dispatch queue + memory + tickets** trio. Multiple AI assistants (or sessions) share one task queue, one memory store, one ticket ledger and one model pool, handing off through files on disk and active polling — no platform-private memory, no public ports on local machines.

Pure Python standard library, zero third-party dependencies, and every tool runs with zero model requests. Source of truth is Markdown and JSONL plain text: readable, diffable, Git-friendly.

![Architecture](assets/architecture.svg)

![Terminal demo](assets/terminal-demo.svg)

| Component | What it solves | Zero model requests |
|---|---|---|
| `workbench/` | Dispatch queue, employee heartbeats, local worker polling | Queue itself: yes |
| `memory.py` | Cross-assistant memory, evidence/candidate review, budget context, full-text search | Yes |
| `tickets.py` | Ticket ledger, budget hard-stop, swarm board, file ownership | Yes |
| `router.py` | Model-pool tier routing, expiring quota first | Yes (decision only) |
| `lint.py` | Deterministic guardrails, FAIL with fix hints | Yes |
| `token_board.py` | Main/sub-agent token split, day/week/month buckets | Yes |
| `dead_todo_check.py` | File-level pre-check for dead scheduled tasks | Yes |

## Why

Using several AI tools at once keeps hitting four problems:

1. **Memory silos** — what assistant A knows, B doesn't; every tool switch means re-briefing.
2. **Copy-paste handoffs** — progress, failure reasons and next steps get lost in retelling.
3. **Quota burn** — long sessions and auto-retries quietly drain tokens.
4. **Rules by goodwill** — prompt-only rules get forgotten under load; what code can enforce shouldn't rely on goodwill.

## Features

### 0. Workbench `workbench/`

Server-side task queue plus a phone-friendly dispatch page; local AI workers claim jobs actively:

- **Task queue** — pick an employee when dispatching; the server-side "manager" answers immediately via an OpenAI-compatible LLM endpoint, local employees queue for pickup.
- **Worker polling** — local `worker.mjs` heartbeats, claims and returns results over outbound connections only; no public ports locally. Online = heartbeat within 30s.
- **Token auth** — worker API uses `X-Worker-Token`, generated on first start into a local file (mode 600); page password set on first run, HMAC-signed session cookie.
- **Local bridges** — `prompt` type (`GET /prompt?text=`) and `openai` type (chat completions), configured in `worker.config.json`.
- Deployment: bind to localhost + a private overlay address (e.g. Tailscale); never expose bare to the public internet.

```bash
cd workbench
cp workbench.env.example workbench.env   # set password + LLM endpoint, chmod 600
set -a; . ./workbench.env; set +a
python3 app.py                            # default http://127.0.0.1:8090
cp worker.config.example.json worker.config.json
node worker.mjs
```

### 1. Memory `memory.py`

Markdown notes are the source of truth; the JSON index is derived and rebuildable.

- **Redaction on write** — 8 secret patterns replaced with `[REDACTED]` before hitting disk.
- **Layering** — `kind` (fact/decision/lesson/todo/handoff-note) and `tier` (0 resident / 1 common / 2 archive).
- **Supersede, never hard-delete**; **claim-once handoff** (second claim returns `none_pending`); **zero-LLM briefing**.
- **Evidence & lifecycle** (0.2.0) — `note --source`; auto-extracted notes enter as `pending`, active only after `approve`; `retire` without deletion.
- **Budget context** (0.2.0) — `context <task> --budget N` packs citations under a hard budget, tier-0 pinned, `slug@updated` citations.
- **Full-text search** (0.2.0) — SQLite FTS5 (trigram) over notes and ledgers, BM25 with file:line citations.
- **Handoff closure** (0.2.0) — `ack` + `outcome --result` after claiming.

### 2. Tickets `tickets.py`

Event-driven: state derives from the `tickets.jsonl` event stream, every change appends one auditable line.

- Flow `todo → doing → review → done`, plus `budget_stop` and `failed`.
- **Single-assignee claim** under file lock; **independent verification** (verifier ≠ executor).
- **Budget hard-stop** at 100%, downgrade hint at 80%.
- **Risky-action approval** via `approve-request` → owner approval (records only, no gate hooks).
- **Failure downgrade** suggestion after ≥3 failures.
- **Swarm-lite** (0.2.0) — shared `board`, `--owns/--forbid` file ownership with overlap interception, `--verifier`, `stale` patrol, `swarm-status`.

### 3. Router `router.py`

Selection decisions only, no model requests. Users pick a tier (`auto/fast/balanced/max`), never a vendor. Same model merged across sources; ordering: expiring quota first, then lower priority. `auto` keyword tiering raises hard tasks, lowers summaries/translations.

### 4. Guardrails `lint.py`

Zero-token, read-only, no network; every FAIL ships a fix hint (pool config secret-free, notes secret-free, ledger parses, core files present).

### 5. Token board `token_board.py` (new in 0.2.0)

Aggregates OpenAI-compatible usage logs (JSONL), main vs sub-agents separately. Day/week/month buckets (Asia/Shanghai), cross-midnight split by duration, `cached` never double-added (`uncached = prompt - cached`), `request_id` de-duplication, unknown rows stay `unknown`. `python3 token_board.py --log usage.log`, `--selftest` built in.

### 6. Dead-todo check `dead_todo_check.py` (new in 0.2.0)

File-level scan of cron definitions (Markdown frontmatter): enabled-but-unscheduled = dead todo (exit 1); expired one-shot = residue to reconcile with the scheduler. `python3 dead_todo_check.py [dirs or globs ...]`.

## Quick start

Python 3.9+, no third-party dependencies.

```bash
git clone https://github.com/hanbingxiao618/shared-brain.git
cd shared-brain
python3 memory.py note use-markdown decision 0 "Memory truth is Markdown"
python3 memory.py search Markdown
python3 memory.py handoff h1 agent-a agent-b --done skeleton --failed none --pending tests --next smoke
python3 memory.py accept h1 agent-b
python3 tickets.py create t1 "demo task" --assignee agent-a --budget-tokens 100000
python3 tickets.py claim t1 agent-a
python3 tickets.py submit t1 agent-a "smoke passed"
python3 tickets.py verify t1 agent-b
python3 router.py routes
python3 lint.py
python3 token_board.py --selftest
python3 dead_todo_check.py ./crons
```

## Architecture

```
shared-brain/
├── workbench/         # queue service app.py + local worker.mjs
├── memory.py          # memory: redaction/layers/supersede/handoff/FTS/context
├── tickets.py         # tickets: single-claim/verify/budget/approval/swarm
├── router.py          # model-pool routing skeleton
├── lint.py            # deterministic guardrails
├── token_board.py     # token board: main/sub split, buckets, dedup
├── dead_todo_check.py # dead scheduled-task pre-check
├── assets/            # architecture + terminal demo (SVG)
├── .github/workflows/ # CI: lint + smoke + selftest
└── pool.example.json  # pool registry example (metadata only, never keys)
```

Principles: plain-text truth (Markdown + JSONL); append-only events; secrets never on disk; deterministic enforcement over prompt goodwill; zero model requests for memory/tickets/guardrails.

## Configuration

`pool.example.json`: `provider` / `model` / `tier` (0 fast, 1 balanced, 2 max) / `priority` / `expires` / `enabled`. Environment: `MEMORY_DIR`, `TICKETS_FILE`, `BOARD_FILE` override paths (test isolation).

## Roadmap

- [ ] Reference OpenAI-compatible client for the router (stream resume, 429 decay, session stickiness)
- [ ] Vector index when notes outgrow FTS (derived, rebuildable)
- [ ] Read-only web dashboard for the ticket ledger

## License

MIT, see [LICENSE](LICENSE).

## Sponsorship

Supported by the Qiniu Cloud AI Open Source Support Program (object storage, CDN, AI inference for open-source projects): https://www.qiniu.com/ai-open-source-support
