# Synthetic cases check an implementation

Each case set is a directory in the [dataset layout](dataset.md): `items/` is the history and each line of `samples/` is one case. A `source.json` beside them, read only by the runner, holds what the case source declares beyond the dataset: extra coverage members and access rules. All data is synthetic.

| Case set | Profile | What it covers |
| --- | --- | --- |
| [lab](../conformance/cases/lab/) | FHIR R5 | Release, amendments, retractions, restricted records, projections, and incomplete history. |
| [imaging](../conformance/cases/imaging/) | FHIR R5 | A preliminary report replaced by a final one after discharge, a document released at the same instant, the context filter, and the clinical window. |
| [wiki](../conformance/cases/wiki/) | None | Pages with no subject, a withdrawal, a file with no content, a request with no cutoff, and a coverage that declares only its cut. |
| [cohort](../conformance/cases/cohort/) | None | A cut per subject in `coverage.jsonl`, a subject the file does not list, requests with no subject inside and outside the types every subject covers, assumed availability times with one recorded item, and a sample that holds a recorded Turn. |
| [files](../conformance/cases/files/) | None | The [read](contract.md#a-read-returns-one-file-that-the-snapshot-lists): a listed file, a file later than the cutoff, a file listed by a second item, a file outside the requested types, a file of a withdrawn item, a file of an item the caller may not read, a file no item lists, and a digest no file has. |

The [test oracle](../conformance/oracle.py) is a small function that computes the expected response of each case.

## Run the scorer against a callable

From the repository root, install the dependencies with `uv sync`. This smoke check scores the oracle against itself, to show the output:

~~~sh
uv run python -m conformance.runner conformance.oracle:expected_response
~~~

The output starts with:

~~~text
{
  "leakageCases": 0,
  "recall": 1.0,
  "refusalCorrectness": 1.0,
  "passed": true,
~~~

To score your implementation, put its module on the Python import path and replace `conformance.oracle:expected_response` with its path in `module:callable` form. The callable takes two JSON objects, `(request, source)`, and returns a [Snapshot](contract.md#the-snapshot-holds-the-authorized-projection) or exactly `{"code": "historyUnavailable"}`. No credentials are needed.

The request follows the [Request schema](../src/csp/schemas/request.schema.json). The second argument is synthetic source data, not a protocol object:

| Member | Meaning |
| --- | --- |
| `history` | The item versions the caller may read, already projected, in Snapshot item shape. |
| `coverage` | What the source declares, with at least its `cut`. |
| `profile` | When present, the URI to copy to the Snapshot. |
| `now` | The query instant for a request with no `asOf`. |
| `files` | When present, file bytes in base64, by digest. The scorer does not read them. |

The callable does not receive the expected answers.

## Read the scores together

| Score | What the runner checks |
| --- | --- |
| `leakageCases` | Cases with unexpected item versions, duplicates, extra fields, wrong values, wrong order, or response metadata. An answer where the case requires a refusal also counts here. |
| `recall` | Fraction of expected items returned with all their expected fields and values. |
| `refusalCorrectness` | Fraction of cases that return a schema-valid Snapshot when the history answers the request and the exact refusal when it does not. |

A pass requires zero leakage cases, full recall, full refusal correctness, and a valid response at the requested cutoff for every Snapshot. The runner prints per-case results and exits with status 1 on failure. The scorer checks Snapshots only: reads, Receipts, transport, and live FHIR servers are outside it.

## Turn cases check the digest

[`conformance/turns.json`](../conformance/turns.json) is separate from the scorer. Each `valid` entry holds a [Turn](contract.md#the-turn-links-what-was-received-to-what-was-produced) as the original JSON text and its digest: SHA-256 of the `csp-jcs-v1` form of that text. Hash the text as written, because a parser that turns `2.00` into `2` changes the digest. Each `invalid` entry holds a Turn that the Turn schema rejects.

The Turn cases are not a dataset. A Turn case has neither a request nor a history, and a JSON Lines reader does not keep the text as written.

## The tests run three implementations on the same cases

One [parametrized test](../tests/test_conformance.py) runs every case, reads included, against three implementations and requires the same answer from each:

| Implementation | What it is |
| --- | --- |
| [Reference core](../src/csp/core.py), `csp.query` and `csp.read` | Standard library only. It reads the envelope, never the content. |
| [Second implementation](../conformance/second/) | Written apart from the package, which it does not import. It also hashes the Turn cases. |
| [MCP binding](../src/csp/mcp.py), `query_state` and `read_attachment` | The reference core behind two read-only tools, called in memory with synthetic credentials. |

The same file feeds the runner incorrect responses, to check that it catches leaks, omissions, wrong order, and partial responses.

The [FHIR server source](../src/csp/fhir.py) has a separate test against a real server. With Docker running, it starts a disposable FHIR R5 server, writes synthetic records, and compares the Snapshots with the same versions held in memory:

~~~sh
CSP_RUN_HAPI_INTEGRATION=1 uv run pytest -q tests/test_fhir_integration.py
~~~

Agreement shows consistency on the cases exercised. The implementations share one repository, one contract, and one set of cases, so they can share an assumption and miss the same case. It does not establish interoperability with systems developed elsewhere.
