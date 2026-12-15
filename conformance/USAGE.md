# Run the conformance cases

```sh
uv run python -m conformance.runner my_adapter:replay
```

Put the adapter module on the Python import path. Its callable takes two JSON
objects, `replay(request, source)`, and returns a protocol `Snapshot` object
or exactly `{"code": "historyUnavailable"}`. No credentials are needed. The
runner prints a JSON score and exits with status 1 when a check fails.

The request follows the published schema. Some cases set `encounter` or `validTime`;
the adapter must apply them. The second argument is synthetic
source data, not another protocol object: `history` contains versioned evidence
entries in Snapshot shape, `historyComplete` indicates proven coverage, and
`historicalScopeByPurpose` and `currentScope` list permitted resource types
before intersection. `projections` maps fixture profile IDs to allowed
top-level resource fields. The adapter does not receive the handwritten
expectations. This corpus does not exercise transport, receipts, or live FHIR
authorization.

* `leakageCases` counts cases returning unexpected evidence versions, fields,
  values, or response metadata. The restricted-report pair must also return
  identical responses with and without the report.
* `recall` is the fraction of expected evidence entries returned with all their
  expected fields and values.
* `refusalCorrectness` is the fraction of cases that return a snapshot when
  history is complete and the exact refusal when it is not.
