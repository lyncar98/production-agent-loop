# The 35-Line Agent Loop Is a Lie (Week 1: Seams and the Transcript Invariant)

*Starting a weekly systems-engineering series: we begin with a minimal pure-Python loop, fix the quiet bug that bricks production conversations with HTTP 400s, and layer one production invariant every week.*

---

Every AI SDK documentation page starts with roughly the same thirty-five lines of code: append the user's prompt to a list, call the model inside `while True`, execute whatever tools the model asks for, append the results, and return when the model stops asking for tools.

It works on your laptop in four minutes. Then you put real users in front of it.

Within a month, you discover that the model call was the easiest ten lines in the file. What actually pages you at 2 a.m. has almost nothing to do with prompts:

- A model emits two tool calls in a single turn; the second tool hits a downstream timeout, raises an exception, and permanently bricks the user's conversation so every follow-up message fails with a provider `HTTP 400`.
- An NTP clock adjustment steps the host clock backward or forward and misfires a naive `time.time()` timeout — while prompt-cached tokens quietly blow past your token budget by `10×`.
- A human-in-the-loop approval check parks a request coroutine for two hours and dies across a routine rolling deploy.
- A user refreshes their browser tab mid-stream, cancelling the server generator halfway through a write tool.
- A worker pod OOM-kills while holding a Postgres connection across a 25-second LLM call — or crashes mid-turn and leaves persisted conversation history in a state no LLM API will ever accept again.
- An outbound webhook tool checks a URL hostname against an allowlist and still gets hit by DNS rebinding or an IPv6-mapped `::ffff:169.254.169.254` metadata SSRF.

None of these are "AI problems." They are classic backend and systems-engineering problems wearing an AI costume.

That observation is the reason for this series. Most lasting growth as an engineer does not come from chasing a new framework every Tuesday. It comes from compounding **1% technical habits** — small, precise invariants around state machines, clocks, data structures, transactions, and sockets that transfer to every distributed system you will ever build.

Over eight weeks, we are going to build one small codebase in public: **[`production-agent-loop`](https://github.com/lyncar98/production-agent-loop)**. Today (`tag: week-01`), the entire implementation is ~90 lines of pure Python with zero runtime dependencies and zero API keys required. Every week, we will break the previous week's code on a real production failure mode and add **one** clean layer (`~40–60` lines) so you can run `git diff week-01..week-02` and study the exact delta.

Let's start with the thirty-five-line loop everyone ships first — and the quiet bug hiding right in the middle of it.

---

## The Naive Loop (and How It Bricks a Session)

Here is the canonical Day-1 tool loop stripped to its essentials:

```python
def run_turn_naive(client, tools: dict, history: list[dict], prompt: str) -> str:
    history.append({"role": "user", "content": prompt})
    while True:
        reply = client.chat_completions_create(messages=history)
        history.append(reply)
        if not reply.get("tool_calls"):
            return reply["content"]
        for call in reply["tool_calls"]:
            result = tools[call["name"]](**call["args"])
            history.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": str(result),
            })
```

Read those fourteen lines carefully. On a happy path where the model calls one tool at a time and every tool returns a string, it looks harmless. Under real traffic, two structural flaws detonate almost immediately.

### Flaw 1: Control flow is welded to the network

`client.chat_completions_create(...)` sits directly inside `while True`. How do you write a fast unit test verifying what happens when the model requests three parallel tools and tool #2 throws `TimeoutError`, or hallucinates a tool name that does not exist, or loops twelve times in a row?

Either you don't test those paths at all, you pay for slow and non-deterministic live LLM calls in CI, or you reach for `unittest.mock.patch` against deep internal methods of a vendor HTTP SDK. When testing edge cases feels painful, edge cases go untested.

### Flaw 2: The mid-batch `HTTP 400` session brick

Modern tool-calling models routinely emit **multiple tool calls in a single assistant frame** — for instance, fetching a customer's latest invoice (`call_a`) and checking an ERP ledger sync (`call_b`) in parallel.

Trace what `run_turn_naive` does on that turn:

1. `history.append(reply)` mutates the caller's `history` list in place, recording an `assistant` message that declares **both** `call_a` and `call_b`.
2. Iteration 1 of the `for` loop runs `call_a`, succeeds, and appends `tool_call_id="call_a"` to `history`.
3. Iteration 2 runs `call_b`. The upstream ERP times out and raises `TimeoutError` (or the model hallucinated an unregistered tool name and raises `KeyError`).
4. The exception unwinds out of `run_turn_naive`. Your web framework catches it, returns an `HTTP 500` toast to the user, and saves or keeps `history` in memory.

Now look at what sits at the tail of `history`:

- An `assistant` frame declaring `tool_calls: [call_a, call_b]`
- A `tool` result frame for `call_a`
- **Nothing** for `call_b`

Ten seconds later, the user types *"Never mind the ERP check, just summarize the invoice."* Your app appends that new `user` message to `history` and sends it to the LLM provider.

OpenAI, Anthropic, and Bedrock all enforce a strict protocol invariant: **every tool call ID declared in an assistant turn must be immediately paired with a matching tool result before the conversation can continue.** Because `call_b` is orphaned, the provider rejects the request with `HTTP 400 Invalid Request` — and will reject *every subsequent message in that session forever*. One transient downstream timeout just permanently bricked the user's conversation.

---

## Week 1: Three 1% Habits in 90 Lines of Pure Python

Before we add budgets, rate limiters, pause/resume approvals, or database leases in future weeks, Week 1 gets the foundation right. We keep the loop under 100 lines of standard-library Python, and we build three habits directly into the bedrock.

### 1. Define a structural seam (`typing.Protocol`), not a mock

In Python 3.8+, `typing.Protocol` gives you static structural subtyping ("duck typing the type-checker understands") with zero inheritance coupling:

```python
from collections.abc import Sequence
from typing import Protocol


class Model(Protocol):
    """Structural seam between loop control flow and whichever LLM transport backs it."""

    def generate(self, messages: Sequence[Message]) -> Message: ...
```

Your production OpenAI, Anthropic, or vLLM adapter never has to subclass `Model` — it just implements `generate(messages) -> Message`. And in tests, instead of patching HTTP libraries, you use a 15-line `ScriptedModel` that accepts either static `Message` objects or callables `(Sequence[Message]) -> Message` that inspect what the loop fed back:

```python
@dataclass
class ScriptedModel:
    script: Sequence[Message | Callable[[Sequence[Message]], Message]]
    _cursor: int = 0

    def generate(self, messages: Sequence[Message]) -> Message:
        if self._cursor >= len(self.script):
            raise AssertionError(
                f"ScriptedModel exhausted after {self._cursor} step(s); loop did not terminate."
            )
        step = self.script[self._cursor]
        self._cursor += 1
        return step(messages) if callable(step) else step
```

Every multi-step trajectory and partial failure mode now runs deterministically in `0.2 ms` with zero network calls and zero API keys.

### 2. Real value immutability (`MappingProxyType` and copy-on-entry)

Many Python developers slap `@dataclass(frozen=True)` on a class with a `dict` or `list` field and assume it is immutable. It isn't. `frozen=True` only blocks reassigning the attribute pointer (`call.args = ...`); any middleware or tool wrapper can still mutate `call.args["amount"] = 9999` in place and silently alter audit history.

Two tiny standard-library habits close that hole completely:

1. Store sequence fields as `tuple`s, and wrap dictionary fields in `types.MappingProxyType(dict(...))` inside `__post_init__` — a zero-dependency read-only view built into Python's standard library.
2. Copy the input transcript on entry (`messages = [*history, Message.user(prompt)]`) and return an immutable `TurnResult` tuple rather than mutating the caller's list in place. If `model.generate()` itself drops a network connection mid-turn, the caller's prior transcript is untouched.

```python
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any
from collections.abc import Mapping


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    args: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.id or not self.name:
            raise ValueError("ToolCall requires non-empty 'id' and 'name'.")
        object.__setattr__(self, "args", MappingProxyType(dict(self.args)))
```

### 3. Enforce 1-to-1 `tool_call_id` pairing (and catch `Exception`, never `BaseException`)

Once an assistant message declaring `N` `tool_calls` is appended to `messages`, **every single call in that batch must emit a matching `role="tool"` frame**. If a tool is missing from the registry or throws an application error, that failure is data for the model (`is_error=True`), not an excuse to leave the transcript half-paired:

```python
def _execute_tool(tools: Mapping[str, ToolFn], call: ToolCall) -> Message:
    fn = tools.get(call.name)
    if fn is None:
        return Message.tool_result(
            call.id, f"error: unknown tool {call.name!r}", is_error=True
        )
    try:
        output = fn(**call.args)
    except Exception as exc:  # Catch application errors, never BaseException!
        return Message.tool_result(
            call.id, f"error: {type(exc).__name__}: {exc}", is_error=True
        )
    return Message.tool_result(call.id, str(output))
```

Notice `except Exception as exc:` — never bare `except:` and never `except BaseException:`. In Python's exception hierarchy, `KeyboardInterrupt`, `SystemExit`, and `asyncio.CancelledError` inherit from `BaseException`, not `Exception`. Swallowing `BaseException` inside a tool runner turns a shutdown signal or task cancellation into a fake `"error: CancelledError"` string fed back to the LLM for another round of generation — a classic bug that makes hung workers impossible to terminate cleanly.

Finally, don't just *hope* your loop preserves the provider's transcript rules — encode the invariant as a 20-line assertion (`assert_valid_transcript`) and run it on entry and in every test:

```python
def assert_valid_transcript(messages: Sequence[Message]) -> None:
    """Verify every assistant tool_calls batch is immediately paired 1-to-1 with tool results."""
    idx = 0
    total = len(messages)
    while idx < total:
        msg = messages[idx]
        if msg.role == "tool":
            raise TranscriptError(f"Orphaned tool result at index {idx} (id={msg.tool_call_id!r}).")
        if msg.role == "assistant" and msg.tool_calls:
            expected_ids = [c.id for c in msg.tool_calls]
            actual_slice = messages[idx + 1 : idx + 1 + len(expected_ids)]
            if len(actual_slice) < len(expected_ids) or any(m.role != "tool" for m in actual_slice):
                raise TranscriptError(
                    f"Assistant tool_calls {expected_ids} at index {idx} missing matching results."
                )
            actual_ids = [m.tool_call_id for m in actual_slice]
            if actual_ids != expected_ids:
                raise TranscriptError(
                    f"Tool result IDs {actual_ids} do not match expected order {expected_ids}."
                )
            idx += 1 + len(expected_ids)
        else:
            idx += 1
```

Writing your state machine's core invariant as a pure function pays off twice: today it proves our mid-batch error handler never produces an `HTTP 400`-bricked transcript, and in **Week 6** — when we simulate a hard `SIGKILL` pod crash that `try/except` *cannot* intercept — `assert_valid_transcript` becomes the exact detector that triggers boot-time crash recovery.

---

## What Is *Still* Broken in Our 90 Lines

Run the Week 1 walkthrough locally (pure Python, no API keys required):

```bash
git clone https://github.com/lyncar98/production-agent-loop.git
cd production-agent-loop
pip install -e ".[dev]"
python -m agent_loop.quickstart
pytest -q
```

You will watch the baseline resolve a multi-step customer billing lookup, survive a mid-batch `TimeoutError` across parallel tool calls without corrupting `tool_call_id` pairing, and catch an artificially corrupted transcript before it ever hits an upstream API.

And yet, if you deployed [`src/agent_loop/core.py`](../src/agent_loop/core.py) (`tag: week-01`) to production tonight, **seven subtle bugs** are still waiting inside it:

1. **Unbounded `while True` and broken clock math (Week 2):** There is no step ceiling, runtime cap, or token budget — and if you implement timeouts with `time.time()` or count only uncached `input_tokens`, NTP clock steps and prompt caching will fool both guards.
2. **Ad-hoc tool authorization and leaky rate limits (Week 3):** Every registered tool is unconditionally callable at infinite frequency. Next we add a totally ordered policy pipeline (`grant -> deny -> rate_limit -> guardrail -> ask`) and a 15-line `collections.deque` sliding-window rate limiter running in amortized $O(1)$ time.
3. **Blocking human approvals (Week 4):** High-risk tools (`issue_refund`) need human sign-off. Waiting on a human inside `while True` pins workers and dies on deploy; we will convert pauses into serializable continuations (`status="awaiting_approval"`).
4. **Coupling execution to the caller's HTTP socket (Week 5):** When we add streaming events, a browser tab disconnect must not kill the turn — and counting streamed tokens must not buffer megabytes in RAM across TCP chunk boundaries.
5. **Database pool starvation and `SIGKILL` corruption (Week 6):** `try/except` protects in-process tool errors, not OOM kills or lost pod leases. We will add three-phase short-transaction compare-and-swap leases and boot-time transcript repair.
6. **SSRF and DNS rebinding on outbound tools (Week 7):** Why hostname allowlists fail against TOCTOU DNS rebinding and IPv6-embedded `169.254.169.254` addresses, and how to pin sockets to verified IPs while keeping TLS SNI intact.
7. **Downtime during secret rotation and timing leaks (Week 8):** Multi-key envelope rotation for stored tool credentials plus constant-time `hmac.compare_digest` verification.

---

## This Week's 1% Takeaway

Before you add complexity to any workflow or agent loop, lock in three seams:

1. **Put a `typing.Protocol` + `ScriptedModel` between your state machine and the network** so every ugly failure path takes five lines to test.
2. **Make state frames genuinely immutable** (`tuple` + `MappingProxyType` + copy-on-entry) so failed operations cannot leave half-mutated history behind.
3. **Encode external protocol invariants in an executable `assert_valid_*` function** — and catch `Exception`, never `BaseException`, at plugin boundaries.

**Companion repo (`tag: week-01`):** [`github.com/lyncar98/production-agent-loop`](https://github.com/lyncar98/production-agent-loop) · **8-Week Roadmap:** [`docs/ROADMAP.md`](./ROADMAP.md)

*Next week (`week-02`): Why `time.time()` has no business in a timeout check — and how prompt caching quietly blows past naive token budgets by `10×`.*
