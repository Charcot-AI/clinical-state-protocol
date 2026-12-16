# Changelog

## Unreleased

- Six integration examples in `examples/`, each run with `uv run examples/<file>.py`.
- The package installs with `uv sync` and `pip install`; `PYTHONPATH=src` is no longer needed.

## 0.2.0

- A neutral core, separate from the FHIR R5 profile.
- Agent input and output: `csp.query`, `csp.read`, `csp.turn`, `csp.Source`, `csp.tree`, and `csp.text`.
- FHIR Provenance export in `csp.fhir`.
- A dataset layout, described in `docs/dataset.md`.

## 0.1.0

- Request, snapshot, and receipt schemas, with separate evidence and delivery digests.
- Point-in-time snapshot resolution and a synthetic replay conformance suite.
- A FHIR R5 history adapter and a read-only MCP adapter.
