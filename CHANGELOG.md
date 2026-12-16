# Changelog

## Unreleased

- A dataset item may carry `availability`, `recorded` or `assumed`. `csp.json.availability` is optional and gives the default for the items that do not carry it. The Snapshot shows the member and the Receipt marks each assumed item.
- `counts` is optional in `csp.json`. When present, a reader checks items, attachments, and samples.
- An optional `coverage.jsonl` declares a cut per subject. `csp.json.cut` applies to the other subjects, and a request with no subject is answered up to the earliest cut.
- A sample may hold a recorded `turn`. The `cohort` conformance cases cover these members.
- `docs/dataset.md` describes what a reader can do with a dataset instead of a list of uses.

## 0.2.0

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
