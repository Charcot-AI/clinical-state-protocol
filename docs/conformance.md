# Synthetic cases measure what a replay reveals and misses

The [visibility oracle](../conformance/oracle.py) is a small function that computes expected responses from the synthetic histories. Each case set is a directory in the [dataset layout](dataset.md): `items/` is the history and each line of `samples/` is one case. A `source.json` beside them, read only by the runner, holds what the case source declares beyond the dataset: extra coverage members and access rules. The [lab cases](../conformance/cases/lab/) cover release, amendments, retractions, restricted records, and incomplete history. The [imaging cases](../conformance/cases/imaging/) cover a preliminary report replaced by a final one after discharge, a document released at the same instant, the context filter, and the clinical window. Both go through the FHIR R5 profile, which applies their permissions and projections. The [wiki cases](../conformance/cases/wiki/) use no profile: pages with no subject, a withdrawal, a file with no content, a request with no cutoff, and a coverage that declares only its cut. The [file cases](../conformance/cases/files/) cover the [read](contract.md#a-read-returns-one-file-that-the-snapshot-lists): each case lists digests under `read` and whether each is `found`, over a history whose bytes are in `attachments/`. They cover a listed file, a file later than the cutoff, a file listed by a second item, a file outside the requested types, a file of a withdrawn item, a file of an item the caller may not read, a file no item lists, and a digest no file has. The [conformance tests](../tests/test_conformance.py) run them against the core, the second implementation, and the MCP binding, and require the same `notFound` for every file that is not returned. The scorer below checks Snapshots only.

## Run the scorer against a callable

From the repository root, [set up uv and the dependencies](../README.md#replay-the-lab-in-two-minutes). Run this smoke check to see the scorer's output with the oracle as the callable:

~~~sh
PYTHONPATH=src uv run python -m conformance.runner conformance.oracle:expected_response
~~~

The output starts with:

~~~text
{
  "leakageCases": 0,
  "recall": 1.0,
  "refusalCorrectness": 1.0,
  "passed": true,
~~~

This scores the oracle against itself. It shows how the runner works. The [runner tests](../tests/test_conformance.py) also feed it incorrect responses to check that it catches leaks, omissions, and partial responses.

To score your implementation, replace `conformance.oracle:expected_response` with its import path in `module:callable` form. The function takes `(request, source)` and returns a [Snapshot](contract.md#the-snapshot-holds-the-authorized-projection) or exactly `{"code": "historyUnavailable"}`. The second argument is synthetic fixture input: the item versions the caller may read and the declared coverage. The [runner usage notes](../conformance/USAGE.md) describe that input.

## Read the scores together

| Score | What the runner checks |
| --- | --- |
| `leakageCases` | Cases with unexpected item versions, duplicates, extra fields, wrong values, or response metadata. A non-refusal where the case requires an exact refusal also counts here. |
| `recall` | Fraction of expected items returned with all their expected fields and values. |
| `refusalCorrectness` | Fraction of cases that produce a schema-valid snapshot when coverage is complete or the exact refusal when it is incomplete. |

A pass requires zero leakage cases, full recall, full refusal correctness, and a valid response at the requested cutoff for every snapshot. The runner prints per-case results and exits with status 1 on failure. A pass covers this corpus. Live FHIR servers, receipts, and transport are outside its scope.
