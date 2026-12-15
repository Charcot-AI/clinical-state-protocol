<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/charcot-horizontal-white.svg">
    <img src="docs/assets/charcot-horizontal-violet.svg" width="320" alt="Charcot">
  </picture>
</p>

# Clinical State Protocol

Evaluating a clinical AI agent starts with knowing what information it had when it made a decision. Two agents working with the same patient’s chart may see different information. What each can see depends on the task, when it takes place, and what the agent is allowed to read.

For example, an agent helping a nurse assess a patient on arrival may have the patient’s symptoms and vital signs. By the time another agent helps write the discharge summary, the chart may also include imaging reports and the care team’s notes.

The Clinical State Protocol (CSP) defines how to capture this **clinical context** for a single decision. A **snapshot** contains the parts of the chart available and permitted for that task, in [FHIR R5](https://hl7.org/fhir/R5/) format. A **receipt** records what the application sent. Researchers can use the two to compare the information agents received across runs.

## What could the agent see at 10:00?

A lab collects a blood sample at 09:00 and releases the result at 11:00. The result describes the patient’s blood at 09:00. If we give it to an agent evaluating the case at 10:00, we give the agent information from the future. Researchers call this **temporal leakage**.

| Question | Answer | Term |
| --- | --- | --- |
| When did the measurement apply to the patient? | 09:00, when the lab collected the sample | Valid time |
| When could the agent first see the result? | 11:00, when the lab released it in this system | Availability time |

To replay a decision, set `asOf` to the time of that decision. At 10:00 the agent can see the order for the test. At 11:00 it can see both the order and the result.

## Replay the lab in two minutes

The example sends the same **request** twice, changing only `asOf`. Look for `ServiceRequest` (the order) in both snapshots and `Observation` (the result) only in the second. The `/_history/1` suffix in each receipt identifies version 1 of that record.

From the repository root, run the following with [uv](https://docs.astral.sh/uv/) installed. The example uses synthetic data and needs no clinical server or credentials. The local query expects authorized, projected input. The example supplies just the lab order and result, with a coverage record that confirms the history through both cutoffs.

~~~sh
uv sync
PYTHONPATH=src uv run python - <<'PY'
import json
from pathlib import Path

from csp.core.as_of import query
from csp.core.receipt import build_receipt

lab = json.loads(Path("examples/lab.json").read_text())
released = lab["atRelease"]
versions = []
for item in released["snapshot"]["evidence"]:
    resource = item["resource"]
    resource["meta"]["lastUpdated"] = item["availableAt"]
    if resource["resourceType"] == "ServiceRequest":
        resource["occurrenceDateTime"] = item["validTime"]
    versions.append(resource)

metadata = released["receipt"]
coverage = {**metadata["coverage"], "patient": released["request"]["patient"]}
for name in ("beforeRelease", "atRelease"):
    request = lab[name]["request"]
    snapshot = query(request, versions, coverage=coverage)
    payload = json.dumps(snapshot).encode("utf-8")
    receipt = build_receipt(
        payload,
        payload,
        policy=metadata["policy"],
        projection=metadata["projection"],
        coverage=metadata["coverage"],
        delivery=metadata["delivery"],
    )
    print(request["asOf"], ", ".join(item["reference"] for item in snapshot["evidence"]))
    print("  receipt:", ", ".join(
        f'{item["reference"]}/_history/{item["version"]}' for item in receipt["artifacts"]
    ))
PY
~~~

Output from the replay:

~~~text
2026-01-01T10:00:00Z ServiceRequest/lab-order
  receipt: ServiceRequest/lab-order/_history/1
2026-01-01T11:00:00Z ServiceRequest/lab-order, Observation/lab-result
  receipt: ServiceRequest/lab-order/_history/1, Observation/lab-result/_history/1
~~~

## What if the history is incomplete?

An empty search today cannot tell us whether the result was still pending or an earlier version is missing. If the source cannot establish what was available, CSP requires the replay to stop with `historyUnavailable`. The [replay guide](docs/replay.md) explains how to check the history and whose permissions apply.

## Try the adapters

The [HAPI FHIR example](tests/test_hapi_integration.py) reads version history from a disposable FHIR R5 server. The [Model Context Protocol (MCP) example](tests/test_mcp_adapter.py) calls a read-only tool with an in-memory chart. Both use synthetic data. See [how to run each example](docs/resolvers.md#run-the-adapter-examples).

## Continue with the guide you need

- [Concepts](docs/replay.md): tell a result that was still pending from a gap in the source history.
- [JSON contract](docs/contract.md): build a request and read the snapshot and receipt fields.
- [Conformance](docs/conformance.md): score a replay against synthetic cases.
- [Resolvers](docs/resolvers.md): choose an implementation and see what agreement can show.

[Apache-2.0 license](LICENSE).
