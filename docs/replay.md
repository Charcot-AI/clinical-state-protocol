# A replay uses the release clock

At 10:00, a replay can show the lab order for the sample collected at 09:00. The result belongs to that same sample but was released at 11:00. Its clinical time and its release time answer different questions.

## Valid time places a fact; availability places a version

**Valid time** is when a fact applies clinically. In [FHIR R5 Observation](https://hl7.org/fhir/R5/observation.html), `effective[x]` is a family of fields for this time. The lab result uses `effectiveDateTime` for collection. A request can limit clinical time with a window whose start is included and whose end is excluded.

**Availability time** (`availableAt`) is when a specific version became visible through the source channel the agent could use. An Observation's `issued` can establish release when it describes that channel. A resource's [`meta.lastUpdated`](https://hl7.org/fhir/R5/resource.html#Meta) says when the server updated the version. A server can store a result before releasing it.

**As-of** (`asOf`) is the cutoff for availability. A correction that becomes available after the cutoff leaves the original version in place for that replay. A retraction takes effect when it becomes visible.

## Both access policies must allow the evidence

A **scope** limits what can be read. A [SMART App Launch scope](https://hl7.org/fhir/smart-app-launch/scopes-and-launch-context.html) can, for example, allow a patient’s Observations. [HL7 PurposeOfUse](https://terminology.hl7.org/ValueSet-v3-PurposeOfUse.html) describes why access is requested. `TREAT` means treatment; the policy still has to allow it.

The policy for the original decision and the policy for the current requester must both allow the evidence. A current revocation blocks delivery. Policy can also use [FHIR Consent](https://hl7.org/fhir/R5/consent.html) and [FHIR Security Labels](https://hl7.org/fhir/R5/security-labels.html). A Security Label in `meta.security` marks how a resource should be handled. An unrecognized label blocks delivery of that item.

The snapshot and receipt must also keep excluded evidence out of identifiers and counts.

A **projection** is a versioned rule for the view returned after authorization. A status-only view can keep an Observation's status and leave out its numeric value. The request identifies a projection; it does not change the caller's permissions. The synthetic projection declares `deidentification: "none"`, meaning it applies no de-identification.

## Missing history requires a refusal

**Coverage** is evidence that the source can reconstruct versions, releases, and deletions for the requested scope through a fixed source cut. A versioned coverage manifest describes that boundary. A paginated source must be able to show that the same cut holds across pages.

With coverage, the lab result's absence at 10:00 is meaningful. If history is missing or version order cannot be established, strict replay returns `historyUnavailable`. It does not return a partial snapshot or substitute today's chart.

See the [contract](contract.md) for the field names used to express these rules.
