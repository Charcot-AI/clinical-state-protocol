"""The examples run offline: the quickstart end to end, the others with a fake model."""

import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
RESULT = "results/potassium"


def load(name):
    """Run an example as a module, so it builds its context and calls no model."""
    return runpy.run_path(str(EXAMPLES / f"{name}.py"))


def references(snapshot):
    return [item["reference"] for item in snapshot["items"]]


def test_quickstart_shows_the_result_only_from_eleven():
    run = subprocess.run(
        [sys.executable, str(EXAMPLES / "quickstart.py")],
        capture_output=True,
        text=True,
        check=True,
    )
    at_ten, at_eleven = run.stdout.split("State as of ")[1:]

    assert at_ten.startswith("2026-01-01T10:00:00Z: 1 item.")
    assert "orders/potassium" in at_ten and RESULT not in at_ten
    assert at_eleven.startswith("2026-01-01T11:00:00Z: 2 items.")
    assert "orders/potassium" in at_eleven and RESULT in at_eleven


@pytest.mark.parametrize("name", ["openai_compatible", "anthropic_messages"])
def test_message_example_delivers_the_snapshot_and_records_the_turn(name):
    example = load(name)
    seen = []

    turn = example["main"](lambda messages: seen.append(messages) or "Yes, 6.1 mmol/L.")

    image = example["snapshot"]["items"][1]["attachments"][0]["digest"]
    assert references(example["snapshot"]) == ["orders/potassium", "ecg/strip", RESULT]
    assert "Potassium 6.1 mmol/L" in json.dumps(seen[0])
    assert turn["input"] == [
        {"snapshotDigest": example["receipt"]["snapshotDigest"], "attachments": [image]}
    ]
    assert turn["output"] == [{"type": "answer", "content": "Yes, 6.1 mmol/L."}]


def test_langchain_tools_answer_for_the_cutoff_they_are_given():
    example = load("langchain_tools")
    query_state, read_attachment = example["query_state"], example["read_attachment"]

    assert references(query_state("2026-01-01T10:00:00Z")) == ["orders/potassium", "ecg/strip"]
    at_eleven = query_state("2026-01-01T11:00:00Z")
    assert references(at_eleven)[-1] == RESULT
    assert read_attachment(
        "2026-01-01T11:00:00Z", at_eleven["items"][1]["attachments"][0]["digest"]
    )


def test_deepagents_keeps_csp_files_under_clinical():
    example = load("deep_agent")

    assert set(example["clinical"]) == {
        "/clinical/README.md",
        "/clinical/orders/potassium.txt",
        "/clinical/results/potassium.txt",
    }
    assert not any(path.startswith("/clinical/") for path in example["workspace"])
    assert example["saas"] == {"tenant": "clinic-42", "plan": "pro"}


def fake_model(*replies):
    """A chat model that returns the given messages in order and accepts any tools."""
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

    class Fake(GenericFakeChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    return Fake(messages=iter(replies))


def test_langchain_agent_calls_the_tools_and_records_the_turn():
    pytest.importorskip("langchain")
    from langchain_core.messages import AIMessage

    example = load("langchain_tools")
    now = "2026-01-01T11:00:00Z"
    image = example["query_state"](now)["items"][1]["attachments"][0]["digest"]
    example["received"].clear()
    asked = {"name": "query_state", "args": {"as_of": now}, "id": "1"}
    opened = {"name": "read_attachment", "args": {"as_of": now, "digest": image}, "id": "2"}

    turn = example["main"](
        fake_model(
            AIMessage(content="", tool_calls=[asked]),
            AIMessage(content="", tool_calls=[opened]),
            AIMessage(content="Yes, 6.1 mmol/L."),
        )
    )

    assert [entry["attachments"] for entry in turn["input"]] == [[image]]
    assert turn["output"] == [{"type": "answer", "content": "Yes, 6.1 mmol/L."}]


def test_langchain_answer_without_a_tool_call_is_a_turn_with_no_input():
    pytest.importorskip("langchain")
    from langchain_core.messages import AIMessage

    turn = load("langchain_tools")["main"](fake_model(AIMessage(content="I did not look.")))

    assert turn["input"] == []


def test_langchain_file_is_read_only_at_a_cutoff_the_agent_asked_about():
    example = load("langchain_tools")
    image = example["query_state"]("2026-01-01T11:00:00Z")["items"][1]["attachments"][0]["digest"]

    refusal = example["read_attachment"]("2026-01-01T08:00:00-03:00", image)

    assert "query_state" in refusal
    assert list(example["received"]) == ["2026-01-01T11:00:00Z"]


def test_deepagents_state_holds_saas_variables_next_to_the_clinical_files():
    pytest.importorskip("deepagents")
    from langchain_core.messages import AIMessage

    example = load("deep_agent")

    turn, state = example["main"](fake_model(AIMessage(content="Yes, 6.1 mmol/L.")))

    assert (state["tenant"], state["plan"]) == ("clinic-42", "pro")
    clinical = {path for path in state["files"] if path.startswith("/clinical/")}
    assert clinical == set(example["clinical"])
    assert "/workspace/style.md" in state["files"]
    assert turn["input"] == [{"snapshotDigest": example["receipt"]["snapshotDigest"]}]


def test_updates_reads_a_delivered_result_at_the_next_query_and_not_before():
    example = load("updates")
    clock, refresh = example["clock"], example["refresh"]
    first, held, _ = refresh()

    clock["now"] = "2026-01-01T11:00:00Z"
    example["deliver"](RESULT, "Potassium 6.1 mmol/L")
    snapshot, receipt, changed = refresh(held)
    clock["now"] = "2026-01-01T11:00:05Z"
    later = refresh(receipt)

    assert references(first) == ["orders/potassium"]
    assert changed and references(snapshot) == ["orders/potassium", RESULT]
    assert not later[2] and later[1]["snapshotDigest"] != receipt["snapshotDigest"]


def test_langgraph_replay_keeps_the_cutoff_and_a_fork_moves_it():
    pytest.importorskip("langgraph")

    run, replay, fork = load("langgraph_checkpoint")["main"]()

    assert run["seen"] == replay["seen"] == ["orders/potassium"]
    assert replay["receipt"]["snapshotDigest"] == run["receipt"]["snapshotDigest"]
    assert fork["seen"] == ["orders/potassium", RESULT]
