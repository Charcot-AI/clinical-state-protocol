# Run the conformance cases

```sh
PYTHONPATH=src uv run python -m conformance.runner my_adapter:replay
```

Put the adapter module on the Python import path. Its callable takes two JSON
objects, `replay(request, source)`, and returns a protocol `Snapshot` object
or exactly `{"code": "historyUnavailable"}`. No credentials are needed. The
runner prints a JSON score and exits with status 1 when a check fails.

The request follows the published schema. Some cases set `context`, `types`
or `validTime`; the adapter must apply them. The second argument is synthetic
source data, not another protocol object: `history` is a list of item versions
in Snapshot shape that the caller may read, already projected, and `coverage`
is what the source declares, with at least its `cut`. `profile`, when present,
goes to the Snapshot. `now` is the query instant for a request with no `asOf`.
The adapter does not receive the handwritten expectations. This corpus does
not exercise transport, receipts, or live FHIR servers.

* `leakageCases` counts cases returning unexpected item versions, fields,
  values, or response metadata.
* `recall` is the fraction of expected items returned with all their expected
  fields and values.
* `refusalCorrectness` is the fraction of cases that return a snapshot when
  the history answers the request and the exact refusal when it does not.

## Turn cases

`conformance/turns.json` is separate from the replay cases. Each `valid` entry
holds a Turn as the original JSON text and the digest of that text: SHA-256
of its `csp-jcs-v1` form. Hash the text as written, because a parser that
turns `2.00` into `2` changes the digest. Each `invalid` entry holds a Turn
that the Turn schema rejects. `conformance/second/turn.py` computes the
digests without the `csp` package.

The Turn cases are not a [dataset](../docs/dataset.md). A sample is a request
over a history with an expected output; a Turn case has neither a request nor
a history, half of the cases are Turns that must be rejected, and the digest
is defined over the text as written, which a JSON Lines reader does not keep.
