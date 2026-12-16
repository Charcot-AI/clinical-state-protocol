# Four JSON objects carry the protocol

The JSON Schemas are the contract. The envelopes are neutral: an **item** is one version of anything a caller can read, such as a clinical record, a wiki page, or a note in an agent's memory. A **profile** maps one domain onto the envelope; the [FHIR R5 profile](#the-fhir-r5-profile-fills-the-envelope) is the first. At the root of each object, `version` is `"0.2.0"` and `asOf` is a date-time. Every date-time carries seconds and a timezone. Paths with `[]` describe fields on each array entry. A nested requirement applies when its parent is present.

## Two clocks decide what a Snapshot holds

A lab collects a sample at 09:00 and releases the result at 11:00. The **valid time** (`validTime`) is 09:00, when the measurement applies. The **availability time** (`availableAt`) is 11:00, when a caller could first read it. The cutoff `asOf` is compared with `availableAt` only: a query at 10:00 returns the order and not the result, and a query at 11:00 returns both. If the lab corrects the value at noon, the query at 11:00 still returns the first version.

The absence of the result at 10:00 means something only when the source can show that its history is complete. A source declares that as its **coverage**: the `cut` through which it can reconstruct versions, releases, and withdrawals. When the coverage does not reach the request, the query refuses with `historyUnavailable`. It never returns a partial Snapshot or the state of today.

## The Request sets the cutoff and the view

[Request schema](../src/csp/schemas/request.schema.json)

No field is required: `{}` asks for everything the caller can read now. The Request rejects unknown fields, so a misspelled filter is an error and is never ignored.

| Field | Required? | Meaning |
| --- | --- | --- |
| `version` | No | Protocol version. |
| `asOf` | No | Decision cutoff. When absent, the instant of the query is used and written to the Snapshot. |
| `subject` | No | Whom or what the items are about, such as `Patient/example`. Compared as an exact string. |
| `context` | No | The setting the items belong to, such as `Encounter/example`. Compared as an exact string. |
| `types` | No | Nonempty list of unique, nonempty item types. An item without a `type` does not match. |
| `validTime` | No | Window over the time the items apply to. An item without a `validTime` does not match. |
| `validTime.start`, `validTime.end` | Yes | Date-times for the inclusive start and exclusive end. |
| `purpose` | No | Reason for access, a nonempty string. The core does not read it; the source compares it as an exact string and decides whether to require it. |
| `projection` | No | View of the items to return. The source decides whether to require it. |
| `projection.id`, `projection.version` | Yes | Nonempty projection identifier and version. |

## The Snapshot holds the authorized projection

[Snapshot schema](../src/csp/schemas/snapshot.schema.json)

| Field | Required? | Meaning |
| --- | --- | --- |
| `version`, `asOf` | Yes | Protocol version and decision cutoff. |
| `profile` | No | URI of the profile that the items follow. |
| `items` | Yes | Selected items before transport truncation, in the order below. The array can be empty. |
| `items[].reference`, `items[].version` | Yes | Nonempty source reference and version identifier. |
| `items[].availableAt` | Yes | Date-time when that version became readable in the source channel. |
| `items[].availability` | No | `recorded` when the source recorded `availableAt`, `assumed` when it derived it. Absent means `recorded`. |
| `items[].type` | No | Nonempty item type. |
| `items[].subject`, `items[].context` | No | Nonempty strings matched by the request fields of the same name. |
| `items[].validTime` | No | Date-time or interval the item applies to, when known. |
| `items[].validTime.start`, `items[].validTime.end` | Yes, for an interval | Date-time boundaries. |
| `items[].content` | No | The projected content, as any JSON value. |
| `items[].attachments` | No | Descriptors of files that belong to the item. An item may have attachments and no content. |
| `items[].attachments[].mediaType`, `items[].attachments[].size`, `items[].attachments[].digest` | Yes | Media type, size in bytes, and SHA-256 of the file. |
| `items[].withdrawn` | No | `true` marks a version that retracts the item. It appears in a history and never in a Snapshot. |

A history is a list of item versions in this same shape. The Snapshot holds, for each reference, the version most recently available at the cutoff, unless that version is withdrawn. Items are ordered by `availableAt` as an instant, then by `reference`, then by `version`, both compared as exact strings. The list reads in the order the items became available, and two implementations that select the same versions produce the same `snapshotDigest`.

The query stops with `historyUnavailable` when the source's coverage cut is earlier than the cutoff, when the request falls outside a limit the coverage declares, when a version lacks `reference`, `version`, or `availableAt`, when a version repeats, or when two versions of one reference share an `availableAt`.

## A read returns one file that the Snapshot lists

The Snapshot describes files and never carries their bytes. A second operation, **read**, takes the same Request plus the `digest` of a file and returns its bytes.

The read runs the selection again for that Request. It returns the bytes only when an attachment of an item in the resulting Snapshot has that `digest`, so a file is read under the same cutoff, filters, and permissions as the item that lists it. When two items list the same file, one of them in the Snapshot is enough. The bytes returned hash to the `digest` and have the described `size`.

Every other read gets the same refusal, `notFound`, with no detail: a digest no file has, a file held by the source and listed by no item of this Snapshot, a file that became available after the cutoff, a file of a withdrawn or replaced version, and a file the caller may not read. The refusal cannot tell these apart, so it does not reveal that a file exists. A Request that the query refuses with `historyUnavailable` gets that same refusal from the read.

In Python, `csp.read(request, source, digest, *, now=None)` returns `bytes` or raises `csp.NotFound`, a `LookupError` whose `code` is `"notFound"`. A source serves files through `open(digest)`, which returns the bytes of the file with that SHA-256 hexadecimal digest. The core calls `open` only for a digest the Snapshot lists. Over MCP, the tool `read_attachment` sits next to `query_state`. Its arguments are `request`, a Request, and `digest`. It returns the file as an embedded resource with the media type of its descriptor, or exactly `{"code": "notFound"}`.

## The Receipt separates the snapshot from delivered bytes

[Receipt schema](../src/csp/schemas/receipt.schema.json)

| Field | Required? | Meaning |
| --- | --- | --- |
| `version`, `asOf` | Yes | Protocol version and decision cutoff. |
| `canonicalization` | Yes | The literal `"csp-jcs-v1"`. |
| `snapshotDigest` | Yes | SHA-256 of the canonical snapshot before transport truncation. |
| `items` | Yes | Records of the included versions, in snapshot order. The array can be empty. |
| `items[].reference`, `items[].version` | Yes | Nonempty source reference and version identifier. |
| `items[].digest` | Yes | SHA-256 of the canonical `content` and `attachments` of the item. |
| `items[].availability` | No | The literal `"assumed"`, on the record of an item whose `availableAt` the source assumed. The record of a recorded item omits it. |
| `policy` | No | Permission rules the source applied. An object with at least one member; the source chooses the members, such as `{"rules": "7"}`. |
| `projection` | No | Projection the source applied. |
| `projection.id`, `projection.version` | Yes | Nonempty projection identifier and version. |
| `coverage` | No | The history coverage the source declared. |
| `coverage.cut` | Yes | Date-time through which the source can reconstruct its history. |
| `coverage.source`, `coverage.channel`, `coverage.manifestVersion` | No | Nonempty source, channel, and manifest version strings. |
| `coverage.subject`, `coverage.types`, `coverage.window` | No | Limits of the coverage. A request must stay inside each declared limit. A source that holds a declaration per subject answers a request with no `subject` under what all of them share: the earliest cut, the common types, and the overlap of the windows. |
| `bytesDigest` | No | SHA-256 of the exact payload bytes at the declared delivery stage. |
| `delivery` | No | Description of the payload at delivery. |
| `delivery.mediaType`, `delivery.stage` | Yes | Nonempty strings, for example `application/json` and `response-body`. |
| `delivery.truncated` | Yes | Boolean that records whether delivery cut the payload short. |

Each digest is a 64-character lowercase hexadecimal string. **Canonicalization** fixes how data is serialized for hashing. The local `csp-jcs-v1` implementation follows [RFC 8785 JSON Canonicalization Scheme (JCS)](https://www.rfc-editor.org/rfc/rfc8785.html) rules for JSON structure, with a number rule that preserves fraction and exponent spellings in the original JSON. For example, `2.00` keeps its [FHIR decimal precision](https://hl7.org/fhir/R5/datatypes.html#decimal) and hashes differently from `2`. Supply the original JSON to preserve that distinction.

Items and the Receipt accept extra fields, and the digests cover them. The Request and the Snapshot envelope reject them. Schema validation checks shape. Authorization, coverage verification, and digest verification are separate. The [lab example](../examples/lab/) is a history in the [dataset layout](dataset.md), with two requests to replay.

## The FHIR R5 profile fills the envelope

The [FHIR profile](../src/csp/fhir.py) sets `Snapshot.profile` to `http://hl7.org/fhir/R5` and derives each item from one resource version. The resource is the item's `content`.

| Item field | FHIR R5 source |
| --- | --- |
| `reference` | `resourceType/id` |
| `version` | `meta.versionId` |
| `type` | `resourceType` |
| `subject` | `subject` or `patient` |
| `context` | `encounter`; for a `DocumentReference`, the encounter listed in `context` |
| `validTime` | `effective[x]` or `occurrence[x]`; `ImagingStudy.started`; `DocumentReference.period`, or `date` when there is no period |
| `availableAt` | `meta.lastUpdated`; for an `Observation`, the later of `meta.lastUpdated` and `issued` |
| `withdrawn` | `status` is `entered-in-error`, or the version is a deletion in the server history |

The profile lifts each [FHIR Attachment](https://hl7.org/fhir/R5/datatypes.html#Attachment) with inline `data` out of `DocumentReference.content[].attachment` and `DiagnosticReport.presentedForm[]`. The item gets one descriptor per file: `mediaType` from `contentType`, or `application/octet-stream` when it is absent, `size` as the number of decoded bytes, and `digest` as their SHA-256. The `content` keeps the rest of the Attachment and drops `data`. An Attachment that only points to a `url` stays in `content` and gets no descriptor. A projection that leaves the element out leaves its files out. The profile's sources serve any file they hold by its digest; the read decides whether the caller gets it.

The profile's sources apply permissions and the requested projection before the core sees an item. Two policies must both allow a resource: the historical one, which lists the resource types each [purpose of use](https://terminology.hl7.org/ValueSet-v3-PurposeOfUse.html) could read at the time of the decision, and the current one, the [SMART scopes](https://hl7.org/fhir/smart-app-launch/scopes-and-launch-context.html) and claims of whoever asks now. The Receipt `policy` of these sources names the version of each: `historical` and `current`. A resource with a [security label](https://hl7.org/fhir/R5/security-labels.html) in `meta.security` that the caller's claims do not allow is left out. What is left out leaves no trace: no identifier, no count, and no different refusal.

The Request `purpose` is a [FHIR token](https://hl7.org/fhir/R5/search.html#token), the code system URI and the code joined by a vertical bar: `http://terminology.hl7.org/CodeSystem/v3-ActReason|TREAT`. The historical policy (`historical_types_by_purpose`) is keyed by the whole token, and the `purposes` claim lists whole tokens. Both compare the token as an exact, case-sensitive string, so the same code in another system does not match, and a code without its system matches nothing.

A **projection** is a versioned list of the fields to keep after authorization. It does not change what the caller may read. A source that holds projections refuses an `id` or `version` it does not hold, so the Receipt names the rule that was applied.

## The Turn links what was received to what was produced

[Turn schema](../src/csp/schemas/turn.schema.json)

A **Turn** records one step of an agent: the Snapshots it received, the attachments it read, and the items it produced. The protocol does not store it. The caller keeps it, and the source saves the output.

| Field | Required? | Meaning |
| --- | --- | --- |
| `version` | No | The literal `"0.2.0"`. |
| `input` | Yes | One entry per Snapshot received. The array can be empty. |
| `input[].snapshotDigest` | Yes | The `snapshotDigest` of the Receipt of that Snapshot. |
| `input[].bytesDigest` | No | The `bytesDigest` of that Receipt, when it has one. |
| `input[].attachments` | No | Digests of the attachments actually read, with no repeats. A listed attachment that was not read is absent. |
| `output` | Yes | Items produced and not yet saved. The array can be empty. |
| `output[].type`, `output[].subject`, `output[].context`, `output[].validTime`, `output[].content`, `output[].attachments` | No | The same members as a Snapshot item. |
| `output[].reference`, `output[].version`, `output[].availableAt` | Rejected | The source assigns them when it saves the item. |
| `producer` | No | Who or what produced the output, as any JSON value. |
| `producedAt` | Yes | Date-time at which the output was produced. |

The Turn, its input entries, and its output items accept extra fields. The **Turn digest** is the SHA-256 of the whole Turn under `csp-jcs-v1`, so it covers them. Supply the original JSON to preserve number spellings, as for a Snapshot.

`csp.turn(receipts, output, *, read=None, producer=None, now=None)` returns the Turn and its digest. `read` holds one list of attachment digests per Receipt and is written sorted and without repeats, so the same reads give the same digest. `now` sets `producedAt` and defaults to the current instant. The function writes nothing.

The digests show that content is the same. They do not show that a model used it. The [Turn cases](../conformance/turns.json) list valid Turns with their digests and invalid Turns; the [second implementation](../conformance/second/turn.py) computes the same digests without the package.

### The FHIR R5 profile exports a Turn as a Provenance

After the source saves the output, `csp.fhir.to_provenance(turn, targets)` returns an R5 `Provenance` whose `target` lists the references the source assigned. `csp.fhir.label(resource)` adds the `AIAST` security label to a resource before it is saved. Neither function writes to a server.

| Provenance element | Source |
| --- | --- |
| `target` | The references of the saved output. |
| `occurredDateTime` | `producedAt` |
| `authorization[].concept` | The `AIAST` code of `v3-ObservationValue`. |
| `agent[].who` | A contained `Device` typed `Artificial-Intelligence`, with `producer.model.id` as its name and `producer.model.version` as its version when they are present. |
| `agent[].type`, `agent[].role` | `author`; `Artificial-Intelligence` |
| `entity[]` | One entry with role `source` per Snapshot and per attachment read. `what.identifier.value` is the digest and `what.identifier.type.text` is `snapshotDigest` or `attachmentDigest`. |

The design follows the HL7 [AI Transparency on FHIR](https://hl7.org/fhir/uv/aitransparency/) guide, which is written for FHIR R4. This export is R5 and does not claim conformance to that guide. R5 differs in these places:

| HL7 guide (R4) | This export (R5) |
| --- | --- |
| `Provenance.reason` carries `AIAST`. | R5 has no `reason`; `Provenance.authorization` carries it. |
| `Provenance.recorded` is required. | R5 makes it optional. The export omits it, and the source may set it when it stores the Provenance. |
| `Device.deviceName` and a single `Device.type`. | `Device.name` and a list in `Device.type`. |
| `entity.role` is `source` or `derivation`. | R5 has no `derivation`; every entry is `source`. |
| `entity.what` references a FHIR resource. | A Snapshot and a file are not FHIR resources, so `entity.what` holds an identifier with the digest. |
| The profile URL is set in `meta.profile`. | No profile URL is set. |

## Glossary

Each term of the contract has an established name elsewhere.

| CSP term | Established name |
| --- | --- |
| `validTime` | Valid time in bitemporal databases (Snodgrass; SQL:2011). |
| `availableAt` | Transaction time as the reader sees it; point-in-time correctness in machine learning. |
| `asOf` | The `AS OF` query of SQL:2011. |
| Leakage | Temporal leakage (Kapoor and Narayanan). |
| Turn | An activity in W3C PROV: `input` is `used`, `output` is `wasGeneratedBy`, `producer` is `wasAssociatedWith`. |
| Receipt | A receipt as in transparency logs (IETF SCITT). |
| `purpose` | Purpose of use in access control; in the FHIR profile, a code of HL7 PurposeOfUse. |
| Oracle | A test oracle. |
