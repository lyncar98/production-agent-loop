"""Week 1 unit tests: protocol seam, immutable frames, and 1-to-1 tool_call_id pairing."""

from __future__ import annotations

import pytest

from agent_loop import (
    Message,
    ScriptedModel,
    ToolCall,
    TranscriptError,
    assert_valid_transcript,
    run_turn,
)


def test_direct_answer_without_tools() -> None:
    model = ScriptedModel([Message.assistant("All systems nominal.")])
    result = run_turn(model, {}, "Status?")

    assert result.output == "All systems nominal."
    assert result.steps == 1
    assert result.tool_calls_executed == 0
    assert len(result.messages) == 2
    assert_valid_transcript(result.messages)


def test_multi_step_tool_trajectory_and_follow_up_turn() -> None:
    tools = {
        "find_order": lambda email: "ORD-900",
        "order_status": lambda order_id: f"{order_id}: shipped",
    }
    turn1_model = ScriptedModel(
        [
            Message.assistant(
                tool_calls=[ToolCall(id="c1", name="find_order", args={"email": "ops@example.com"})]
            ),
            Message.assistant(
                tool_calls=[ToolCall(id="c2", name="order_status", args={"order_id": "ORD-900"})]
            ),
            Message.assistant("Order ORD-900 has shipped."),
        ]
    )
    turn1 = run_turn(turn1_model, tools, "Where is ops@example.com's order?")
    assert turn1.steps == 3
    assert turn1.tool_calls_executed == 2
    assert_valid_transcript(turn1.messages)

    # Pass turn1.messages as history into a second turn and verify prior tuple is untouched.
    snapshot_len = len(turn1.messages)
    turn2_model = ScriptedModel([Message.assistant("You're welcome.")])
    turn2 = run_turn(turn2_model, tools, "Thanks!", history=turn1.messages)

    assert len(turn1.messages) == snapshot_len
    assert len(turn2.messages) == snapshot_len + 2
    assert_valid_transcript(turn2.messages)


def test_mid_batch_tool_exception_and_unknown_tool_preserve_pairing() -> None:
    def boom(x: int) -> int:
        raise ValueError(f"bad value {x}")

    seen_results: list[tuple[str | None, bool, str]] = []

    def inspect_and_finish(messages):
        tool_msgs = [m for m in messages if m.role == "tool"]
        seen_results.extend((m.tool_call_id, m.is_error, m.text) for m in tool_msgs)
        return Message.assistant("Recovered cleanly from partial batch failure.")

    model = ScriptedModel(
        [
            Message.assistant(
                tool_calls=[
                    ToolCall(id="t1", name="ok_tool", args={"n": 7}),
                    ToolCall(id="t2", name="boom", args={"x": -1}),
                    ToolCall(id="t3", name="missing_tool", args={}),
                ]
            ),
            inspect_and_finish,
        ]
    )
    res = run_turn(model, {"ok_tool": lambda n: n * 2, "boom": boom}, "Run batch")

    assert res.output == "Recovered cleanly from partial batch failure."
    assert res.tool_calls_executed == 3
    assert seen_results == [
        ("t1", False, "14"),
        ("t2", True, "error: ValueError: bad value -1"),
        ("t3", True, "error: unknown tool 'missing_tool'"),
    ]
    assert_valid_transcript(res.messages)


def test_base_exception_is_not_swallowed_as_tool_result() -> None:
    def interrupt() -> str:
        raise KeyboardInterrupt("operator abort")

    model = ScriptedModel(
        [Message.assistant(tool_calls=[ToolCall(id="k1", name="interrupt", args={})])]
    )
    with pytest.raises(KeyboardInterrupt):
        run_turn(model, {"interrupt": interrupt}, "Abort me")


def test_caller_history_unmutated_when_model_transport_raises() -> None:
    prior = [Message.user("Hi"), Message.assistant("Hello")]

    def failing_step(_messages):
        raise ConnectionError("upstream gateway reset")

    model = ScriptedModel([failing_step])
    with pytest.raises(ConnectionError):
        run_turn(model, {}, "Next question", history=prior)

    assert prior == [Message.user("Hi"), Message.assistant("Hello")]


def test_tool_call_args_are_deeply_read_only_mapping() -> None:
    source = {"invoice_id": "INV-1"}
    call = ToolCall(id="c1", name="get_invoice", args=source)
    source["invoice_id"] = "MUTATED"

    assert call.args["invoice_id"] == "INV-1"
    with pytest.raises(TypeError):
        call.args["invoice_id"] = "OVERWRITE"  # type: ignore[index]


@pytest.mark.parametrize(
    "bad_transcript,match",
    [
        (
            [Message.tool_result("c1", "orphan")],
            "Orphaned tool result",
        ),
        (
            [
                Message.user("go"),
                Message.assistant(
                    tool_calls=[
                        ToolCall(id="c1", name="a"),
                        ToolCall(id="c2", name="b"),
                    ]
                ),
                Message.tool_result("c1", "only first"),
            ],
            "missing matching results",
        ),
        (
            [
                Message.user("go"),
                Message.assistant(
                    tool_calls=[
                        ToolCall(id="c1", name="a"),
                        ToolCall(id="c2", name="b"),
                    ]
                ),
                Message.tool_result("c2", "swapped"),
                Message.tool_result("c1", "swapped"),
            ],
            "do not match expected order",
        ),
    ],
)
def test_assert_valid_transcript_rejects_broken_invariants(
    bad_transcript: list[Message], match: str
) -> None:
    with pytest.raises(TranscriptError, match=match):
        assert_valid_transcript(bad_transcript)
