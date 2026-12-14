# The request sets the scope and the receipt records delivery

The protocol wraps [FHIR R5](https://hl7.org/fhir/R5/) resources. A clinical Observation stays a FHIR Observation. The surrounding objects carry the replay cutoff, access context, and delivery record.

## The request sets a cutoff and a purpose

A `Request` identifies one patient and may narrow the view to an encounter, a clinical time window, or resource types. `asOf` sets the cutoff for availability. `purposeOfUse` states why the requester wants the data, such as treatment. A versioned `projection` specifies the view to return, including its explicit `deidentification` setting. The synthetic cases use `none`.

Purpose and projection are required. A caller cannot grant itself access by changing either field. Implementations must obtain identity and permissions from verified credentials.

## The snapshot contains the evidence both authorization checks permit

The planned resolver checks what the original decision was permitted to see and what the current requester is permitted to read. A later revocation takes precedence. For each allowed item, a `Snapshot` carries the source reference, resource version, and availability time. It also carries clinical time when known.

The access rules use [SMART scopes](https://hl7.org/fhir/smart-app-launch/scopes-and-launch-context.html), applicable [FHIR Consent](https://hl7.org/fhir/R5/consent.html), and [security labels](https://hl7.org/fhir/R5/security-labels.html). An unknown security label prevents delivery. The snapshot and receipt must not reveal excluded items through identifiers or counts.

## The receipt distinguishes evidence from delivered bytes

A `Receipt` records the policy and projection versions, the source cut and its authorized coverage, and a hash for each included artifact. It also records the delivery format and whether the transport truncated the payload.

| Field | What it hashes |
| --- | --- |
| `evidenceDigest` | The authorized projection in a canonical form, before transport truncation. |
| `bytesDigest` | The exact bytes at the declared point of delivery. |
| `artifacts[].digest` | The corresponding resource in the same canonical form as the evidence. |

The proposed canonical form, `fhir-jcs-v1`, preserves the stated precision of [FHIR decimals](https://hl7.org/fhir/R5/datatypes.html#decimal) before applying the [JSON Canonicalization Scheme](https://www.rfc-editor.org/rfc/rfc8785.html). For example, `2.00` and `2` can express different precision. Schema validation alone cannot establish authorization, history coverage, or digest integrity.
