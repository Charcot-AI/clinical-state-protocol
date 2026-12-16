# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "clinical-state-protocol",
#     "langchain>=1.0",
#     "langchain-openai>=1.0",
# ]
#
# [tool.uv.sources]
# clinical-state-protocol = { path = "..", editable = true }
# ///
"""LangChain: `csp.query` and `csp.read` as the two tools of an agent."""

import os
from base64 import b64encode
from pathlib import Path

import csp

MODEL = "openai:gpt-4.1-mini"
NOW = "2026-01-01T11:00:00Z"
ECG = Path(__file__).parent / "files/ecg.png"

source = csp.Source()
source.add("orders/potassium", text="Serum potassium ordered.", available_at="2026-01-01T09:00:00Z")
source.add("results/potassium", text="Potassium 6.1 mmol/L", available_at=NOW)
source.add("ecg/strip", file=ECG, available_at="2026-01-01T09:30:00Z")

# Each cutoff the agent asked about: the Receipt it got and the files it then read.
received = {}


def query_state(as_of: str) -> dict:
    """Return what the chart showed at `as_of`, a date-time such as 2026-01-01T11:00:00Z."""
    snapshot, receipt = csp.query({"asOf": as_of}, source)
    received.setdefault(as_of, (receipt, []))
    return snapshot


def read_attachment(as_of: str, digest: str) -> str:
    """Return, as base64, a file that `query_state` lists at `as_of`, by its digest."""
    if as_of not in received:
        # Returned, not raised, so the model can correct itself.
        return "Call query_state with this exact as_of first."
    data = csp.read({"asOf": as_of}, source, digest)
    received[as_of][1].append(digest)
    return b64encode(data).decode()


def main(model=MODEL):
    from langchain.agents import create_agent

    agent = create_agent(model, tools=[query_state, read_attachment])
    question = f"It is {NOW}. Is the potassium back?"
    state = agent.invoke({"messages": [{"role": "user", "content": question}]})
    answer = state["messages"][-1].text
    # The Turn ties the answer to every Snapshot the tools returned and every file read.
    receipts = [receipt for receipt, _ in received.values()]
    read = [digests for _, digests in received.values()]
    output = [{"type": "answer", "content": answer}]
    turn, digest = csp.turn(receipts, output, read=read, producer={"model": {"id": MODEL}})
    print(answer, f"\nturn {digest}")
    return turn


if __name__ == "__main__":
    if os.environ.get("OPENAI_API_KEY"):
        main()
    else:
        print(csp.text(query_state(NOW)), "\nSet OPENAI_API_KEY to call the model.")
