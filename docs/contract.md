# Three JSON objects carry a replay

The JSON Schemas are the contract for the envelopes around FHIR R5 resources. At the root of each object, `version` is `"0.1.0"` and `asOf` is a date-time. Paths with `[]` describe fields on each array entry. A nested requirement applies when its parent is present.

## The Request sets the cutoff and the view

[Request schema](../schemas/request.schema.json)

| Field | Required? | Meaning |
| --- | --- | --- |
| `version` | Yes | Protocol version. |
| `patient` | Yes | Relative FHIR patient reference, such as `Patient/example`. |
| `encounter` | No | Relative FHIR encounter reference, such as `Encounter/example`. |
| `asOf` | Yes | Decision cutoff. |
| `validTime` | No | Clinical window. |
| `validTime.start`, `validTime.end` | Yes | Date-times for the inclusive start and exclusive end. |
| `filters` | No | Resource filters. It may be empty. |
| `filters.resourceTypes` | No | Nonempty list of unique, nonempty resource type names. |
| `purposeOfUse` | Yes | Reason for access. |
| `purposeOfUse.system`, `purposeOfUse.code` | Yes | Coding system URI and nonempty purpose code. |
| `projection` | Yes | View of the evidence to return. |
| `projection.id`, `projection.version` | Yes | Nonempty projection identifier and version. |
| `projection.deidentification` | Yes | The literal `"none"`. |

## The Snapshot holds the authorized projection

[Snapshot schema](../schemas/snapshot.schema.json)

| Field | Required? | Meaning |
| --- | --- | --- |
| `version`, `asOf` | Yes | Protocol version and decision cutoff. |
| `evidence` | Yes | Selected evidence before transport truncation, in the order below. The array can be empty. |
| `evidence[].reference`, `evidence[].version` | Yes | Nonempty source reference and version identifier. |
| `evidence[].validTime` | No | Clinical date-time or interval, when known. |
| `evidence[].validTime.start`, `evidence[].validTime.end` | Yes, for an interval | Date-time boundaries. |
| `evidence[].availableAt` | Yes | Date-time when that version was available in the source channel. |
| `evidence[].resource` | Yes | The projected resource object. |
| `evidence[].resource.resourceType` | Yes | Nonempty FHIR resource type, such as `Observation`. Other resource fields are allowed. |

Evidence is ordered by `availableAt` as an instant, then by `reference`, then by `version`, both compared as exact strings. The list reads in the order the records became available, and two implementations that select the same versions produce the same `evidenceDigest`.

## The Receipt separates evidence from delivered bytes

[Receipt schema](../schemas/receipt.schema.json)

| Field | Required? | Meaning |
| --- | --- | --- |
| `version`, `asOf` | Yes | Protocol version and decision cutoff. |
| `policy` | Yes | Policy versions used in the replay. |
| `policy.historical`, `policy.current` | Yes | Nonempty version strings for the two access checks. |
| `projection` | Yes | Projection used in the replay. |
| `projection.id`, `projection.version` | Yes | Nonempty projection identifier and version. |
| `coverage` | Yes | The declared source coverage for authorized evidence. |
| `coverage.source`, `coverage.channel`, `coverage.manifestVersion` | Yes | Nonempty source, channel, and manifest version strings. |
| `coverage.cut` | Yes | Nonempty source cut string. The schema does not require a date-time here. |
| `coverage.window` | Yes | Covered clinical window. |
| `coverage.window.start`, `coverage.window.end` | Yes | Covered date-time boundaries. |
| `coverage.resourceTypes` | Yes | Nonempty list of unique, nonempty resource type names. |
| `canonicalization` | Yes | The literal `"fhir-jcs-v1"`. |
| `evidenceDigest` | Yes | SHA-256 of the canonical snapshot before transport truncation. |
| `bytesDigest` | Yes | SHA-256 of the exact payload bytes at the declared delivery stage. |
| `artifacts` | Yes | Records of the included versions, in evidence order. The array can be empty. |
| `artifacts[].reference`, `artifacts[].version` | Yes | Nonempty source reference and version identifier. |
| `artifacts[].digest` | Yes | SHA-256 of the corresponding canonical resource. |
| `delivery` | Yes | Description of the payload at delivery. |
| `delivery.mediaType`, `delivery.stage` | Yes | Nonempty strings, for example `application/json` and `response-body`. |
| `delivery.truncated` | Yes | Boolean that records whether delivery cut the payload short. |

Each digest is a 64-character lowercase hexadecimal string. **Canonicalization** fixes how data is serialized for hashing. The local `fhir-jcs-v1` implementation follows [RFC 8785 JSON Canonicalization Scheme (JCS)](https://www.rfc-editor.org/rfc/rfc8785.html) rules for JSON structure, with a number rule that preserves fraction and exponent spellings in the original JSON. For example, `2.00` keeps its [FHIR decimal precision](https://hl7.org/fhir/R5/datatypes.html#decimal) and hashes differently from `2`. Supply the original JSON to preserve that distinction.

The schemas reject extra fields in the protocol objects; the embedded `resource` may have other fields. Schema validation checks shape. FHIR validation, authorization, coverage verification, and digest verification are separate. The [lab example](../examples/lab.json) contains all three objects.
