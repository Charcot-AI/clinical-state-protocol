# Changelog

## Unreleased

- The Request carries `purpose`, a nonempty string that the source compares, in place of `purposeOfUse`. The FHIR profile writes it as a token, `system|code`, and keys `historical_types_by_purpose` and the `purposes` claim by the whole token.
- The Receipt `policy` is an object the source declares, with at least one member and none required. The FHIR sources still declare `historical` and `current`.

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
