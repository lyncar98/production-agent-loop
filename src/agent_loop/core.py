"""Week 1: The minimal tool-using agent loop — with two non-negotiable seams.

Most tutorial agent loops fail before they ever reach production for two quiet reasons:
  1. They call an HTTP SDK directly inside ``while True``, making failure paths untestable
     without brittle network mocks or live API spend.
  2. They mutate the conversation list in place and let a tool exception unwind mid-batch,
     leaving an assistant ``tool_calls`` frame without matching ``tool_call_id`` results —
     which causes major LLM APIs to reject every subsequent turn in that session with HTTP 400.

This ~90-line pure-Python baseline establishes the protocol seam, immutable message frames,
and the 1-to-1 ``tool_call_id`` pairing invariant that Weeks 2–8 layer production controls onto.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, Protocol

Role = Literal["user", "assistant", "tool"]
ToolFn = Callable[..., Any]


class TranscriptError(ValueError):
    """Raised when a message sequence violates provider tool-call pairing rules."""


@dataclass(frozen=True, slots=True)
class ToolCall:
    id: str
    name: str
    args: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.id or not self.name:
            raise ValueError("ToolCall requires non-empty 'id' and 'name'.")
        object.__setattr__(self, "args", MappingProxyType(dict(self.args)))


@dataclass(frozen=True, slots=True)
class Message:
    role: Role
    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    is_error: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "tool_calls", tuple(self.tool_calls))

    @classmethod
    def user(cls, text: str) -> Message:
        return cls(role="user", text=text)

    @classmethod
    def assistant(cls, text: str = "", *, tool_calls: Sequence[ToolCall] = ()) -> Message:
        return cls(role="assistant", text=text, tool_calls=tuple(tool_calls))

    @classmethod
    def tool_result(cls, tool_call_id: str, text: str, *, is_error: bool = False) -> Message:
        return cls(role="tool", text=text, tool_call_id=tool_call_id, is_error=is_error)


class Model(Protocol):
    """Structural seam between loop control flow and whichever LLM transport backs it."""

    def generate(self, messages: Sequence[Message]) -> Message: ...


@dataclass(frozen=True, slots=True)
class TurnResult:
    output: str
    messages: tuple[Message, ...]
    steps: int
    tool_calls_executed: int


StepScript = Message | Callable[[Sequence[Message]], Message]


@dataclass
class ScriptedModel:
    """Deterministic in-memory model for fast, zero-API-key trajectory tests."""

    script: Sequence[StepScript]
    _cursor: int = 0

    def generate(self, messages: Sequence[Message]) -> Message:
        if self._cursor >= len(self.script):
            raise AssertionError(
                f"ScriptedModel exhausted after {self._cursor} step(s); loop did not terminate."
            )
        step = self.script[self._cursor]
        self._cursor += 1
        return step(messages) if callable(step) else step


def _execute_tool(tools: Mapping[str, ToolFn], call: ToolCall) -> Message:
    fn = tools.get(call.name)
    if fn is None:
        return Message.tool_result(
            call.id, f"error: unknown tool {call.name!r}", is_error=True
        )
    try:
        output = fn(**call.args)
    except Exception as exc:  # Application errors only, never BaseException (SIGINT/CancelledError)
        return Message.tool_result(
            call.id, f"error: {type(exc).__name__}: {exc}", is_error=True
        )
    return Message.tool_result(call.id, str(output))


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


def run_turn(
    model: Model,
    tools: Mapping[str, ToolFn],
    prompt: str,
    *,
    history: Sequence[Message] = (),
) -> TurnResult:
    """Execute one user turn to completion without mutating the caller's ``history``."""
    assert_valid_transcript(history)
    messages: list[Message] = [*history, Message.user(prompt)]
    steps = 0
    executed = 0

    while True:
        steps += 1
        reply = model.generate(messages)
        if reply.role != "assistant":
            raise TranscriptError(f"Model must return an 'assistant' message, got {reply.role!r}.")
        messages.append(reply)

        if not reply.tool_calls:
            return TurnResult(
                output=reply.text,
                messages=tuple(messages),
                steps=steps,
                tool_calls_executed=executed,
            )

        for call in reply.tool_calls:
            messages.append(_execute_tool(tools, call))
            executed += 1
