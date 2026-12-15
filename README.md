<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/charcot-horizontal-white.svg">
    <img src="docs/assets/charcot-horizontal-violet.svg" width="320" alt="Charcot">
  </picture>
</p>

# Clinical State Protocol

A lab collects a sample at 09:00. A software agent makes a decision at 10:00. The lab releases the result at 11:00. When you replay the 10:00 decision, you should see the authorized order, which was already visible. The result stays out. The Clinical State Protocol (CSP) uses [FHIR R5](https://hl7.org/fhir/R5/) resources, such as an `Observation` for a lab result, to reconstruct what the agent could have seen and record what the replay delivered.

## A result has two clocks

| Clock | Question it answers | Lab example |
| --- | --- | --- |
| Valid time | When did the result apply clinically? | The sample was collected at 09:00. The FHIR `Observation` records this in `effective[x]`, here `effectiveDateTime`. |
| Availability time | When could the agent see this version in its source channel? | The lab released the result at 11:00. In this example, `issued` records release. The server's `meta.lastUpdated` records when it last updated the version. |

The **as-of** cutoff is the decision time. A version whose availability equals the cutoff can qualify.

## Replay the lab in two minutes

A **Request** names the patient, cutoff, and view to return. A **Snapshot** holds the selected evidence. A **Receipt** records the evidence versions and hashes, which are fingerprints of the evidence and delivered bytes.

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

## A strict replay needs proven history

The cutoff excludes later versions. The protocol also requires permission both at the decision time and at replay time. If the source cannot establish which versions were available, strict replay refuses with `historyUnavailable`. The receipt hashes let you compare the selected evidence and the bytes delivered. The receipt is unsigned and does not authenticate its issuer.

The repository demonstrates these rules with synthetic data. The HAPI FHIR history adapter and Model Context Protocol (MCP) adapter are planned.

## Continue with the guide you need

- [Concepts](docs/replay.md): tell a result that was still pending from a gap in the source history.
- [JSON contract](docs/contract.md): build a request and read the snapshot and receipt fields.
- [Conformance](docs/conformance.md): score a replay against synthetic cases.
- [Resolvers](docs/resolvers.md): choose an implementation and see what agreement can show.

[Apache-2.0 license](LICENSE).
