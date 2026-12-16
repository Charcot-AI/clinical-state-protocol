# Two resolvers check the same lab replay

A **resolver** turns a request and version history into a snapshot. The repository has two Python implementations. Both read item versions that a source has already authorized and projected, with the coverage the source declares.

| Implementation | What it does |
| --- | --- |
| [Reference core](../src/csp/core.py), `csp.query` | Selects versions as of the cutoff, applies the request filters, orders the items, and builds the receipt. It uses the standard library alone and reads the envelope, never the content. |
| [Second resolver](../conformance/second/resolver.py), `conformance.second.resolver.replay` | Selects, filters, and orders the same way. It lives outside the installed package and does not import it. |

The [FHIR R5 profile](../src/csp/fhir.py) turns resource versions into item versions and applies permissions and projection before either resolver runs. The [receipt builder](../src/csp/receipt.py) hashes the snapshot JSON and, when a transport declares a delivery, the delivered bytes. The receipt is unsigned. Its hashes let you compare snapshots and payloads, but cannot tell you who issued it.

## Run the adapter examples

From the repository root, run the example that matches your question. Each uses the reference query.

**Can an agent request a snapshot through a tool?** The [Model Context Protocol binding](../src/csp/mcp.py) exposes one read-only tool, `query_state`. The tests use an in-memory chart and synthetic credentials. They compare the snapshot and its digest with a direct call to the library.

```sh
uv run pytest -q tests/test_mcp.py
```

**Can the library reconstruct a snapshot from a FHIR server?** The [FHIR server source](../src/csp/fhir.py) reads resource versions from `_history`. The caller must also declare which records and dates the server retains. A list of versions alone cannot establish that none are missing.

With Docker running and `HAPI_FHIR_BASE_URL` unset, this test starts a disposable R5 server, writes synthetic records, and compares the snapshots with the same versions held in memory. The source itself only reads records.

```sh
CSP_RUN_HAPI_INTEGRATION=1 uv run pytest -q tests/test_fhir_integration.py
```

These are separate tests. Neither runs an MCP client against the HAPI server.

## Agreement on shared cases shows consistency

One [parametrized test](../tests/test_conformance.py) runs every conformance case against the reference core, the second resolver, and the MCP binding. Agreement supports consistency on the cases exercised.

Both implementations live in the same repository and use the same contract and synthetic data. They can share assumptions and miss the same cases. These checks do not establish interoperability with independently developed systems. To compare a new implementation, run it against the [conformance cases](conformance.md).
