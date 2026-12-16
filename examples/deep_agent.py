# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "clinical-state-protocol",
#     "deepagents>=0.4",
#     "langchain-openai>=1.0",
# ]
#
# [tool.uv.sources]
# clinical-state-protocol = { path = "..", editable = true }
# ///
"""Deep Agents: the Snapshot is a set of files under /clinical/, next to the product's own state."""

import os

import csp

MODEL = "openai:gpt-4.1-mini"
NOW = "2026-01-01T11:00:00Z"

source = csp.Source()
source.add("orders/potassium", text="Serum potassium ordered.", available_at="2026-01-01T09:00:00Z")
source.add("results/potassium", text="Potassium 6.1 mmol/L", available_at=NOW)

snapshot, receipt = csp.query({"asOf": NOW}, source)

# CSP owns only /clinical/. The variables and the other files belong to the product.
clinical = csp.tree(snapshot, source)
workspace = {"/workspace/style.md": "Answer in one sentence."}
saas = {"tenant": "clinic-42", "plan": "pro"}


def main(model=MODEL):
    from deepagents import DeepAgentState, create_deep_agent
    from deepagents.backends.utils import create_file_data

    class State(DeepAgentState):
        tenant: str
        plan: str

    prompt = "Read /clinical/README.md first."
    agent = create_deep_agent(model, state_schema=State, system_prompt=prompt)
    files = {path: create_file_data(content) for path, content in {**workspace, **clinical}.items()}
    question = {"role": "user", "content": "Is the potassium back?"}
    state = agent.invoke({"messages": [question], "files": files, **saas})
    answer = state["messages"][-1].text
    # The Turn records what was delivered; CSP does not know which files the agent opened.
    output = [{"type": "answer", "content": answer}]
    turn, digest = csp.turn([receipt], output, producer={"model": {"id": MODEL}})
    print(answer, f"\nturn {digest}")
    return turn, state


if __name__ == "__main__":
    if os.environ.get("OPENAI_API_KEY"):
        main()
    else:
        print(clinical["/clinical/README.md"], "\nSet OPENAI_API_KEY to call the model.")
