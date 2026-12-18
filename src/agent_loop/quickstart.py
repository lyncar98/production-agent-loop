"""Runnable Week 1 walkthrough — pure Python, no API keys required.

Run:
    python -m agent_loop.quickstart
"""

from __future__ import annotations

from agent_loop import (
    Message,
    ScriptedModel,
    ToolCall,
    TranscriptError,
    assert_valid_transcript,
    run_turn,
)

_CUSTOMERS = {"acme.io": {"customer_id": "cus_104", "tier": "enterprise"}}
_INVOICES = {"cus_104": {"invoice_id": "INV-2026-042", "amount_usd": "1,240.00", "status": "paid"}}


def lookup_customer(domain: str) -> dict[str, str]:
    if domain not in _CUSTOMERS:
        raise KeyError(f"no customer registered for domain {domain!r}")
    return _CUSTOMERS[domain]


def get_latest_invoice(customer_id: str) -> dict[str, str]:
    return _INVOICES[customer_id]


def broken_erp_sync(invoice_id: str) -> str:
    raise TimeoutError(f"upstream ledger timed out while reading {invoice_id}")


def _demo_happy_path() -> None:
    print("=== 1. Happy Path: Two-Step Tool Resolution ===")
    tools = {"lookup_customer": lookup_customer, "get_latest_invoice": get_latest_invoice}
    model = ScriptedModel(
        script=[
            Message.assistant(
                tool_calls=[
                    ToolCall(id="call_1", name="lookup_customer", args={"domain": "acme.io"}),
                ]
            ),
            Message.assistant(
                tool_calls=[
                    ToolCall(
                        id="call_2", name="get_latest_invoice", args={"customer_id": "cus_104"}
                    ),
                ]
            ),
            Message.assistant(
                "Acme (`cus_104`) is on Enterprise; "
                "latest invoice INV-2026-042 ($1,240.00) is paid."
            ),
        ]
    )
    res = run_turn(model, tools, "What is the status of acme.io's latest invoice?")
    assert_valid_transcript(res.messages)
    print(f"Steps: {res.steps} | Tool calls: {res.tool_calls_executed}")
    print(f"Answer: {res.output}\n")


def _demo_mid_batch_failure() -> None:
    print("=== 2. Mid-Batch Tool Failure: Preserving 1-to-1 tool_call_id Pairing ===")
    tools = {
        "get_latest_invoice": get_latest_invoice,
        "broken_erp_sync": broken_erp_sync,
    }
    # The model emits two parallel tool calls in one frame; the second raises TimeoutError.
    model = ScriptedModel(
        script=[
            Message.assistant(
                tool_calls=[
                    ToolCall(
                        id="call_a", name="get_latest_invoice", args={"customer_id": "cus_104"}
                    ),
                    ToolCall(
                        id="call_b", name="broken_erp_sync", args={"invoice_id": "INV-2026-042"}
                    ),
                ]
            ),
            lambda msgs: Message.assistant(
                f"Invoice INV-2026-042 is paid, though live ERP sync reported an error "
                f"({msgs[-1].text})."
            ),
        ]
    )
    res = run_turn(model, tools, "Verify cus_104 invoice and ERP ledger sync.")
    assert_valid_transcript(res.messages)
    print(f"Transcript valid after partial failure: True ({len(res.messages)} frames)")
    print(f"Answer: {res.output}\n")


def _demo_naive_unpaired_corruption() -> None:
    print("=== 3. What Happens Without Pairing (Why Sessions Brick with HTTP 400) ===")
    corrupted = [
        Message.user("Verify cus_104 invoice and ERP ledger sync."),
        Message.assistant(
            tool_calls=[
                ToolCall(
                    id="call_a", name="get_latest_invoice", args={"customer_id": "cus_104"}
                ),
                ToolCall(
                    id="call_b", name="broken_erp_sync", args={"invoice_id": "INV-2026-042"}
                ),
            ]
        ),
        # In a naive loop where call_b raises uncaught, call_a is appended and call_b is missing.
        Message.tool_result("call_a", "{'invoice_id': 'INV-2026-042'}"),
    ]
    try:
        assert_valid_transcript(corrupted)
    except TranscriptError as exc:
        print(f"Caught corrupted transcript before sending to provider: {exc}")
    print(
        "\nNext up in Week 2: replacing unbounded `while True` with monotonic runtime "
        "& full-envelope token budgets."
    )


def main() -> None:
    _demo_happy_path()
    _demo_mid_batch_failure()
    _demo_naive_unpaired_corruption()


if __name__ == "__main__":
    main()
