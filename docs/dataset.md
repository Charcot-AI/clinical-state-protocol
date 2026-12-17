# A dataset is a history written to disk

A CSP dataset is a directory that holds item versions, their files, and optionally samples. It stores no Snapshot: a reader computes each one with the [query](contract.md), so a sample cannot contain anything that became readable after its cutoff.

~~~text
dataset/
  README.md             dataset card, for people
  csp.json              protocol version, cut, and optionally profile, availability, counts
  coverage.jsonl        optional: one coverage declaration per subject
  items/*.jsonl         one item version per line
  attachments/<digest>  file bytes, named by their SHA-256
  samples/*.jsonl       optional: one request per line, with an expected output or a recorded Turn
~~~

Every `.jsonl` file is [JSON Lines](https://jsonlines.org/) in UTF-8. A reader takes the files of a directory in name order, so a large history can be split into several files. Grouping by patient or by encounter needs no folder: it is the `subject` and `context` of each item.

A dataset stores numbers as JSON values, not as the text a system printed: `2.00` and `2.0` are the same number, and a reader gets the same Snapshot digest from either.

## A reader can do three things with a dataset

- **Rerun a request.** `csp.query(sample["request"], source)` computes the Snapshot of a sample from the history, so the same sample always gives the same Snapshot digest.
- **Compare an output.** A sample can hold the expected `output`, the recorded `turn`, or both, to set beside what a new run produces.
- **Walk the items in order.** The items of a Snapshot, and of the history, come ordered by availability time, then reference, then version.

The format names no use. Auditing a past decision reruns the request of a recorded Turn and checks the Snapshot digest it names. An evaluation compares a new output with the expected one. Training reads requests with their outputs, or the items in order. A human reviewer reads the Snapshot beside the recorded Turn. Monitoring reruns stored requests after a source change and compares the digests. A simulation walks the samples of an episode one step at a time.

## `csp.json` declares what the history covers

| Field | Required? | Meaning |
| --- | --- | --- |
| `version` | Yes | Protocol version, `"0.2.0"`. |
| `profile` | No | URI of the profile that the item content follows. It is copied to each Snapshot. |
| `cut` | Yes | Date-time through which the history is complete. A request with a later `asOf` is refused with `historyUnavailable`. |
| `availability` | No | `recorded` or `assumed`. `assumed` marks every item that does not carry the member. `recorded` changes nothing: it is what an unmarked item means. |
| `counts` | No | An object with `items`, `attachments`, and `samples`: the number of item versions, of files in `attachments/`, and of samples. A reader refuses a dataset in which any of the three differs. |

## `coverage.jsonl` gives a subject its own cut

A cohort rarely ends at one instant for everyone. Each line of the optional `coverage.jsonl` is one coverage declaration in the [coverage shape of the contract](contract.md#the-receipt-separates-the-snapshot-from-delivered-bytes):

| Field | Required? | Meaning |
| --- | --- | --- |
| `subject` | Yes | The subject the line describes. Two lines for one subject are refused. |
| `cut` | Yes | Date-time through which the history of that subject is complete. |
| `types`, `window` | No | Limits of the coverage, as in the contract. `types` names each type once. |

~~~json
{"subject": "patients/a", "cut": "2026-01-03T00:00:00Z"}
{"subject": "patients/b", "cut": "2026-01-01T12:00:00Z"}
~~~

A request for a listed subject is answered under that line. A request for any other subject is answered under `csp.json.cut`. A dataset without the file has one cut, the one in `csp.json`.

A request with no `subject` reads every subject, so it is answered under what every declaration has in common:

| Member | What the source declares |
| --- | --- |
| `cut` | The earliest cut among `csp.json.cut` and the lines. |
| `types` | The types common to every line that declares `types`. A line without `types`, and `csp.json`, do not restrict. Omitted when no line declares it. |
| `window` | The overlap of every declared window: the latest `start` and the earliest `end`. Omitted when no line declares it. |

The declaration carries no `subject`, and the request must stay inside it as inside any coverage: when a line declares `types` the request names its `types`, and when a line declares `window` the request names a `validTime` interval. When the lines have no type in common, or their windows do not overlap, nothing is covered for every subject: the source declares an empty `types` list or a window whose `start` is not before its `end`, no request stays inside either, and every request with no `subject` is refused with `historyUnavailable`. Such a declaration never reaches a Receipt.

## Items and attachments are the history

Each line of `items/*.jsonl` is one item version in the [item shape of the contract](contract.md#the-snapshot-holds-the-authorized-projection), including withdrawals.

An item may carry `availability`: `recorded` when the source recorded its `availableAt`, `assumed` when a conversion derived it, for instance by copying the valid time. Any other value is refused. An item without the member is `assumed` when `csp.json.availability` says so, and `recorded` otherwise: a default of `recorded` is the same as no default, and gives the same Snapshot digest. The Snapshot shows the member on each item that states it and on each item the default marks `assumed`, and the Receipt marks each `assumed` item. An assumed time does not support the visibility guarantee: nothing shows that the item was readable at its `availableAt`.

A file in `attachments/` is named by the lowercase hexadecimal SHA-256 of its bytes, the `digest` of the attachment descriptors that list it. An item may describe a file whose bytes the dataset does not hold.

## A sample is a request and, when known, what answered it

| Field | Required? | Meaning |
| --- | --- | --- |
| `request` | Yes | A [Request](contract.md#the-request-sets-the-cutoff-and-the-view). |
| `output` | No | The expected output, as items without `reference`, `version`, and `availableAt`. |
| `turn` | No | A recorded [Turn](contract.md#the-turn-links-what-was-received-to-what-was-produced). Its `input` names the digest of the Snapshot that the request returns from this dataset. |

A sample accepts extra fields, such as an `id`. An episode with several steps is a sequence of samples, one per step, and the author groups them with an extra field of their choice, such as `episode`.

## The reference source opens and writes this layout

The in-memory source and the dataset are the same thing. Only `reference` is required by `add`. Without `available_at` the version is available from the instant it is added, and without `version` the version is the hash of the whole item, so a corrected time or a return to earlier content is a new version. `withdrawn=True` adds a version that withdraws the item. `add` raises `ValueError` for a version whose `availableAt` is the instant of another version of the same reference.

~~~python
import csp

case = csp.Source()
case.add("notes/admission", text="Chest pain for two hours.")
case.add("exams/chest-ct", file="chest-ct.pdf", valid_time="2026-01-01T14:00:00Z")
case.availability = "assumed"
case.coverage.append({"subject": "patients/a", "cut": "2026-01-03T00:00:00Z"})
case.save("dataset/")

snapshot, receipt = csp.query({"asOf": "2026-01-01T16:00:00Z"}, csp.Source("dataset/"))
~~~

`csp.text(snapshot)` returns a short index of the Snapshot for a prompt. `csp.tree(snapshot, source)` returns the Snapshot as a mapping from path to content: a `README.md` with that index, one file per item content, and one per attachment the source holds. Every path is under one prefix, `/clinical/` by default. Both are pure functions that return values. The caller decides where the values go in its agent.

`availability` and `coverage` are plain attributes: the dataset default and the list of coverage declarations. `add` takes `availability` for one item. `save` writes `counts`, and writes `coverage.jsonl` when the list is not empty.

## Neighboring formats

- [MEDS](https://github.com/Medical-Event-Data-Standard/meds#philosophy) models a record as rows of subject, time, and code, and its label schema names a `subject_id` and a `prediction_time`, which is the `asOf` of a Request. It keeps one time per row; this layout adds the availability time, versions, files, and outputs.
- The [OMOP Common Data Model](https://ohdsi.github.io/CommonDataModel/) standardizes the structure and content of observational data, with standardized vocabularies. This layout standardizes neither: item content follows the declared profile.
- [MIMIC-IV on FHIR](https://physionet.org/content/mimic-iv-fhir/2.1/) is MIMIC-IV and MIMIC-IV-ED converted to FHIR resources and distributed as NDJSON. It is a history in one profile, with no requests.
- [EHRSHOT](https://github.com/som-shahlab/ehrshot-benchmark) is a benchmark of longitudinal records of 6,739 patients with 15 classification tasks, also distributed in a MEDS-compatible version. Its tasks are fixed; a sample here carries its own request.
- [Croissant](https://docs.mlcommons.org/croissant/docs/croissant-spec.html) is a metadata format that describes the resources and record sets of a machine-learning dataset, and a [Hugging Face dataset card](https://huggingface.co/docs/hub/datasets-cards) is the `README.md` of a dataset repository with YAML metadata. Both describe a dataset from outside and can describe this layout.
