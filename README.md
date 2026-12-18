# production-agent-loop

> **1% Better Systems Engineering:** Starting from a ~90-line pure-Python agent loop (`week-01`) and layering on one production reliability invariant every week.

[![CI](https://github.com/lyncar98/production-agent-loop/actions/workflows/ci.yml/badge.svg)](https://github.com/lyncar98/production-agent-loop/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)

---

## Why this series exists

Every AI tutorial shows the same 35-line `while tool_calls:` loop. Almost none show what happens to that loop when:
- tool #2 of a 3-tool batch throws a `TimeoutError` and permanently bricks the user's conversation with provider `HTTP 400`s,
- an NTP clock step fires your timeout early (or prompt-cached tokens quietly bypass your cost cap by `10×`),
- a human-approval tool blocks a worker thread for three hours across a deploy,
- a browser refresh drops the SSE socket mid-turn,
- a pod OOM-kills while holding a database connection or leaves a dangling `tool_use` block in persisted history, or
- an outbound webhook tool checks a hostname allowlist and gets hit by DNS rebinding or an IPv6-mapped `169.254.169.254` metadata SSRF.

None of those are "prompt engineering" bugs. They are **classic systems-engineering problems** wearing an AI costume.

This repository is the companion code for a weekly **1% Better Technical Skill** series. We start in **Week 1 (`week-01`)** with a clean, zero-dependency Python baseline, and every week we add **one small, transferable systems primitive** (`~40–60` lines) tagged `week-01`, `week-02`, …, `week-08` so you can `git diff` each lesson cleanly.

Companion Week 1 article: [**The 35-Line Agent Loop Is a Lie (Week 1: Seams and the Transcript Invariant)**](./docs/week-01-seams-and-transcript-invariant.md) · Full 8-week curriculum: [`docs/ROADMAP.md`](./docs/ROADMAP.md)

---

## Quick start (pure Python, no API keys required)

```bash
git clone https://github.com/lyncar98/production-agent-loop.git
cd production-agent-loop
pip install -e ".[dev]"

# Run the Week 1 walkthrough
python -m agent_loop.quickstart

# Run the unit test suite
pytest -q
```

---

## Current state: Week 1 (`tag: week-01`)

Week 1 intentionally keeps the loop minimal (`src/agent_loop/core.py`) while locking in **two non-negotiable engineering seams** before adding a single production bell or whistle:

1. **Structural seam (`typing.Protocol` + `ScriptedModel`):** `run_turn()` depends on a 1-method `Model` protocol (`generate(messages) -> Message`), never an HTTP SDK. Multi-step trajectories, partial batch failures, and edge cases run deterministically in `< 5 ms` with zero network mocks.
2. **Immutable frames & 1-to-1 `tool_call_id` pairing (`assert_valid_transcript`):** Once an assistant frame declaring `N` `tool_calls` enters a transcript, major LLM APIs require **every** `tool_call.id` to be immediately followed by a matching `role="tool"` result frame. `run_turn()` freezes message frames (`MappingProxyType`), never mutates the caller's input `history`, and converts per-tool `Exception`s (never `BaseException`) into structured `is_error=True` tool observations so a partial batch failure never permanently bricks a session.

```python
from agent_loop import Message, ScriptedModel, ToolCall, assert_valid_transcript, run_turn

model = ScriptedModel([
    Message.assistant(tool_calls=[
        ToolCall(id="c1", name="get_invoice", args={"invoice_id": "INV-42"}),
    ]),
    Message.assistant("Invoice INV-42 ($1,240.00) is paid."),
])

result = run_turn(
    model,
    tools={"get_invoice": lambda invoice_id: f"{invoice_id}: $1,240.00 (paid)"},
    prompt="Check INV-42",
)
assert_valid_transcript(result.messages)
print(result.output)  # Invoice INV-42 ($1,240.00) is paid.
```

---

## The 8-week progression

See [`docs/ROADMAP.md`](./docs/ROADMAP.md) for full details on each weekly layer:

- **`week-01` (Current):** Protocol seams (`typing.Protocol`), frozen frames (`MappingProxyType`), and the 1-to-1 `tool_call_id` transcript invariant.
- **`week-02`:** `time.monotonic()` runtime isolation, full-envelope cached-token budgets, and typed `stop_reason` states.
- **`week-03`:** Total policy ordering (`grant -> deny -> rate_limit -> guardrail -> ask`) and amortized $O(1)$ `deque` sliding-window rate limiting.
- **`week-04`:** Serializable continuations — pausing for human approval without holding threads or sockets open.
- **`week-05`:** Producer/consumer socket decoupling (`asyncio.Queue`) and bounded-memory stream usage sniffing across TCP chunk splits.
- **`week-06`:** Three-phase short-transaction CAS leases and boot-time crash transcript repair.
- **`week-07`:** TOCTOU & DNS-rebinding-proof tool egress (IPv6/NAT64 unpacking + socket IP pinning with TLS SNI).
- **`week-08`:** Zero-downtime multi-key secret rotation and constant-time `hmac.compare_digest` verification.

---

## Related open-source systems

- **[`agent-eval-harness`](https://github.com/lyncar98/agent-eval-harness)** — Grader registries, `pass@1` / `pass@k` / `pass^k` consistency scoring, calibrated judges, and release gates.
- **[`rag-injection-redteam`](https://github.com/lyncar98/rag-injection-redteam)** — Canary-based indirect prompt-injection red-team harness for RAG and tool-using agents.
- **[`aequum`](https://github.com/lyncar98/aequum)** & **[`hexagonal-python-reference`](https://github.com/lyncar98/hexagonal-python-reference)** — Ports-and-adapters architecture and inward dependency enforcement in Python.

## License

MIT. See [`LICENSE`](./LICENSE).
