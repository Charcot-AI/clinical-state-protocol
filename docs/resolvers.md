# Two resolvers check the same lab replay

A **resolver** turns a request and version history into a snapshot. The repository has two Python implementations with different inputs.

| Implementation | What it expects | What it does |
| --- | --- | --- |
| [Reference query](../src/csp/core/as_of.py), `csp.core.as_of.query` | A validated request, authorized and projected FHIR resources, and a trusted coverage manifest. | Computes availability from FHIR timestamps for the synthetic channel. Selects versions as of the cutoff and applies the clinical window. Authorization and projection happen upstream. |
| [Separate resolver](../src/csp_independent/resolver.py), `csp_independent.resolve` | Versioned records with explicit availability, a coverage manifest, historical and current access contexts, and projection rules. | Selects versions as of the cutoff, checks both supplied access contexts, and applies the projection. It does not import the reference resolver. |

Both produce snapshots. The [receipt builder](../src/csp/core/receipt.py) runs separately on snapshot JSON and the delivered bytes. The receipt is unsigned. Its hashes let you compare evidence and payloads, but cannot tell you who issued it.

## Run the adapter examples

From the repository root, run the example that matches your question. Each uses the reference query.

**Can an agent request a snapshot through a tool?** The [Model Context Protocol adapter](../src/csp/adapters/mcp/adapter.py) exposes one read-only tool, `query_clinical_state`. The tests use an in-memory chart and synthetic credentials. They compare the snapshot and its evidence hash with a direct call to the library.

```sh
uv run pytest -q tests/test_mcp_adapter.py
```

**Can the library reconstruct a snapshot from a FHIR server?** The [HAPI FHIR adapter](../src/csp/stores/fhir/hapi.py) reads resource versions from `_history`. The caller must also supply evidence of which records and dates the server retains. A list of versions alone cannot establish that none are missing.

With Docker running and `HAPI_FHIR_BASE_URL` unset, this test starts a disposable R5 server, writes synthetic records, and compares the snapshots with the local query. The adapter itself only reads records.

```sh
CSP_RUN_HAPI_INTEGRATION=1 uv run pytest -q tests/test_hapi_integration.py
```

These are separate tests. Neither runs an MCP client against the HAPI server.

## Agreement on shared cases shows consistency

The [reference tests](../tests/test_as_of.py) and [separate resolver tests](../tests/test_independent_resolver.py) both check the synthetic lab case. Before release they expect the order alone. At release they expect the result as well. Agreement supports consistency on the cases exercised.

Both implementations live in the same repository and use the same contract and synthetic lab data. They can share assumptions and miss the same cases. These checks do not establish interoperability with independently developed systems. To compare a new implementation, run it against the [conformance cases](conformance.md).
