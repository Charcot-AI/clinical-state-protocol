# Changelog

## Unreleased

- Two examples, `updates.py` and `langgraph_checkpoint.py`, and a README section on reading a result that arrives while the agent runs. The protocol version stays `0.2.0`.
- `csp.Source.add` takes `withdrawn=True` to add a version that withdraws the item.
- `csp.Source.add` raises `ValueError` for a version whose `availableAt` is the instant of another version of the same reference, so the history keeps its order and later queries are answered.

## 0.2.1

- The README uses full addresses for its logo and links, so they work on the PyPI page. The protocol version stays `0.2.0`.

## 0.2.0

- A dataset item may carry `availability`, `recorded` or `assumed`. `csp.json.availability` is optional: `assumed` marks the items that do not carry the member, and `recorded` is the same as no default. The Snapshot shows the member and the Receipt marks each assumed item.
- `counts` is optional in `csp.json`. When present, a reader checks items, attachments, and samples.
- An optional `coverage.jsonl` declares a cut per subject. `csp.json.cut` applies to the other subjects, and a request with no subject is answered under what every declaration shares: the earliest cut, the common types, and the overlap of the windows.
- A sample may hold a recorded `turn`. The `cohort` conformance cases cover these members.
- `docs/dataset.md` describes what a reader can do with a dataset instead of a list of uses.
- The Request carries `purpose`, a nonempty string that the source compares, in place of `purposeOfUse`. The FHIR profile writes it as a token, `system|code`, and keys `historical_types_by_purpose` and the `purposes` claim by the whole token.
- The Receipt `policy` is an object the source declares, with at least one member and none required. The FHIR sources still declare `historical` and `current`.

- Six integration examples in `examples/`, each run with `uv run examples/<file>.py`.
- The package installs with `uv sync` and `pip install`.

- A neutral core, separate from the FHIR R5 profile.
- Agent input and output: `csp.query`, `csp.read`, `csp.turn`, `csp.Source`, `csp.tree`, and `csp.text`.
- FHIR Provenance export in `csp.fhir`.
- A dataset layout, described in `docs/dataset.md`.

## 0.1.0

- Request, snapshot, and receipt schemas, with separate evidence and delivery digests.
- Point-in-time snapshot resolution and a synthetic replay conformance suite.
- A FHIR R5 history adapter and a read-only MCP adapter.
