<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Charcot-AI/clinical-state-protocol/main/docs/assets/charcot-horizontal-white.svg">
    <img src="https://raw.githubusercontent.com/Charcot-AI/clinical-state-protocol/main/docs/assets/charcot-horizontal-violet.svg" width="280" alt="Charcot">
  </picture>
</p>

<h1 align="center">Clinical State Protocol</h1>

<p align="center">
  Give an AI agent the patient record as it stood at one moment, and keep proof of what you gave it.
</p>

---

A lab draws blood at 09:00 and releases the result at 11:00. An agent that reviews the case at 10:00 has the order and nothing else. Replay that decision next week from today's chart and the agent reads a result that did not exist yet. Its answer improves, and the evaluation is wrong.

The Clinical State Protocol (CSP) answers one question: **what could this agent read at that moment?** You state the moment. CSP returns the records available then and a receipt with their hashes.

```python
import csp

case = csp.Source()
case.add("orders/potassium", text="Serum potassium ordered.", available_at="2026-01-01T09:00:00Z")
case.add(
    "results/potassium",
    content={"value": 6.1, "unit": "mmol/L"},
    valid_time="2026-01-01T09:00:00Z",  # when the blood was drawn
    available_at="2026-01-01T11:00:00Z",  # when the lab released it
)

snapshot, receipt = csp.query({"asOf": "2026-01-01T10:00:00Z"}, case)
print([item["reference"] for item in snapshot["items"]])
# ['orders/potassium']

snapshot, receipt = csp.query({"asOf": "2026-01-01T11:00:00Z"}, case)
print([item["reference"] for item in snapshot["items"]])
# ['orders/potassium', 'results/potassium']
```

CSP is a protocol with a small reference library in Python. The library has no dependencies, stores nothing, and runs no agent.

## Install

```sh
pip install clinical-state
```

Python 3.10 or later.

## Two clocks per record

Every record carries two times, and most datasets keep only the first.

| Time | Question it answers | In the example |
| --- | --- | --- |
| `validTime` | When was this true of the patient? | 09:00, the blood draw |
| `availableAt` | When could a reader first see it? | 11:00, the lab release |

A request names a third time, `asOf`: the moment of the decision. CSP selects, for each record, the latest version available at `asOf`. A correction filed afterwards never rewrites what an earlier decision saw.

## What you get back

| Object | What it holds |
| --- | --- |
| **Snapshot** | The items readable at `asOf`, in a fixed order. Each item has a `reference`, a `version`, its times, opaque `content`, and descriptors of attached files. |
| **Receipt** | The hash of the snapshot and of each item, plus what the source declared about its history and the rules it applied. |
| **Turn** | A record that ties the agent's output to the receipts and files it was given. |

The same shape describes input and output. An item needs three fields: `reference`, `version`, `availableAt`. Everything else is optional, and the content can be FHIR, plain text, a PDF, or your own JSON.

## Hand the snapshot to an agent

Frameworks offer three places to put context: the prompt, a state object, and a file system. CSP produces a value for each and leaves the placement to you.

```python
index = csp.text(snapshot)  # a short index for the prompt
files = csp.tree(
    snapshot, case
)  # {"/clinical/README.md": ..., "/clinical/results/potassium.json": ...}
state = snapshot  # plain JSON for a state key
```

`csp.tree` writes under one prefix and touches nothing else, so the clinical context sits beside whatever state and files your application already gives the agent.

Each example below is one short file that runs with `uv run`:

| Example | Shows |
| --- | --- |
| [`quickstart.py`](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/examples/quickstart.py) | CSP alone, no model |
| [`openai_compatible.py`](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/examples/openai_compatible.py) | OpenAI, OpenRouter, Gemini, xAI through one endpoint setting |
| [`anthropic_messages.py`](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/examples/anthropic_messages.py) | The Anthropic Messages API |
| [`langchain_tools.py`](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/examples/langchain_tools.py) | `query` and `read` as two tools |
| [`deep_agent.py`](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/examples/deep_agent.py) | The file tree in a deep agent's file system |
| [`updates.py`](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/examples/updates.py) | A result that arrives while the agent runs |
| [`langgraph_checkpoint.py`](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/examples/langgraph_checkpoint.py) | The cutoff in a LangGraph checkpoint, for replay and fork |
| [`mcp_client.json`](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/examples/mcp_client.json) | Claude Desktop, Claude Code, and Cursor over MCP |

## A new result is a new version

When a result arrives while the agent runs, the integration that received it adds one more version to the source. A snapshot is a value and does not change after it is returned, so the agent reads the result when you query again at a later `asOf`, before the next model call.

```python
case.add(
    "results/potassium",
    content={"value": 5.9, "unit": "mmol/L"},  # the lab corrects the value
    available_at="2026-01-01T12:00:00Z",
)

snapshot, latest = csp.query({"asOf": "2026-01-01T12:00:00Z"}, case)
changed = latest["items"] != receipt["items"]
```

The receipt lists each item by reference, version, and digest. Compare those lists to learn whether anything changed: the snapshot digest covers `asOf` and differs on every query.

Keep the `asOf` you used in the state your framework checkpoints. A replay then reads the clinical state the original run read, and a fork with a later `asOf` reads the newer one.

A reference is any nonempty string the source chooses, and CSP compares it as an exact string. The same reference always means a new version of the same record, so give each record its own: `results/<order id>` rather than one `results/potassium` reused across days. Keep patient identifiers out of it, because references appear in receipts and in file paths.

A source keeps earlier answers reproducible by following two rules. It never gives a version an `availableAt` earlier than a cutoff it has already answered, and it never gives two versions of one reference the same `availableAt`. `csp.Source.add` refuses a version that would break the second rule.

## Files are read on demand

A snapshot lists each attachment by media type, size, and SHA-256 digest. The bytes stay in the source until the agent asks.

```python
pdf = csp.read(request, source, digest)
```

`read` repeats the selection for the same request. A file outside the snapshot gets the same `notFound` as a file that never existed, so the answer reveals nothing about records the caller cannot see.

## Record what the agent produced

```python
turn, digest = csp.turn(
    [receipt],
    [{"type": "note", "content": "Hold potassium supplements."}],
    producer={"model": "any-model"},
)
```

A turn names the receipts the agent was given, the files it read, and the items it produced. It has no `reference` or `version` until you save it.

## When the history has gaps

An empty result has two possible causes: the record was still pending, or the source lost an earlier version. A source declares how far its history is complete. If that does not reach `asOf`, CSP stops with `historyUnavailable` and returns no snapshot.

## Use your FHIR data

The core knows nothing about FHIR. A profile shipped in the same package maps FHIR R5 resources to items, including their times, patient, encounter, SMART scopes, and security labels.

```python
from csp import fhir

source = fhir.Server("https://fhir.example.org/r5", coverage)  # reads version history
snapshot, receipt = csp.query(
    {"asOf": "2026-01-01T10:00:00Z", "subject": "Patient/example"}, source
)
```

## Datasets

A CSP dataset is a history saved to disk: one item version per line, files stored by digest, and optional samples made of a request with an expected output or a recorded Turn.

```python
case.save("dataset/")
case = csp.Source("dataset/")
```

A sample stores the request and CSP computes its snapshot, so a sample cannot contain a record from after its own `asOf`. A reader can rerun the request, compare an output with the expected one or with a recorded Turn, and walk the items in order. See the [dataset format](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/docs/dataset.md).

## How CSP fits with what you already use

| Project | What it defines | With CSP |
| --- | --- | --- |
| [MCP](https://modelcontextprotocol.io) | How an agent calls tools | CSP ships as two MCP tools, `query_state` and `read_attachment` |
| [MedLog](https://medlogprotocol.ai) | A log of each model call | The snapshot hash identifies the input in the log entry |
| [MEDS](https://medical-event-data-standard.github.io) | Structured clinical events with one clock | CSP adds the availability clock, versions, files, and outputs |
| [FHIR](https://hl7.org/fhir/R5/) | Clinical resources and their exchange | A profile maps resources to items and exports a turn as `Provenance` |
| [OpenTelemetry](https://opentelemetry.io/docs/specs/semconv/gen-ai/) | Traces of model and agent calls | The snapshot hash goes on the span |

## Check an implementation

The contract is a set of JSON Schemas, and the repository carries synthetic cases with expected answers. A second implementation, written from the specification without importing the first, passes the same cases.

```sh
uv run pytest
```

## Documentation

- [Contract](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/docs/contract.md): every field of the request, snapshot, receipt, and turn.
- [Dataset format](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/docs/dataset.md): the layout on disk.
- [Conformance](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/docs/conformance.md): score your own implementation.

All data in this repository is synthetic.

## Contributing

See [CONTRIBUTING.md](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/CONTRIBUTING.md). Report vulnerabilities as described in [SECURITY.md](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/SECURITY.md).

## License

[Apache-2.0](https://github.com/Charcot-AI/clinical-state-protocol/blob/main/LICENSE). CSP is developed by [Charcot](https://charcot.ai).
