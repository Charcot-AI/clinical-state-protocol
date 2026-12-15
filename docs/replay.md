# Which records belong in a replay?

To replay a decision, reconstruct the part of the chart the agent could read at that time. Then check whether the person requesting the replay can still read it today.

## When did the event happen, and when could the agent see it?

The lab collected the sample at 09:00. That is the **valid time** of the measurement. The [FHIR R5 Observation](https://hl7.org/fhir/R5/observation.html) in the example records it in `effectiveDateTime`, one of the forms of `effective[x]`.

The lab released the result at 11:00. That is the **availability time** (`availableAt`) in our example. The lab records release in `issued`. The server records its own update in [`meta.lastUpdated`](https://hl7.org/fhir/R5/resource.html#Meta). The reference query uses the later of the two for a lab result. This assumes `issued` describes release through the system the agent uses.

Set `asOf` to 10:00 and the replay shows only the order. Set it to 11:00 and the result appears. If the lab corrects the value at noon, the 11:00 replay still shows the original version.

## Both access policies must allow the evidence

A **scope** limits what can be read. A [SMART App Launch scope](https://hl7.org/fhir/smart-app-launch/scopes-and-launch-context.html) can, for example, allow a patient’s Observations. [HL7 PurposeOfUse](https://terminology.hl7.org/ValueSet-v3-PurposeOfUse.html) describes why access is requested. `TREAT` means treatment; the policy still has to allow it.

The policy for the original decision and the policy for the current requester must both allow the evidence. A current revocation blocks delivery. Policy can also use [FHIR Consent](https://hl7.org/fhir/R5/consent.html) and [FHIR Security Labels](https://hl7.org/fhir/R5/security-labels.html). A Security Label in `meta.security` marks how a resource should be handled. An unrecognized label blocks delivery of that item.

The snapshot and receipt must also keep excluded evidence out of identifiers and counts.

A **projection** is a versioned rule for the view returned after authorization. A status-only view can keep an Observation's status and leave out its numeric value. The request identifies a projection; it does not change the caller's permissions. The synthetic projection declares `deidentification: "none"`, meaning it applies no de-identification.

## Missing history requires a refusal

**Coverage** is evidence that the source can reconstruct versions, releases, and deletions for the requested scope through a fixed source cut. A versioned coverage manifest describes that boundary. A paginated source must be able to show that the same cut holds across pages.

With coverage, the lab result's absence at 10:00 is meaningful. If history is missing or version order cannot be established, strict replay returns `historyUnavailable`. It does not return a partial snapshot or substitute today's chart.

See the [contract](contract.md) for the field names used to express these rules.
