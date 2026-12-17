# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "clinical-state",
#     "langgraph>=1.0",
# ]
#
# [tool.uv.sources]
# clinical-state = { path = "..", editable = true }
# ///
"""LangGraph: the checkpoint keeps the cutoff, so a replay reads the same clinical state."""

from typing import TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

import csp

DAY = "2026-01-01T"
clock = {"now": f"{DAY}10:00:00Z"}
source = csp.Source(clock=lambda: clock["now"])
source.add("orders/potassium", text="Serum potassium ordered.")


class State(TypedDict, total=False):
    as_of: str
    receipt: dict
    seen: list


def pin(state):
    """Fix the cutoff once; a replay that starts after this node keeps it."""
    return {"as_of": state.get("as_of") or clock["now"]}


def read(state):
    """Stands in for the model node: it reads the state at the cutoff the checkpoint holds."""
    snapshot, receipt = csp.query({"asOf": state["as_of"]}, source)
    return {"receipt": receipt, "seen": [item["reference"] for item in snapshot["items"]]}


builder = StateGraph(State)
builder.add_node("pin", pin)
builder.add_node("read", read)
builder.add_edge(START, "pin")
builder.add_edge("pin", "read")
builder.add_edge("read", END)
graph = builder.compile(checkpointer=InMemorySaver())


def main(thread="thread-1"):
    config = {"configurable": {"thread_id": thread}}
    run = graph.invoke({}, config)

    clock["now"] = f"{DAY}11:00:00Z"
    source.add("results/potassium", text="Potassium 6.1 mmol/L")

    before = next(step for step in graph.get_state_history(config) if step.next == ("read",))
    replay = graph.invoke(None, before.config)
    # A fork moves the cutoff, so it reads the result the first run could not see.
    fork = graph.invoke(None, graph.update_state(before.config, {"as_of": clock["now"]}))
    return run, replay, fork


if __name__ == "__main__":
    for name, state in zip(("run", "replay", "fork"), main()):
        print(f"{name:6} as of {state['as_of']}: {state['seen']}")
