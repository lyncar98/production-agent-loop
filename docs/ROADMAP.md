# 8-Week Series Roadmap — *1% Better Systems Engineering*

This repository starts in **Week 1 (`tag: week-01`)** as a ~90-line, zero-dependency Python tool-use loop and layers **one battle-tested production invariant every week**.

Every tag is runnable in pure Python with zero API keys, and `git diff week-01..week-02` (and onward) isolates the exact lines added for that week's lesson.

---

### Week 1 (`week-01`) — Protocol Seams, Immutable Frames & the 1-to-1 `tool_call_id` Invariant *(Current)*
- **The failure mode:** Tutorial loops call an HTTP SDK directly inside `while True` and mutate a `list[dict]` in place. When tool #2 of a 3-tool batch raises an exception, the assistant's `tool_calls` message is already in `history` without matching `tool_call_id` results — causing major LLM APIs to reject *every future message* in that conversation with `HTTP 400`.
- **The 1% skill:** Decouple control flow from transport via `typing.Protocol` + `ScriptedModel`, freeze message value objects (`MappingProxyType`), catch `Exception` (never `BaseException`) per tool call, and verify the transcript pairing invariant (`assert_valid_transcript`).

### Week 2 (`week-02`) — Monotonic Clocks & Full-Envelope Resource Budgets
- **The failure mode:** `while True` trusts the model to stop. Engineers who add timeouts with `time.time()` hit false timeouts or stalls during NTP clock adjustments, and token budgets that only count `input_tokens` miss `cache_read_tokens` + `cache_write_tokens` + sub-call usage by up to `10×`.
- **The 1% skill:** Wall-clock isolation via `time.monotonic()`, full-envelope token accounting, and returning structured terminal `stop_reason` states (`end_turn`, `max_steps`, `max_runtime`, `token_budget`) instead of crashing mid-turn.

### Week 3 (`week-03`) — Total Policy Ordering & Amortized $O(1)$ Sliding-Window Rate Limiting
- **The failure mode:** Scattered `if` checks around tool execution create ordering bugs when rules conflict, and naive rate limiters leak memory or spawn background sweeper threads.
- **The 1% skill:** An explicit, totally ordered intervention pipeline (`grant -> deny -> rate_limit -> guardrail -> ask`) backed by a 15-line `collections.deque` sliding-window rate limiter running in amortized $O(1)$ time.

### Week 4 (`week-04`) — Serializable Continuations (Human Approval Without Blocking Threads)
- **The failure mode:** Calling `await wait_for_human()` inside an agent loop ties up a worker task, a socket, and process memory for hours — and loses everything if the pod restarts before the human clicks "Approve."
- **The 1% skill:** Re-entrant state-machine continuations. When a tool requires approval, serialize a `TurnSnapshot(status="awaiting_approval")` and exit cleanly; resume on any worker later with replay-safe "approve once" vs. "trust for session" semantics.

### Week 5 (`week-05`) — Lifecycle Decoupling & Bounded Stream Sniffing
- **The failure mode:** Running the agent loop inside an HTTP streaming response generator means a browser tab refresh cancels the turn mid-tool-call. Meanwhile, buffering streamed responses to count tokens blows up pod RAM.
- **The 1% skill:** Producer/consumer decoupling via a background execution task draining into a sentinel-terminated `asyncio.Queue`, paired with a line-buffered stream sniffer capped at `_MAX_LINE_BYTES` that extracts usage metadata across arbitrary TCP chunk splits with zero content retention.

### Week 6 (`week-06`) — Three-Phase Short-Transaction Leases & Self-Healing State Repair
- **The failure mode:** Holding a database connection across a 20-second model call exhausts your connection pool. Releasing it without a lease causes split-brain overwrites. And a hard `SIGKILL` mid-turn persists a dangling `tool_calls` snapshot that Week 1's `try/except` could never catch.
- **The 1% skill:** Three-phase execution (`1. load + acquire lease -> 2. run with zero DB connections held -> 3. compare-and-swap save on lease`) plus automatic boot-time transcript repair (`repair_transcript`) that rewinds half-finished turns to the last clean assistant reply.

### Week 7 (`week-07`) — TOCTOU & DNS-Rebinding-Proof Outbound Tool Networking
- **The failure mode:** Checking `if is_public_ip(dns_resolve(url)): httpx.get(url)` looks like SSRF protection, but falls straight to DNS rebinding (Time-of-Check to Time-of-Use) and IPv6-embedded private addresses (`::ffff:169.254.169.254`, NAT64 `64:ff9b::/96`).
- **The 1% skill:** Recursive IPv6/NAT64 address unpacking and socket-level IP pinning — connecting directly to the verified IP address while preserving the `Host` header and TLS `sni_hostname` so HTTPS certificate verification still succeeds.

### Week 8 (`week-08`) — Zero-Downtime Keyring Rotation & Constant-Time Credential Verification
- **The failure mode:** Tools need third-party API secrets, and gateways need caller auth. Single-key encryption forces downtime during key rotation, while checking `auth_header == f"Bearer {secret}"` leaks secret bytes via timing side-channels.
- **The 1% skill:** Multi-key envelope rotation (`[newest_key, *retired_keys]` — encrypt with head, try all on decrypt, project only `last4` outside memory) and constant-time digest comparison via `hmac.compare_digest`.
