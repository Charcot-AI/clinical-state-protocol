# A replay follows the release time

Start with a synthetic lab order. The order is visible when the sample is collected. The result refers to that sample but reaches the clinical record later.

| Time (UTC) | Event | What a replay can include |
| --- | --- | --- |
| 09:00 | The lab collects the sample. | The order, if authorized. |
| 10:00 | The agent makes a decision. | The order; the result is still unavailable. |
| 11:00 | The lab releases the result. | The order and the result, if both are authorized. |

## The sample and the result have two clocks

`validTime` is when a fact applies clinically. For the result, that is the time the lab collected the sample. In the example, the FHIR Observation records it in `effectiveDateTime`.

`availableAt` is when that version became visible in the source channel. In this example, the channel uses the Observation's `issued` time as evidence of release. A replay compares availability with `asOf`, the decision cutoff. A result released exactly at the cutoff qualifies on time; it still needs authorization.

See [FHIR R5 Observation](https://hl7.org/fhir/R5/observation.html) for the underlying clinical fields.

## A missing result needs an explanation

At the decision cutoff, the expected snapshot has the order. At release, it has the order and the result. Finding a result in today's chart cannot establish that it was visible earlier.

A strict replay would need source evidence that the requested history is complete for the authorized channel and time range. If the source cannot prove coverage or changes between pages, the planned resolver returns `historyUnavailable` instead of filling the gap with current data.

Read the [contract overview](contract.md) for what the caller requests and what the receipt records.
