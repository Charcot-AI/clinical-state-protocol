# A dataset is a history written to disk

A CSP dataset is a directory that holds item versions, their files, and optionally samples. It stores no Snapshot: a reader computes each one with the [query](contract.md), so a sample cannot contain anything that became readable after its cutoff.

~~~text
dataset/
  README.md             dataset card, for people
  csp.json              protocol version, profile, cut, counts, availability
  items/*.jsonl         one item version per line
  attachments/<digest>  file bytes, named by their SHA-256
  samples/*.jsonl       optional: one request per line, with the expected output
~~~

Every `.jsonl` file is [JSON Lines](https://jsonlines.org/) in UTF-8. A reader takes the files of a directory in name order, so a large history can be split into several files. Grouping by patient or by encounter needs no folder: it is the `subject` and `context` of each item.

## `csp.json` declares what the history covers

| Field | Required? | Meaning |
| --- | --- | --- |
| `version` | Yes | Protocol version, `"0.2.0"`. |
| `profile` | No | URI of the profile that the item content follows. It is copied to each Snapshot. |
| `cut` | Yes | Date-time through which the history is complete. A request with a later `asOf` is refused with `historyUnavailable`. |
| `availability` | Yes | `recorded` when the source recorded each `availableAt`. `assumed` when a conversion copied it from the valid time. |
| `counts.items`, `counts.attachments`, `counts.samples` | Yes | Number of item versions, of files in `attachments/`, and of samples. A reader refuses a dataset whose item or sample count differs. |

An `assumed` dataset does not support the visibility guarantee: it cannot show that an item was readable at its `availableAt`.

## Items and attachments are the history

Each line of `items/*.jsonl` is one item version in the [item shape of the contract](contract.md#the-snapshot-holds-the-authorized-projection), including withdrawals. A file in `attachments/` is named by the lowercase hexadecimal SHA-256 of its bytes, the `digest` of the attachment descriptors that list it. An item may describe a file whose bytes the dataset does not hold.

## A sample is a request and, when known, the expected output

| Field | Required? | Meaning |
| --- | --- | --- |
| `request` | Yes | A [Request](contract.md#the-request-sets-the-cutoff-and-the-view). |
| `output` | No | The expected output, as items without `reference`, `version`, and `availableAt`. |

A sample accepts extra fields, such as an `id` or the `snapshotDigest` a reader should obtain.

| Use | What is read |
| --- | --- |
| Inference | The history and a request. |
| Evaluation | Samples with an expected output. |
| Fine-tuning | Samples with the output of a turn. |
| Pretraining | Items in time order, with their files. |
| Reinforcement learning | A sample is the initial state of an episode. The trajectory is kept in another format and linked by the snapshot digest. |

## The reference source opens and writes this layout

The in-memory source and the dataset are the same thing. Only `reference` is required by `add`. Without `available_at` the version is available from the instant it is added, and without `version` the version is the hash of the whole item, so a corrected time or a return to earlier content is a new version.

~~~python
import csp

case = csp.Source()
case.add("notes/admission", text="Chest pain for two hours.")
case.add("exams/chest-ct", file="chest-ct.pdf", valid_time="2026-01-01T14:00:00Z")
case.save("dataset/")

snapshot, receipt = csp.query({"asOf": "2026-01-01T16:00:00Z"}, csp.Source("dataset/"))
~~~

`csp.text(snapshot)` returns a short index of the Snapshot for a prompt. `csp.tree(snapshot, source)` returns the Snapshot as a mapping from path to content: a `README.md` with that index, one file per item content, and one per attachment the source holds. Every path is under one prefix, `/clinical/` by default. Both are pure functions that return values. The caller decides where the values go in its agent.

## MEDS covers one clock; this layout adds the second

[MEDS](https://medical-event-data-standard.github.io/) standardizes structured events with one clock and defines a sample as a subject and a prediction time, which is the `asOf` of a Request. This layout is complementary. It adds the availability clock, versions, files, and outputs.
